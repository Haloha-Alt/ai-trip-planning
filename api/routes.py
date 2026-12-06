# @author: 甲
# @reviewer: 乙
# @since: 2026-10-28
"""路由表：框架无关的处理器集合。

每个处理器的签名统一是：
    handler(req: HttpRequest) -> (status: int, payload: dict)

`HttpRequest` 是一个纯字典（`{"method","path","query","body"}`），
这样同一份业务逻辑既能挂在 starlette 上，也能挂在 `asgi_min.py` 的极简实现上。
"""

from __future__ import annotations

import copy
import json
import os
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable

from service import exporters, quota
from service.compare import DEFAULT_BASELINE, compare_plans
from service.dto import to_api_dict, to_map_points
from service.usecases import (
    adjust_plan,
    build_request,
    detailed_itinerary_plan,
    enhance_plan,
    narrate_plan,
    options,
    plan_context_for,
    plan_from_request,
    reload_data,
)
from engine.models import PlanRequest

HttpRequest = dict[str, Any]
Handler = Callable[[HttpRequest], tuple[int, dict[str, Any]]]


def _ok(payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    return 200, {"ok": True, **payload}


def _err(message: str, status: int = 400) -> tuple[int, dict[str, Any]]:
    return status, {"ok": False, "error": message}


# ---------------------------------------------------------------- 处理器


def health(_req: HttpRequest) -> tuple[int, dict[str, Any]]:
    """健康检查：回答"为什么跑不起来"最快的入口。"""
    from data import amap
    from data.cities import list_cities
    from service.bootstrap import lan_ip

    a = amap.status()
    return _ok({
        "service": "ai-trip-planner",
        "cities": len(list_cities()),
        "strategies": options()["strategies"],
        # 只暴露"配没配/缓存多少条"，不暴露 Key 本身
        "amap": {"configured": a["configured"], "cached_points": a["cached_points"]},
        # 本机内网 IP：前端拿它拼"发给别人"的地址，省得用户去翻黑窗口
        "lan": lan_ip(),
    })


def get_options(_req: HttpRequest) -> tuple[int, dict[str, Any]]:
    """前端启动时要拉一次：城市 / 场景 / 算法 的可选项与默认值。"""
    return _ok(options())


def get_llm(_req: HttpRequest) -> tuple[int, dict[str, Any]]:
    """大模型调用面板的数据源。

    回答三个问题：**通没通**（enabled）、**怎么选的模型**（router_mode + 路由表）、
    **刚才发生了什么**（recent：任务 / 模型 / 来源 / 耗时 / 是否失败）。

    刻意不做成"日志接口"：`recent` 只在内存里留最近 20 条，进程重启即清空 ——
    面板要的是"现在"，不是审计。
    """
    from llm import router
    from llm.client import get_client

    c = get_client()
    return _ok({
        "enabled": bool(getattr(c, "enabled", False)),
        "model": str(getattr(c, "model", "") or ""),
        "router_mode": router.router_mode(),
        "roles": router.ROLE_MODELS,
        "judge": router.JUDGE_MODEL,
        "recent": router.recent(8),
        # A1 自适应路由：各模型滚动窗口的失败率与降级状态
        "health": router.health(),
    })


def post_plan(req: HttpRequest) -> tuple[int, dict[str, Any]]:
    """生成行程。

    body 形如：
        {"query": "想看海，预算150", "scenario": "demo", "strategy": "stub",
         "realtime": true,
         "overrides": {"city": "dalian", "top_n": 3}}

    也可以直接给结构化请求：
        {"request": {...PlanRequest...}, "scenario": "demo", "strategy": "stub"}

    `realtime` 默认 **false**：接口默认行为必须确定、可复现（也方便测试）。
    前端会显式传 `true`，因为网页上"看一眼真实天气"才是卖点。
    抓不到就降级成"没有实时数据"，绝不会因此报错。

    `narrate` 默认 **false**：解说写进 `theme/tips/meta.narrative`；
    没配 LLM Key 时用规则模板（同样确定），配了才多一次模型调用。

    `no_llm` 默认 **false**：置 true 时**强制规则解析 + 规则解说**，一个模型都不调 ——
    网页上的「模型开/关」对照就是靠它；同一句话开与关的差别（比如"别太赶"能不能被听懂）
    可以直接摆在一起看，也顺手证明了没有模型系统照样跑得动。

    `model` 可选：指定模型名则**绕过自动路由**、整次请求都用它；不传就自动挑。

    `detailed` 默认 **false**（老调用方 / 测试行为逐字不变）。前端默认勾选，
    置 true 时把「规则骨架 + 校区事实层 + 大模型」三层编排写进
    `plan.meta["detailed_itinerary"]`，并把入校须知写进 `meta["visitor_briefing"]`。
    只增 meta 键，不动 `days/items`，因此与 `no_llm` 组合正好构成
    「模型开 / 关」对照：站点与时刻不变，措辞层有 / 无增量。
    """
    body = req.get("body") or {}
    no_llm = bool(body.get("no_llm"))
    model = (body.get("model") or "").strip() or None
    if no_llm:
        model = None
    must_leave = (body.get("must_leave") or "").strip() or None
    from llm import router as _router

    _trace_mark = _router.seq()                 # A6：请求起点，之后新增的调用才算这次的
    try:
        r = _run_plan(body, body.get("scenario"), body.get("strategy"),
                      body.get("realtime", False), use_llm=not no_llm, model=model)
        # v3.0/A5：请求里给了 tone/length 就覆盖场景 [narrative] 的默认口吻
        style = {k: str(body[k]).strip() for k in ("tone", "length")
                 if str(body.get(k) or "").strip()}
        if style:
            r.meta["narrative_style"] = style
        if body.get("narrate") and body.get("detailed"):
            # v1.6.2 提速：两个增强都开时并行跑（各一次模型调用，串行要等两倍时间）
            r = enhance_plan(r, query=str(body.get("query") or ""),
                             enabled=not no_llm, model=model)
        elif body.get("narrate"):
            r = narrate_plan(r, enabled=not no_llm, model=model)
        elif body.get("detailed"):
            r = detailed_itinerary_plan(r, query=str(body.get("query") or ""),
                                        enabled=not no_llm, model=model)
    except KeyError as e:                       # 未知算法名
        return _err(str(e).strip('"'), 400)
    except Exception as e:                      # noqa: BLE001 - 接口层兜底，不能让 500 裸奔
        return _err("规划失败：%s" % e, 500)

    # A6 可观测：把"这次请求引发了哪些模型调用"如实写进 meta.trace，
    # 前端与导出都能回放决策链（选了哪个模型、为什么、耗时、有没有失败）。
    try:
        from llm import router as _router

        r.meta["trace"] = {"router_mode": _router.router_mode(),
                           "calls": _router.since(_trace_mark)}
    except Exception:                           # noqa: BLE001 - 观测层绝不连累主结果
        pass

    plan_dict = to_api_dict(r)
    payload = {"plan": plan_dict, "map": to_map_points(r)}
    # 卡片只在真有内容时才出现：没有卡片的模式（日常/办事…）返回体与旧版逐字一致，
    # tools/make_demo_outputs 的断网兜底样例也就不用因为"多了一个空数组"而全部重录。
    cards = _plan_cards(plan_dict, r)
    if cards:
        payload["cards"] = cards
    # A2 多轮会话：签发/续用 session_id，并把"最近一版行程"落盘，
    # 之后的 /api/adjust 带上它就能在上一版上继续改（不重排、不丢上一句的效果）。
    sid = (body.get("session_id") or "").strip() or None
    try:
        from service import session as _session

        if sid is None:
            sid = _session.new_id()
        _session.save(sid, body=body, plan=payload["plan"], instructions=[])
        payload["session_id"] = sid
    except Exception:                           # noqa: BLE001 - 会话失败不影响行程
        pass
    if must_leave:                              # 反向规划：告诉用户"最晚几点到校"
        from service.extras import reverse_hint

        payload["reverse"] = reverse_hint(payload["plan"], must_leave)
    return _ok(payload)


# ---------------------------------------------------------------- 三种排法

# 同一句话，按三档权重各排一次。为什么不做「权重滑块」：用户不知道
# satisfaction 是什么；为什么不复用 /api/compare：那是给评审看的技术对照，
# 这里是给用户看的选择。顺序固定为 省钱 → 省时 → 舒服，界面照这个顺序排。
TRIPLE_PROFILES: tuple[tuple[str, str, str], ...] = (
    ("save", "省钱版", "先挑便宜的组合"),
    ("fast", "省时版", "少在路上、少干等"),
    ("comfort", "舒服版", "更贴合兴趣、少赶路"),
)

# 只有"日常类"场景适合按权重并排：约会走锚点、生活模式走各自数据包、全程走班次。
# 不设这道门的话，前端误调会把 date/food 当成 daily 排出一份"看起来像"的假方案。
TRIPLE_SCENARIOS = frozenset({
    "daily", "commute", "errand", "rainy", "tight-budget", "visit",
})


def _triple_digest(plan: dict[str, Any]) -> dict[str, Any]:
    """从一份 plan 里抽出「并排比较需要的几个数」——不重算，只做汇总。"""
    days = plan.get("days") or []
    items = [it for d in days for it in (d.get("items") or [])]
    return {
        "stations": [str(it.get("name") or "") for it in items],
        "cost": round(sum(float(d.get("total_cost") or 0) for d in days), 2),
        "travel_min": sum(int(d.get("total_travel_min") or 0) for d in days),
        "stay_min": sum(int(d.get("total_stay_min") or 0) for d in days),
        "overall": (plan.get("metrics") or {}).get("overall"),
    }


def post_plans(req: HttpRequest) -> tuple[int, dict[str, Any]]:
    """同一份需求，三种排法并排（省钱 / 省时 / 舒服）。

    body 与 `/api/plan` 相同（`query` 或 `request` + `overrides/scenario/strategy`），
    另外接受 `profiles` 覆盖档位（一般不用）。刻意**不跑解说与详细行程**：
    这一步只回答「三种取舍长什么样」，模型增强留在用户选定之后再做。

    返回::

        {"ok": true,
         "plans": [{"profile": "save", "label": "省钱版",
                    "plan": {...与 /api/plan 同口径...},
                    "map": [...], "digest": {"cost": 0, "travel_min": 0, ...}}],
         "request": {...实际使用的请求...}}

    为什么单独一个端点、而不是前端连打三次 `/api/plan`：
    解析与实时上下文只做一次（三次解析会多花三倍时间，还可能给出三份不同的
    request），而且三份结果必须来自**同一个请求**，否则「并排比较」不成立。
    """
    body = req.get("body") or {}
    scenario = body.get("scenario") or None
    strategy = body.get("strategy") or None
    no_llm = bool(body.get("no_llm"))
    try:
        from engine.config import load_scenario

        cfg = load_scenario(scenario)
        if cfg.name not in TRIPLE_SCENARIOS:
            return _err("这个场景不支持三种排法：约会 / 生活模式 / 全程各有专用接口", 400)
        if not cfg.weight_presets:
            return _err("这个场景没有三档权重（只有 daily / 生活模式等配置了）", 400)

        if body.get("request"):
            base = PlanRequest.from_dict(body["request"])
        else:
            base = build_request(text=body.get("query", ""), scenario=scenario,
                                 overrides=body.get("overrides") or {},
                                 use_llm=not no_llm)
        # 实时上下文（天气/闭馆）只抓一次：三份方案看的是同一个天气，不能各看各的
        ctx = plan_context_for(base, enabled=bool(body.get("realtime")))

        wanted = [str(x).strip() for x in (body.get("profiles") or []) if str(x).strip()]
        order = [p for p in TRIPLE_PROFILES if not wanted or p[0] in wanted]
        out: list[dict[str, Any]] = []
        for key, label, hint in order:
            r = plan_from_request(replace(base, profile=key), scenario=scenario,
                                  strategy=strategy, ctx=ctx)
            plan_dict = to_api_dict(r)
            out.append({"profile": key, "label": label, "hint": hint, "plan": plan_dict,
                        "map": to_map_points(r), "digest": _triple_digest(plan_dict)})
        if not out:
            return _err("profiles 里没有可用的档位（save / fast / comfort）", 400)
    except KeyError as e:
        return _err(str(e).strip('"'), 400)
    except Exception as e:                       # noqa: BLE001 - 接口层兜底
        return _err("三种排法失败：%s" % e, 500)

    return _ok({"plans": out, "request": base.to_dict()})


def post_chat(req: HttpRequest) -> tuple[int, dict[str, Any]]:
    """对话式入口：用户直接说需求（含"特殊需求"），服务端理解后调引擎。

    body::

        {"message": "下周三下午两点出发，先去看展，六点半看电影，十一点前回学校",
         "session_id": "",          # 空 = 新会话；带上则延续上下文
         "city": "dalian",
         "scenario": "",            # 空 = 按关键词猜 daily/visit/date
         "no_llm": false,           # true = 强制走规则解析（答辩断网对照用）
         "model": "",
         "free_mode": false}        # v3.6 = 自由探索：不支持的目的地由大模型出灵感建议

    返回::

        {"ok": true, "session_id": "…", "reply": "…", "slots": {...},
         "plan": {...}?,            # 信息够时直接给行程，口径与 /api/plan 一致
         "ask": "…"?,               # 在追问时给出要补的信息
         "warnings": [...]}

    **模型只做理解**：它输出的是槽位（几点、去哪、回哪），时刻与路线全部由
    规则引擎算 —— 所以模型胡说八道也污染不了行程，非法槽位会被丢弃并写进 warnings。
    """
    body = req.get("body") or {}
    message = str(body.get("message") or body.get("query") or "").strip()
    if not message:
        return _err("缺少 message（想说的一句话需求）", 400)

    from service.agent import chat

    # v3.4：对话入口也要留下决策链，否则前端只能显示"模型调用 0 次"（那是骗人的）
    _router = None
    _mark = 0
    try:
        from llm import router as _router_mod

        _router = _router_mod
        _mark = _router.seq()
    except Exception:                           # noqa: BLE001 - 观测层可缺
        _router = None

    try:
        out = chat(message,
                   session_id=str(body.get("session_id") or ""),
                   city=str(body.get("city") or "dalian"),
                   scenario=str(body.get("scenario") or ""),
                   strategy=(str(body.get("strategy") or "").strip() or None),
                   use_llm=not bool(body.get("no_llm")),
                   model=(str(body.get("model") or "").strip() or None),
                   free_mode=bool(body.get("free_mode")))
    except Exception as e:                      # noqa: BLE001
        return _err("对话处理失败：%s" % e, 500)

    if _router is not None:
        try:
            plan = out.get("plan")
            if isinstance(plan, dict):
                meta = plan.setdefault("meta", {})
                meta["trace"] = {"router_mode": _router.router_mode(),
                                 "calls": _router.since(_mark)}
        except Exception:                       # noqa: BLE001 - 绝不连累主结果
            pass
    return _ok(out)


def post_adjust(req: HttpRequest) -> tuple[int, dict[str, Any]]:
    """局部调整：同一份需求 + 一句话，只改被点名的那一站。

    body 与 `/api/plan` 一样，额外多一个 `instruction`：

        {"query": "去图书馆自习，中午食堂吃饭", "scenario": "daily",
         "strategy": "greedy", "instruction": "第2站太贵了，换个便宜的"}

    为什么"重新生成再打补丁"而不是"把整份 plan 传回来"：
    `/api/plan` 在 `realtime=false` 时是确定性的，同一份 body 必然得到同一份行程，
    所以两者等价，但请求体小得多，也不用担心前后端契约版本不一致。

    **连续调整**用 `instructions: ["删掉第3站", "第1站换成近的"]`：
    服务端按顺序重放（先 plan，再逐条打补丁）。不这么做的话，第二次调整会从
    "原始行程"重新开始，第一次的结果被静默吞掉 —— 而用户看到的提示却是"已调整"。
    """
    body = req.get("body") or {}
    raw = body.get("instructions")
    texts = [str(t).strip() for t in raw if str(t).strip()] if isinstance(raw, list) else []
    one = str(body.get("instruction") or "").strip()
    if not texts and one:
        texts = [one]
    if not texts:
        return _err("缺少 instruction（例如：第2站太贵了换一个）", 400)

    # A2 多轮会话：带 session_id 且会话里有上一版行程时，
    # 直接以它为 base 继续 adjust —— 连续多轮不重排、不互相覆盖。
    sid = (body.get("session_id") or "").strip() or None
    sess = None
    if sid:
        try:
            from service import session as _session

            sess = _session.load(sid)
        except Exception:                       # noqa: BLE001
            sess = None

    try:
        if sess:
            from engine.models import PlanResponse

            # 会话里存的是 to_api_dict 口径：比契约多出 contract/city/metrics.overall
            # 三个"展示层字段"，重建 PlanResponse 前剥掉，from_dict 才吃得下。
            d = dict(sess["plan"])
            d.pop("contract", None)
            d.pop("city", None)
            m = dict(d.get("metrics") or {})
            m.pop("overall", None)
            d["metrics"] = m
            # v1.6.7：站级 DTO 也会加展示字段（如 verified）。这里按契约字段白名单逐站过一遍
            # —— 否则"前端想多要一个字段"就会变成"多轮调整直接 500"（这次就踩了）。
            from dataclasses import fields as _fields

            from engine.models import ItineraryItem as _Item

            _item_keys = {f.name for f in _fields(_Item)}
            for _day in d.get("days") or []:
                _day["items"] = [{k: v for k, v in (it or {}).items() if k in _item_keys}
                                 for it in (_day.get("items") or [])]
            base = PlanResponse.from_dict(d)
            history = [str(x) for x in sess.get("instructions") or []]
        else:
            base = _run_plan(body, body.get("scenario"), body.get("strategy"),
                             body.get("realtime", False))
            if body.get("narrate"):
                base = narrate_plan(base)
            history = []
        new = base
        notes: list[str] = []
        # v1.2(A2) 防双应用：前端会把全部历史指令一起重放，而会话里的上一版
        # 已经应用过前缀 —— 历史是 texts 的前缀时只应用多出来的尾巴；
        # 长度相同但内容不同（直接调 API 发新指令）时保守地只应用最后一条。
        if sess and history:
            if texts[:len(history)] == history:
                apply_texts = texts[len(history):]
            elif texts and texts[-1] != history[-1]:
                apply_texts = [texts[-1]]
            else:
                apply_texts = []
        else:
            apply_texts = texts
        for t in apply_texts:
            new = adjust_plan(new, t)
            n = (new.meta.get("adjust") or {}).get("note", "")
            if n:
                notes.append(n)
        if sess and history and not apply_texts:
            notes = ["指令已生效（会话幂等重放，行程未变）"]
    except KeyError as e:
        return _err(str(e).strip('"'), 400)
    except Exception as e:                      # noqa: BLE001
        return _err("调整失败：%s" % e, 500)

    # 调整结果写回会话：下一轮拿到的就是这一版。
    # 注意记 history + apply_texts（不是 +texts）：texts 可能是前端的完整重放，
    # 会话历史必须与"真正应用过的指令"逐位对齐，防双应用才不会错位。
    if sid:
        try:
            from service import session as _session

            _session.save(sid, body=(sess or {}).get("body") or body,
                          plan=to_api_dict(new),
                          instructions=history + apply_texts)
        except Exception:                       # noqa: BLE001
            pass

    changed = new.meta.get("adjust") or {}
    out = {
        "plan": to_api_dict(new),
        "map": to_map_points(new),
        "before": to_api_dict(base),
        "adjust": {"instruction": texts[-1], "instructions": texts,
                   "note": "；".join(notes),
                   "changed_days": changed.get("changed_days", 0)},
    }
    if sid:
        out["session_id"] = sid
        if sess:
            out["adjust"]["from_session"] = True
    return _ok(out)


def _prepare(body: dict[str, Any], scenario: str | None, use_realtime: bool,
             use_llm: bool = True, model: str | None = None):
    """「造请求 → 造上下文」。顺序很重要：**先有请求（知道去哪个城市、几天），才抓天气**。

    反过来的话就成了"排完行程再问天气预报"，重排也就无从谈起。
    """
    if body.get("request"):
        req = PlanRequest.from_dict(body["request"])
    else:
        req = build_request(text=body.get("query", ""), scenario=scenario,
                            overrides=body.get("overrides") or {},
                            use_llm=use_llm, model=model)

    ctx = plan_context_for(req, enabled=bool(use_realtime))
    return req, ctx


def _run_plan(body: dict[str, Any], scenario: str | None, strategy: str | None,
              use_realtime: bool, use_llm: bool = True, model: str | None = None):
    """统一的「造请求 → 造上下文 → 规划」。三个接口都要用，抽出来避免口径漂移。"""
    req, ctx = _prepare(body, scenario, use_realtime, use_llm=use_llm, model=model)
    return plan_from_request(req, scenario=scenario, strategy=strategy, ctx=ctx)


def post_enrich(req: HttpRequest) -> tuple[int, dict[str, Any]]:
    """v4.7 二段式：给已经排好的行程补「模型解说 + 详细行程」。

    为什么单独开一个端点
    --------------------
    首屏和模型增强的耗时差一个数量级：规则排程约 1.5 秒，两次模型调用要 10 秒上下。
    以前 `/api/plan` 一次等完，用户盯着"规划中…"十几秒，看起来像按钮没反应。
    现在前端先拿 `narrate=false&detailed=false` 的规则版（秒出），再调这里补增强。

    body::

        {"request": {...plan.request 原样...},   # 必填：避免重新解析，模型调用少一次
         "scenario": "daily", "strategy": "greedy",
         "narrate": true, "detailed": true,
         "no_llm": false, "model": "", "realtime": false}

    返回::

        {"ok": true, "meta": {"narrative": {...}, "detailed_itinerary": {...},
                              "visitor_briefing": {...}, "trace": {...}},
         "warnings": [...]}

    **只回 meta**：站点、时刻、评分与首屏那份必须逐字一致，前端合并后重新渲染即可。
    """
    body = req.get("body") or {}
    if not isinstance(body.get("request"), dict):
        return _err("缺少 request（把 /api/plan 返回的 plan.request 原样传进来）", 400)
    no_llm = bool(body.get("no_llm"))
    model = (body.get("model") or "").strip() or None
    if no_llm:
        model = None
    want_n = bool(body.get("narrate", True))
    want_d = bool(body.get("detailed", True))
    if not want_n and not want_d:
        return _ok({"meta": {}, "warnings": []})

    from llm import router as _router

    _mark = _router.seq()
    try:
        r = _run_plan(body, body.get("scenario"), body.get("strategy"),
                      bool(body.get("realtime")), use_llm=not no_llm, model=model)
        query = str(body.get("query") or body.get("request", {}).get("raw_query") or "")
        if want_n and want_d:
            r = enhance_plan(r, query=query, enabled=not no_llm, model=model)
        elif want_n:
            r = narrate_plan(r, enabled=not no_llm, model=model)
        else:
            r = detailed_itinerary_plan(r, query=query, enabled=not no_llm, model=model)
    except Exception as e:                      # noqa: BLE001 - 增强失败不该打断已完成的首屏
        return _err("增强失败：%s" % e, 500)

    keys = ("narrative", "detailed_itinerary", "visitor_briefing", "narrative_style")
    meta = {k: r.meta[k] for k in keys if k in r.meta}
    try:
        meta["trace"] = {"router_mode": _router.router_mode(), "calls": _router.since(_mark)}
    except Exception:                           # noqa: BLE001 - 观测层可缺
        pass
    return _ok({"meta": meta, "warnings": list(r.warnings)})


def post_route(req: HttpRequest) -> tuple[int, dict[str, Any]]:
    """真实到达时间校准（v4.8）：逐段问高德，只给"实测 vs 估算"，不改时刻表。

    body: ``{"plan": <to_api_dict 的 plan>, "mode": "walk|drive|transit", "city": ""}``

    **不接进引擎**：引擎必须离线可复现；这里只是校准层。没 Key / 没网时返回
    ``available=false``，页面提示"校准不可用"，绝不拿编的分钟数顶上。
    """
    body = req.get("body") or {}
    plan = body.get("plan")
    if not isinstance(plan, dict):
        return _err("缺少 plan（把 /api/plan 返回的 plan 原样传进来）", 400)
    try:
        from service import route as route_mod

        return _ok(route_mod.calibrate(plan, str(body.get("mode") or "walk"),
                                       str(body.get("city") or plan.get("city") or "")))
    except Exception as e:                      # noqa: BLE001 - 校准失败不影响主行程
        return _err("校准失败：%s" % e, 500)


def post_route_replan(req: HttpRequest) -> tuple[int, dict[str, Any]]:
    """按实测耗时重排（v4.9）：把校准得到的真实分钟注入引擎，重跑一次路线。

    body: ``{"plan": <DTO>, "mode": "walk|drive|transit",
             "calibration": <可选，/api/route 的原样返回>}``

    实现：`data.loader.runtime_edges` 在**一个 with 块内**用实测边覆盖矩阵查询，
    重排完立即清空 —— 绝不把这次的路况留给下一个请求，也不影响评测基线。
    """
    body = req.get("body") or {}
    plan = body.get("plan")
    if not isinstance(plan, dict) or not isinstance(plan.get("request"), dict):
        return _err("缺少 plan.request（把 /api/plan 返回的 plan 原样传进来）", 400)
    from service import route as route_mod

    mode = str(body.get("mode") or "walk")
    city = str(body.get("city") or plan.get("city") or "")
    calib = body.get("calibration")
    if not isinstance(calib, dict) or "available" not in calib:
        calib = route_mod.calibrate(plan, mode, city)
    if not calib.get("available"):
        return _ok({"available": False, "plan": None,
                    "reason": calib.get("reason") or "校准不可用"})
    edges = route_mod.edges_from(calib, str(calib.get("mode") or mode))
    if not edges:
        return _err("没有可用的实测路段（缺坐标或高德未返回）", 400)

    from data import loader

    try:
        with loader.runtime_edges(edges):
            r = _run_plan({"request": plan["request"]},
                          body.get("scenario") or plan.get("scenario"),
                          body.get("strategy") or plan.get("strategy"),
                          False, use_llm=False)
    except Exception as e:                      # noqa: BLE001 - 重排失败保留原行程
        return _err("重排失败：%s" % e, 500)

    new = to_api_dict(r)
    old_total = sum(float((it.get("transport") or {}).get("minutes") or 0)
                    for d in plan.get("days") or [] for it in d.get("items") or [])
    new_total = sum(float((it.get("transport") or {}).get("minutes") or 0)
                    for d in new.get("days") or [] for it in d.get("items") or [])
    return _ok({
        "available": True,
        "plan": new,
        "map": to_map_points(r),
        "calibration": calib,
        "replan": {"edges": len(edges),
                   "before_minutes": round(old_total, 1),
                   "after_minutes": round(new_total, 1)},
    })


def post_brief(req: HttpRequest) -> tuple[int, dict[str, Any]]:
    """行前一页纸（v4.8）：把 plan 压成"出门前 60 秒看完"的一页 + Markdown + ICS。

    body: ``{"plan": <to_api_dict 的 plan>, "city": "可选", "scenario": "可选"}``

    只读 plan 与事实层：不调模型、不重新规划，所以它永远和页面上的行程一致。
    """
    body = req.get("body") or {}
    plan = body.get("plan")
    if not isinstance(plan, dict):
        return _err("缺少 plan（把 /api/plan 返回的 plan 原样传进来）", 400)
    try:
        from service import brief as brief_mod

        b = brief_mod.build_brief(plan,
                                  city=str(body.get("city") or ""),
                                  scenario=str(body.get("scenario") or ""))
        return _ok({"brief": b,
                    "markdown": brief_mod.to_markdown(b),
                    "ics": brief_mod.to_ics(b)})
    except Exception as e:                      # noqa: BLE001 - 一页纸失败不该拖垮页面
        return _err("生成行前一页纸失败：%s" % e, 500)


def post_checkup(req: HttpRequest) -> tuple[int, dict[str, Any]]:
    """行程体检：把已经排好的行程交给模型挑毛病（不重新规划、不改数字）。

    body: {"plan": {...to_api_dict 的返回...}, "model": "可选，锁定模型"}

    设计上宁可少报也不许瞎报：每条问题必须带 evidence，否则在 `llm/checkup.py` 里被丢掉。
    """
    body = req.get("body") or {}
    plan = body.get("plan")
    if not isinstance(plan, dict):
        return _err("缺少 plan（把 /api/plan 返回的 plan 原样传进来）", 400)
    try:
        from llm.checkup import checkup
        from service.usecases import llm_client

        model = (body.get("model") or "").strip() or None
        out = checkup(plan, client=llm_client(model), enabled=True)
    except Exception as e:                      # noqa: BLE001
        return _err("体检失败：%s" % e, 500)
    return _ok(out)


def post_extras(req: HttpRequest) -> tuple[int, dict[str, Any]]:
    """四个附加能力共用一个端点，按 `action` 分派。

    body: {"action": "negotiate|audience|spiel|reverse", "plan": {...}, ...}
      · negotiate  → 超支时给三个可执行方案（每个带 overrides，前端拿去重排）
      · audience   → {"audience": "peer|parent"}，同一份行程两种说法
      · spiel      → 每站 60–100 字讲解词
      · reverse    → {"must_leave": "16:00"}，算最晚到校时间

    全部"数字本地算、模型只写话"，模型挂了一律回模板，前端不用判断有没有 Key。
    """
    from service import extras
    from service.usecases import llm_client

    body = req.get("body") or {}
    action = (body.get("action") or "").strip()
    plan = body.get("plan")
    if not isinstance(plan, dict):
        return _err("缺少 plan（把 /api/plan 返回的 plan 原样传进来）", 400)

    model = (body.get("model") or "").strip() or None
    client = llm_client(model)
    enabled = not bool(body.get("no_llm"))
    try:
        if action == "negotiate":
            out = extras.negotiate(plan, client=client, enabled=enabled)
        elif action == "audience":
            out = extras.audience(plan, which=(body.get("audience") or "peer"),
                                  client=client, enabled=enabled)
        elif action == "spiel":
            out = extras.spiel(plan, client=client, enabled=enabled)
        elif action == "reverse":
            out = extras.reverse_hint(plan, (body.get("must_leave") or "").strip())
        else:
            return _err("未知 action：%s" % action, 400)
    except Exception as e:                      # noqa: BLE001
        return _err("处理失败：%s" % e, 500)
    return _ok(out)


def post_export(req: HttpRequest) -> tuple[int, dict[str, Any]]:
    """把行程导出成 json / md / csv，直接返回文本，前端拿去下载。"""
    body = req.get("body") or {}
    fmt = (body.get("fmt") or "json").lower()
    try:
        r = _run_plan(body, body.get("scenario"), body.get("strategy"),
                      body.get("realtime", False))
    except Exception as e:                      # noqa: BLE001
        return _err("导出失败：%s" % e, 400)

    return _ok({"fmt": fmt, "filename": exporters.default_name(r, fmt),
                "content": exporters.export(r, fmt)})


def post_compare(req: HttpRequest) -> tuple[int, dict[str, Any]]:
    """同一份需求，多个算法各跑一遍 —— 网页「算法对比」页签用。

    body 形如：
        {"query": "去图书馆自习，别太赶",
         "strategies": ["stub", "random"],      # 不传 = 全部已注册算法
         "baseline": "random",                  # 不传 = 默认基线 random
         "scenario": "daily", "realtime": false}

    `realtime` 同样默认 false：对比要的是"算法之间的差异"，
    天气每次都变的话，测出来的差异就不全是算法造成的了。
    """
    body = req.get("body") or {}
    try:
        req_obj, ctx = _prepare(body, body.get("scenario"), body.get("realtime", False))
        result = compare_plans(
            req_obj,
            scenario=body.get("scenario"),
            strategies=body.get("strategies"),
            baseline=body.get("baseline") or DEFAULT_BASELINE,
            ctx=ctx,
        )
    except KeyError as e:                       # 未知算法名
        return _err(str(e).strip('"'), 400)
    except Exception as e:                      # noqa: BLE001 - 接口层兜底
        return _err("对比失败：%s" % e, 500)

    return _ok(result)


def post_reload(_req: HttpRequest) -> tuple[int, dict[str, Any]]:
    """改了 CSV / registry 之后调用，清缓存。"""
    reload_data()
    try:
        from llm import rag

        rag.clear_cache()
    except Exception:                           # noqa: BLE001
        pass
    return _ok({"reloaded": True})


def get_guide(req: HttpRequest) -> tuple[int, dict[str, Any]]:
    """导览须知：不依赖行程，随时可查（v3.2）。

    query: ``?city=pku``；不传 city 时只返回 available 清单。

    为什么单独开一个接口
    --------------------
    原来「访客速览简报」只在**生成 visit 行程之后**才出现在详细行程里，
    用户想提前看一眼入校要求根本调不出来；而 7 所新学校没建
    ``visitor_guide.json`` 时只会显示一句「未配置该校的入校须知」。
    本接口把事实层直接暴露给独立页面，并如实报告哪些目的地已配置。
    """
    from data.cities import city_info, list_campuses, list_cities
    from llm.guide import load_guide

    qd = req.get("query") or {}
    city = str(qd.get("city") or "").strip()

    campus_keys = set(list_campuses())
    available = []
    for k in list_cities():
        info = city_info(k)
        g = load_guide(k)
        name = ((info.display_name if k in campus_keys else info.name)
                if info else k)
        available.append({
            "key": k,
            "name": name,
            "kind": "campus" if k in campus_keys else "city",
            "has_guide": bool(g),
            "guide_kind": (g.get("guide_kind") or ""),
            "updated": (g.get("updated") or ""),
        })

    if not city:
        return _ok({"city": "", "guide": {}, "available": available})
    g = load_guide(city)
    if not g:
        return _ok({"city": city, "guide": {}, "available": available,
                    "reason": "该目的地暂未配置导览须知"})
    # v4.5：给点位补三平台搜索直达（服务端算，口径与行程页/导出一致）。
    # 深拷贝：不要让这次补字段污染后续 /api/guide 的读取结果。
    from service import links as links_mod

    g = copy.deepcopy(g)
    place = links_mod.city_place(city)
    for s in g.get("spots") or []:
        s["links"] = links_mod.spot_links(s, place)
    return _ok({"city": city, "guide": g, "available": available,
                "links": links_mod.plan_links(city)})


def get_checklist_ics(req: HttpRequest) -> tuple[int, dict[str, Any]]:
    """预约清单的**原始 ICS**（v4.13）：给日历客户端"订阅"用。

    返回体不是 JSON，而是 `text/calendar`；server.py / asgi_min.py 识别 `_raw`
    后直接输出字节。订阅链接里可以带 `code`，这样开了访问口令也能被日历拉取。
    """
    qd = req.get("query") or {}
    city = str(qd.get("city") or "").strip()
    if not city:
        return _err("缺少 city（先选一个目的地）", 400)
    from service import brief as brief_mod

    try:
        b = brief_mod.build_checklist(
            city, str(qd.get("date") or ""), str(qd.get("scenario") or "visit"),
            str(qd.get("open") or ""))
    except Exception as e:                      # noqa: BLE001
        return _err("生成日历失败：%s" % e, 500)
    return 200, {
        "_raw": b.get("ics") or "",
        "_content_type": "text/calendar; charset=utf-8",
        "_headers": {
            "Content-Disposition": "inline; filename=\"trip-checklist.ics\"",
            "Cache-Control": "no-cache, max-age=300",
        },
    }


def get_time(_req: HttpRequest) -> tuple[int, dict[str, Any]]:
    """标准时间（v4.10）：给"放票倒计时"一个可校准的基准。

    多源 NTP 取样、缓存 5 分钟；取不到就如实回 `synced=false` + 原因，
    前端仍然能显示倒计时，但会标明"本机时钟未校准"。
    """
    from service import clock

    info = clock.sync()
    epoch = clock.now_epoch()
    return _ok({
        "epoch_ms": round(epoch * 1000),
        "iso": clock.now_iso(),
        "synced": info["synced"],
        "source": info["source"],
        "offset_ms": round(float(info["offset_s"]) * 1000),
        "rtt_ms": info.get("rtt_ms"),
        "checked_at": info.get("checked_at"),
        "error": info.get("error", ""),
    })


def get_checklist(req: HttpRequest) -> tuple[int, dict[str, Any]]:
    """独立预约清单（v4.9）：只要目的地 + 日期，不用先生成行程。

    query: ``?city=dalian&date=2026-12-15&scenario=visit``
    """
    qd = req.get("query") or {}
    city = str(qd.get("city") or "").strip()
    if not city:
        return _err("缺少 city（先选一个目的地）", 400)
    from service import brief as brief_mod

    try:
        return _ok(brief_mod.build_checklist(
            city, str(qd.get("date") or ""), str(qd.get("scenario") or "visit"),
            str(qd.get("open") or "")))
    except Exception as e:                      # noqa: BLE001 - 清单失败不该拖垮页面
        return _err("生成预约清单失败：%s" % e, 500)


def get_links(req: HttpRequest) -> tuple[int, dict[str, Any]]:
    """点位直达（v4.6）：某目的地值得推荐的点位 + 三平台链接，不生成行程。

    query: ``?city=dalian&limit=12``

    为什么和 /api/guide 分开：导览须知是"访客事实层"（校门、预约、来源），
    点位直达是"先看看这地方长什么样"（B站/抖音/小红书搜索页）。
    两者数据来源不同，混在一个接口里会让前端分不清哪个字段是官方事实。
    """
    from service.usecases import link_spots

    qd = req.get("query") or {}
    try:
        return _ok(link_spots(str(qd.get("city") or ""), qd.get("limit") or 12))
    except ValueError as e:                    # 未知目的地：400 + 人话，不静默回退
        return _err(str(e), 400)


def get_search(req: HttpRequest) -> tuple[int, dict[str, Any]]:
    """A3 知识检索：按问题在 POI 知识语料里找证据（BM25，纯标准库）。

    query: ?q=晚上想听音乐会&city=dalian&scenario=&top=5

    返回 hits：[{poi_id,name,category,text,score,lat,lon}]。
    这是 RAG 的"R"：前端问答/解说可以先取证据再喂模型，
    没有 LLM Key 时它也是独立可用的"问答事实层"。
    """
    from llm import rag

    qd = req.get("query") or {}
    q = str(qd.get("q") or "").strip()
    try:
        top = max(1, min(20, int(qd.get("top") or 5)))
    except (TypeError, ValueError):
        top = 5
    try:
        hits = rag.search(q, city=str(qd.get("city") or "").strip() or None,
                          scenario=str(qd.get("scenario") or "").strip() or None,
                          top=top)
    except Exception as e:                      # noqa: BLE001
        return _err("检索失败：%s" % e, 500)
    return _ok({"q": q, "hits": hits})


# ---------------------------------------------------------------- 约会模式（v1.5）

def get_date_info(req: HttpRequest) -> tuple[int, dict[str, Any]]:
    """约会模式面板初始数据：商圈、影院、场次（演示数据口径原样透传）。

    query 可带 ?city=dalian。
    """
    from service.date_mode import date_info

    city = str((req.get("query") or {}).get("city") or "dalian").strip() or "dalian"
    try:
        return _ok(date_info(city=city))
    except Exception as e:                      # noqa: BLE001
        return _err("约会信息读取失败：%s" % e, 500)


def post_date_locate(req: HttpRequest) -> tuple[int, dict[str, Any]]:
    """按坐标找最近的商圈（网页「我在这里」按钮）。

    body: {"lat": 38.87, "lon": 121.56, "city": "dalian", "coord": "wgs84"}
    - `coord` 声明传入坐标的坐标系：浏览器定位是 WGS-84（默认），高德口径写 gcj02。
      服务端统一按 GCJ-02 与 POI 表比对，否则会稳定偏 ~450 米（v1.6.7 修）。
    - 距离按商圈锚点算，离线可复现，不调外部定位 API。
    """
    from service.date_mode import locate

    body = req.get("body") or {}
    try:
        lat = float(body.get("lat"))
        lon = float(body.get("lon"))
    except (TypeError, ValueError):
        return _err("缺少或非法的 lat/lon", 400)
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        return _err("lat/lon 超出合法范围", 400)
    coord = str(body.get("coord") or "wgs84").strip().lower()
    if coord not in ("wgs84", "gcj02"):
        return _err("coord 只能是 wgs84 或 gcj02", 400)
    city = str(body.get("city") or "dalian").strip() or "dalian"
    try:
        return _ok(locate(lat, lon, city=city, coord=coord))
    except ValueError as e:
        return _err("定位参数非法：%s" % e, 400)
    except Exception as e:                      # noqa: BLE001
        return _err("定位失败：%s" % e, 500)


def post_date_brief(req: HttpRequest) -> tuple[int, dict[str, Any]]:
    """约会模式一站式入口：排程 + 简报。

    body 形如::

        {"query": "想约会", "start_time": "13:00", "zone": "西安路",
         "city": "dalian", "origin": "黑石礁公园", "strategy": "date",
         "movie":  {"poi": "DL205", "time": "14:30"},
         "dinner": {"poi": "星海渔港", "time": "18:00"},
         "anchors": [ ...自定义固定安排（v1.6.3，原样透传）... ],
         "no_llm": false, "model": ""}

    - movie / dinner 是面板勾选结果，服务端转成引擎锚点（硬时刻）
    - 一句话行程（query）里**写明了**的时刻/地点优先于面板勾选（v1.6.3）：
      冲突时以文本为准，冲突过程写进 plan.meta["date_query_overrides"]，
      前端如实展示"哪里被一句话改掉了"
    - 简报与行程同一次返回：模型只措辞，时刻全部来自行程事实
    """
    from llm.date_brief import briefing as date_briefing
    from service.date_mode import anchors_from_body, query_overrides
    from service.usecases import llm_client

    body = req.get("body") or {}
    no_llm = bool(body.get("no_llm"))
    model = (body.get("model") or "").strip() or None
    zone = str(body.get("zone") or "").strip()
    city = str(body.get("city") or "").strip()
    from llm import router as _router

    _trace_mark = _router.seq()                 # A6：与 /api/plan 同口径

    overrides: dict[str, Any] = dict(body.get("overrides") or {})
    if city:
        overrides["city"] = city
    if zone:
        overrides["zone"] = zone
    if (body.get("start_time") or "").strip():
        overrides["start_time"] = body["start_time"].strip()
    if (body.get("origin") or "").strip():
        overrides["origin"] = body["origin"].strip()
    if (body.get("date") or "").strip():
        overrides["date"] = body["date"].strip()
    # v3.7：约会默认两个人 —— 预算/合计按两人显示（引擎的 cost 口径是 per_person，
    # 以前用户得自己心里乘 2；现在卡片直接算好，request.travelers 也如实带下去）。
    if not overrides.get("travelers"):
        overrides["travelers"] = int(body.get("travelers") or 2)

    # ---- 一句话优先（v1.6.3）----
    # 文本里写明的商圈 / 场次时间 / 地点覆盖面板勾选；没写的维度照旧走面板。
    city_for_parse = city or "dalian"
    qov = query_overrides(str(body.get("query") or ""), city=city_for_parse)
    conflicts: list[str] = []
    if qov.get("zone") and qov["zone"] != zone:
        if zone:
            conflicts.append("商圈以一句话为准：「%s」（面板选的是「%s」）"
                             % (qov["zone"], zone))
        overrides["zone"] = qov["zone"]
        zone = qov["zone"]

    def _merge(kind: str, label: str) -> dict | None:
        """面板勾选 ∪ 一句话：文本写了的维度覆盖面板，其余照旧。"""
        sel = body.get(kind) if isinstance(body.get(kind), dict) else {}
        poi = qov.get(kind + "_poi") or str(sel.get("poi") or "").strip()
        time = qov.get(kind + "_time") or str(sel.get("time") or "").strip()
        # v1.6.11：只说了"看电影"没说哪家 → 落到本商圈默认影院，
        # 否则这句话里最硬的时刻（场次）会被整条丢掉。
        if kind == "movie" and time and not poi:
            try:
                from service.date_mode import default_cinema

                poi = default_cinema(city_for_parse, zone) or ""
                if poi:
                    conflicts.append("影院未点名，按本商圈默认影院「%s」排" % poi)
            except Exception:                       # noqa: BLE001
                poi = ""
        if not poi or not time:
            return None
        sel_time = str(sel.get("time") or "").strip()
        if qov.get(kind + "_time") and sel_time and sel_time != qov[kind + "_time"]:
            conflicts.append("%s时间以一句话为准：%s（面板选的是 %s）"
                             % (label, qov[kind + "_time"], sel_time))
        return {"poi": poi, "time": time}

    merged_movie = _merge("movie", "电影开场")
    merged_dinner = _merge("dinner", "晚餐订座")
    # v1.6.11：一句话里给了"18:05 到 20:25"这种区间，就把区间长度当片长。
    # 数据里 120 分钟只是默认值，140 分钟的片子按 120 排，散场会错 20 分钟。
    if merged_movie and qov.get("movie_duration"):
        merged_movie = dict(merged_movie)
        merged_movie["duration_min"] = int(qov["movie_duration"])
    if merged_movie:
        body = dict(body)
        body["movie"] = merged_movie
    if merged_dinner:
        body = dict(body)
        body["dinner"] = merged_dinner

    # ---- 一句话里的"出发时刻 / 几点回学校"（v1.6.11）----
    # "下午大概两点出发…十一点之前赶回学校"：出发时刻是窗的起点，回校时刻是终点，
    # 而且返程要占用时间 —— 所以既改 end_time，也把 return_to 交给引擎补返程段。
    if qov.get("start_time") and not overrides.get("start_time"):
        overrides["start_time"] = qov["start_time"]
        conflicts.append("出发时间以一句话为准：%s" % qov["start_time"])
    if qov.get("return_by"):
        overrides["end_time"] = qov["return_by"]
        conflicts.append("回程截止以一句话为准：%s 前到" % qov["return_by"])
    if qov.get("return_requested"):
        overrides["return_to"] = "学校"

    anchors = anchors_from_body(body)
    if anchors:
        overrides["anchors"] = anchors
    if qov.get("must_visit"):
        extra = list(overrides.get("must_visit") or [])
        extra += [m for m in qov["must_visit"] if m not in extra]
        overrides["must_visit"] = extra
    # 关键：_run_plan -> _prepare 只认 body["overrides"]，
    # 这里必须把面板拼出的约束合并回去，否则全部被静默丢弃。
    body = dict(body)
    body["overrides"] = overrides

    try:
        r = _run_plan(body, body.get("scenario") or "date",
                      body.get("strategy"), body.get("realtime", False),
                      use_llm=not no_llm, model=model)
    except KeyError as e:                       # 未知算法名
        return _err(str(e).strip('"'), 400)
    except Exception as e:                      # noqa: BLE001
        return _err("约会规划失败：%s" % e, 500)

    # 冲突留痕：改了什么、为什么改，全写进 meta —— 界面与导出都能如实回放
    if conflicts or qov.get("picked"):
        r.meta["date_query_overrides"] = {
            "conflicts": conflicts,
            "picked": qov.get("picked", []),
        }

    try:
        brief = date_briefing(r, zone=zone,
                              client=llm_client(model), enabled=not no_llm)
    except Exception as e:                      # noqa: BLE001 - 简报失败不拖垮行程
        brief = {"headline": "简报生成失败（行程本身有效）：%s" % e}

    try:
        r.meta["trace"] = {"router_mode": _router.router_mode(),
                           "calls": _router.since(_trace_mark)}
    except Exception:                           # noqa: BLE001 - 观测层绝不连累主结果
        pass

    return _ok({"plan": to_api_dict(r), "map": to_map_points(r), "brief": brief,
                "cards": _plan_cards(to_api_dict(r), r)})


# ---------------------------------------------------------------- 生活模式（v3.7）


def _mode_name_of(path: str) -> str:
    """从 /api/mode/<name>/info|plan 里取出 <name>。"""
    parts = [p for p in str(path or "").strip("/").split("/") if p]
    return parts[2] if len(parts) >= 4 and parts[0] == "api" else ""


def get_mode_info(req: HttpRequest) -> tuple[int, dict[str, Any]]:
    """生活模式面板初始数据：字段、可选项、这个城市有没有数据包。

    query: ?city=dalian
    返回:`{"mode","name","icon","intro","available","reason","fields",...}`
    """
    from service import life_modes

    name = _mode_name_of(req.get("path"))
    city = str((req.get("query") or {}).get("city") or "dalian").strip() or "dalian"
    try:
        return _ok(life_modes.mode_info(name, city))
    except KeyError as e:
        return _err(str(e).strip('"'), 404)
    except Exception as e:                      # noqa: BLE001
        return _err("模式数据读取失败：%s" % e, 500)


def post_mode_plan(req: HttpRequest) -> tuple[int, dict[str, Any]]:
    """生活模式一站式规划：吃哪几顿 / 带什么回去 / 今晚去哪 / 带娃 / 独处。

    body 与 `/api/plan` 同源（query / start_time / daily_budget / no_llm …），
    额外带上该模式面板的字段（slots / taste / for / carry / age / quiet …）。

    返回:`{"plan", "map", "cards"}`。`cards` 是前端唯一的展示入口：
    plan 里是"几点到哪"，cards 里是"这顿吃什么、保质期多久、能不能带上飞机"。
    """
    from service import life_modes

    name = _mode_name_of(req.get("path"))
    if not life_modes.is_mode(name):
        return _err("未知生活模式：%s（可选：%s）"
                    % (name, life_modes.all_modes()), 404)
    body = req.get("body") or {}
    if body.get("no_llm"):
        body = {**body, "no_llm": True}
    try:
        out = life_modes.mode_plan(name, body)
    except ValueError as e:                     # 缺数据 / 参数不可行：都是"人话"错误
        return _err(str(e), 400)
    except KeyError as e:
        return _err(str(e).strip('"'), 400)
    except Exception as e:                      # noqa: BLE001
        return _err("规划失败：%s" % e, 500)
    return _ok(out)


def _plan_cards(plan_dict: dict, resp) -> list[dict]:
    """把"这次行程值得单独说的事"收成卡片（前端只认这一种形状）。

    来源三类：
      · 生活模式自己在 meta.cards 里写好的（美食/伴手礼/夜游/亲子/独处）；
      · 既有模式的可加值信息（约会双人合计、访客临走伴手礼、餐厅排队）；
      · 出错了就返回空表 —— 卡片是锦上添花，绝不能连累主结果。
    """
    from service.life_common import cards_of

    cards = list(cards_of(plan_dict))
    try:
        scenario = getattr(resp, "scenario", "") if resp is not None else ""
        city = getattr(getattr(resp, "request", None), "city", "") or ""
        if scenario == "date":
            from service.life_common import party_card

            travelers = int(getattr(getattr(resp, "request", None), "travelers", 2) or 2)
            pc = party_card(plan_dict, travelers)
            if pc:
                cards.insert(0, pc)
        if scenario == "visit":
            from service.gift_mode import gift_suggestion_card

            gc = gift_suggestion_card(city, for_who="通用")
            if gc:
                cards.append(gc)
        if scenario in ("daily", "visit", "date", "commute", "errand"):
            from service.food_mode import queue_note_card

            qc = queue_note_card(city, plan_dict)
            if qc:
                cards.append(qc)
    except Exception:                           # noqa: BLE001 - 展示层不拖垮主链路
        pass
    return cards


# ---------------------------------------------------------------- 路由表

ROUTES: list[tuple[str, str, Handler]] = [    ("GET", "/api/health", health),
    ("GET", "/api/options", get_options),
    ("GET", "/api/llm", get_llm),
    ("GET", "/api/guide", get_guide),
    ("GET", "/api/links", get_links),
    ("GET", "/api/checklist", get_checklist),
    ("GET", "/api/checklist.ics", get_checklist_ics),
    ("GET", "/api/time", get_time),
    ("POST", "/api/plan", post_plan),
("POST", "/api/plans", post_plans),
    ("POST", "/api/enrich", post_enrich),
    ("POST", "/api/brief", post_brief),
    ("POST", "/api/route", post_route),
    ("POST", "/api/route/replan", post_route_replan),
    ("POST", "/api/chat", post_chat),
    ("POST", "/api/adjust", post_adjust),
    ("POST", "/api/compare", post_compare),
    ("POST", "/api/checkup", post_checkup),
    ("POST", "/api/extras", post_extras),
    ("POST", "/api/export", post_export),
    ("POST", "/api/reload", post_reload),
    ("GET", "/api/search", get_search),
    ("GET", "/api/metrics", lambda req: get_metrics(req)),
    ("GET", "/api/usage", lambda req: get_usage(req)),
    ("GET", "/api/date/info", get_date_info),
    ("POST", "/api/date/locate", post_date_locate),
    ("POST", "/api/date/brief", post_date_brief),
]

# v3.7 生活模式：五个模式共用两个处理器，靠路径里的模式名分派。
# 逐个注册而不是改成前缀匹配：`dispatch` 的精确匹配语义不变，404 提示也能列出全部路径。
for _mode in ("food", "gift", "night", "family", "solo", "journey"):
    ROUTES.append(("GET", "/api/mode/%s/info" % _mode, get_mode_info))
    ROUTES.append(("POST", "/api/mode/%s/plan" % _mode, post_mode_plan))


# ---------------------------------------------------------------- C5 结构化日志与指标

_LOG_PATH = Path(__file__).resolve().parent.parent / "logs" / "requests.log"
_LATENCIES: list[float] = []          # 内存滚动窗口（最近 500 次），/api/metrics 用


def _metrics_middleware(method: str, path: str, query: dict, body: dict
                        ) -> tuple[int, dict[str, Any]]:
    """包一层 dispatch：一行 JSON 日志 + 延迟采样。失败不连累业务结果。"""
    import time
    t0 = time.perf_counter()
    status, payload = 500, {"ok": False, "error": "internal"}
    try:
        status, payload = dispatch(method, path, query, body)
        return status, payload
    finally:
        elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
        try:
            _LATENCIES.append(elapsed_ms)
            if len(_LATENCIES) > 500:
                del _LATENCIES[:-500]
            line = json.dumps({
                "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "method": method, "path": path,
                "status": status,
                "elapsed_ms": elapsed_ms,
            }, ensure_ascii=False)
            try:
                _LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
                with open(_LOG_PATH, "a", encoding="utf-8") as f:
                    f.write(line + "\n")
            except OSError:
                pass        # 日志写不进去（只读盘等）不影响服务
            print(line, flush=True)
        except Exception:
            pass


def get_metrics(_req: HttpRequest) -> tuple[int, dict[str, Any]]:
    """C5：延迟分位数与请求数（内存滚动窗口，重启清零）。"""
    xs = sorted(_LATENCIES)

    def _pct(p: float) -> float:
        if not xs:
            return 0.0
        i = min(len(xs) - 1, max(0, int(round(p * (len(xs) - 1)))))
        return xs[i]

    return _ok({
        "requests": len(xs),
        "p50_ms": _pct(0.50),
        "p95_ms": _pct(0.95),
        "window": 500,
        "log_path": str(_LOG_PATH),
    })


def get_usage(_req: HttpRequest) -> tuple[int, dict[str, Any]]:
    """C4：近 7 天用量看板（用户标识已脱敏）。配额关闭时也能看，只是 enabled=false。"""
    return 200, quota.usage_report()


def dispatch_logged(method: str, path: str, query: dict[str, Any] | None,
                    body: dict[str, Any] | None) -> tuple[int, dict[str, Any]]:
    """带日志/指标的 dispatch —— server.py 用这个，测试可以直接用 dispatch。"""
    return _metrics_middleware(method, path, query or {}, body or {})


def _gate(query: dict[str, Any]) -> tuple[int, dict[str, Any]] | None:
    """访问口令：把站点暴露到局域网/公网时挡一道（默认关闭）。

    为什么需要：本项目的后端是"拿着学校无限额度 Key 的代理"，一旦地址被别人知道，
    谁都能白嫖。默认只监听 127.0.0.1 就是为了这个；真要给别人用，就配 `ACCESS_CODE`，
    并把 `?code=xxx` 发给对方（前端会记住，只在第一次问）。

    没配 `ACCESS_CODE` 时**完全不影响本地开发**，返回 None 表示放行。
    """
    want = (os.environ.get("ACCESS_CODE") or "").strip()
    if not want:
        return None
    got = str((query or {}).get("code") or "").strip()
    if got == want:
        return None
    return 401, {"ok": False, "code_required": True, "error": "需要访问口令"}


def dispatch(method: str, path: str, query: dict[str, Any] | None,
             body: dict[str, Any] | None) -> tuple[int, dict[str, Any]]:
    """按路由表分发。找不到就 404，并列出可用的路径 —— 排错时省一轮猜测。"""
    denied = _gate(query or {})
    if denied is not None:
        return denied
    # v3.0/C4：配额默认关闭；开了之后只拦会烧算力的写接口
    over = quota.check_and_count(method, path, query or {})
    if over is not None:
        return over
    for m, p, fn in ROUTES:
        if m == method.upper() and p == path:
            return fn({"method": method, "path": path,
                       "query": query or {}, "body": body or {}})
    return _err("未知接口 %s %s，可用：%s" % (method, path, [p for _, p, _ in ROUTES]), 404)
