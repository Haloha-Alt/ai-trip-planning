# @author: 乙
# @reviewer: 甲
# @since: 2026-10-28
"""行程解说：把一张时间表变成"人能读的一段话"。

两种模式，**永远有结果**
------------------------
- 没有 `LLM_API_KEY`：用规则模板拼（说清"去哪、待多久、花多少钱、为什么排这时"），
  断网、答辩机器没配 Key 都能完整演示。
- 有 Key：交给模型写更自然的解说，但**必须经过 `llm/guard.py`**，
  拿不到就退回规则文本 —— 页面不会因为模型抽风而空白。

写进哪里（契约只增字段，这里一个字段都不用加）
---------------------------------------------
- `DayPlan.theme`     ← 当天主题（如"自习 · 用餐"）
- `ItineraryItem.tips`← 每站一句话
- `resp.meta["narrative"]` ← `{"summary": "...", "days": [{"day","theme","note"}]}`
"""

from __future__ import annotations

from typing import Any

from engine.models import PlanResponse
from llm.prompts import NARRATE_SYSTEM, NARRATE_USER

# 单次解说最多带多少站给模型（太多会超 token，且收益递减）
MAX_ITEMS_FOR_LLM = 12

# v3.0/A5：三种口吻。文案只加在规则骨架外面，不改动任何行程数据，
# 也不会覆盖模型写出来的 summary（只是前后各挂一句称呼/提示）。
TONE_STYLES: dict[str, dict[str, str]] = {
    "neutral": {"prefix": "", "suffix": "", "day_prefix": ""},
    "freshman": {"prefix": "同学，这份行程给你排好啦～",
                 "suffix": "路上注意安全，玩得开心！", "day_prefix": "今天的路线："},
    "parent": {"prefix": "您好，以下是本次出行的安排说明。",
               "suffix": "以上安排已考虑时间与往返安全，供您参考。", "day_prefix": "当日安排："},
}
LENGTHS = ("short", "normal", "detailed")


def apply_style(base: dict[str, Any], tone: str | None = None,
                length: str | None = None) -> dict[str, Any]:
    """给规则解说套口吻/长度。**默认（neutral+normal）原样返回**，老行为逐字不变。"""
    t = (tone or "neutral").strip().lower()
    ln = (length or "normal").strip().lower()
    if t not in TONE_STYLES:
        t = "neutral"
    if ln not in LENGTHS:
        ln = "normal"
    if t == "neutral" and ln == "normal":
        return base

    st = TONE_STYLES[t]
    days = [dict(d, note=(st["day_prefix"] + (d.get("note") or ""))
                 if st["day_prefix"] else (d.get("note") or ""))
            for d in (base.get("days") or [])]

    summary = base.get("summary") or ""
    if ln == "short":
        # 只留前两个分句："1 天 3 站，总花费 12 元。"
        # 不能按"。"切 —— 规则汇总常常整段只有一个句号，切完跟没切一样。
        parts = [x for x in summary.split("，") if x.strip()]
        summary = ("，".join(parts[:2]).rstrip("，。") + "。") if len(parts) > 2 \
            else (summary.split("。")[0] + "。")
    elif ln == "detailed":
        summary = summary + " " + " ".join(d["note"] for d in days)
    if st["prefix"]:
        summary = st["prefix"] + " " + summary
    if st["suffix"]:
        summary = summary + " " + st["suffix"]

    out = dict(base, summary=summary, days=days)
    out["style"] = {"tone": t, "length": ln}
    return out


def _theme_of(day) -> str:
    """当天主题：取各站分类的前两个，拼成"图书馆 · 食堂"。"""
    cats: list[str] = []
    for it in day.items:
        c = (it.category or "").strip()
        if c and c not in cats:
            cats.append(c)
    return " · ".join(cats[:2]) or ("第 %d 天" % day.day_index)


def _rule_tip(it) -> str:
    """规则解说：一句话说清"这站值不值"。"""
    parts = []
    if it.stay_min:
        parts.append("建议停留 %d 分钟" % it.stay_min)
    parts.append("免费" if not it.cost else "人均 %.0f 元" % it.cost)
    if it.reason:
        parts.append(it.reason)
    if it.transport and it.transport.mode not in ("start", ""):
        parts.append("从上一站 %s 约 %.0f 分钟"
                     % (it.transport.mode, it.transport.minutes))
    return "，".join(parts) + "。"


def _day_note(day) -> str:
    if not day.items:
        return "这一天是空的 —— 多半是时间窗太短，或候选都被过滤掉了。"
    head = day.items[0]
    tail = day.items[-1]
    return ("%s 出发，%s 收尾，共 %d 站，停留 %d 分钟、在途 %.0f 分钟，花费 %.0f 元。"
            % (head.arrive, tail.leave, len(day.items), day.total_stay_min,
               day.total_travel_min, day.total_cost))


def rule_narrative(resp: PlanResponse) -> dict[str, Any]:
    """不依赖模型也能用的解说（也是模型失败时的兜底）。"""
    days = []
    for d in resp.days:
        days.append({"day": d.day_index, "theme": _theme_of(d), "note": _day_note(d)})

    m = resp.metrics
    total_items = sum(len(d.items) for d in resp.days)
    total_cost = sum(d.total_cost for d in resp.days)
    summary = ("%d 天 %d 站，总花费 %.0f 元，满意度 %.2f、可行性 %.2f，总分 %.4f。"
               % (len(resp.days), total_items, total_cost,
                  m.satisfaction, m.feasibility,
                  m.overall(resp.meta.get("weights") or None)))
    return {"summary": summary, "days": days,
            "items": {it.poi_id: _rule_tip(it) for d in resp.days for it in d.items}}


def _items_text(resp: PlanResponse) -> str:
    lines = []
    for d in resp.days:
        lines.append("第 %d 天：" % d.day_index)
        for it in d.items:
            lines.append("  %s %s（%s，停留 %d 分钟，花费 %.0f）"
                         % (it.arrive, it.name, it.category or "未分类",
                            it.stay_min, it.cost))
    return "\n".join(lines[:MAX_ITEMS_FOR_LLM * 2])


def narrate(resp: PlanResponse, client=None, use_llm: bool = True,
            tone: str | None = None, length: str | None = None) -> PlanResponse:
    """给行程加上主题、解说与汇总。**就地写回并返回同一个对象**（便于链式调用）。

    :param client: 大模型客户端；传 None 或未配置 Key 时自动走规则
    :param use_llm: 显式关掉模型（测试里用，保证结果确定）
    :param tone / length: v3.0/A5 口吻与长度；都留空 = 与 1.0 逐字一致
    """
    base = rule_narrative(resp)
    data = base

    if use_llm:
        from llm.guard import guarded_json

        try:
            got = guarded_json(
                client, NARRATE_SYSTEM,
                NARRATE_USER.format(city=resp.request.city or "", items=_items_text(resp)),
                fallback=base, on_warn=resp.warnings.append, tag="narrate",
                retries=0, client_kwargs={"timeout": 10.0})
        except Exception:                       # noqa: BLE001 - 解说永远不能拖垮主流程
            got = base
        if isinstance(got, dict) and isinstance(got.get("items"), dict):
            # 只接收"看起来像解说"的句子，其余一律用规则文本，避免半截输出
            merged = dict(base["items"])
            for k, v in got["items"].items():
                if isinstance(v, str) and 4 <= len(v) <= 120:
                    merged[str(k)] = v
            data = dict(base, items=merged)
            if isinstance(got.get("summary"), str) and got["summary"].strip():
                data["summary"] = got["summary"].strip()

    data = apply_style(data, tone, length)   # A5：措辞层，放在 LLM 结果与规则兜底之后

    tips = data.get("items") or {}
    for d in resp.days:
        d.theme = d.theme or _theme_of(d)
        for it in d.items:
            it.tips = it.tips or tips.get(it.poi_id, "") or _rule_tip(it)

    resp.meta["narrative"] = {
        "summary": data.get("summary") or base["summary"],
        "days": data.get("days") or base["days"],
    }
    if data.get("style"):
        resp.meta["narrative"]["style"] = data["style"]
    return resp


def summary_line(resp: PlanResponse) -> str:
    """一行解说（命令行 / 日志用）。"""
    n = (resp.meta.get("narrative") or {}).get("summary")
    return n or rule_narrative(resp)["summary"]
