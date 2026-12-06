# @author: 助手
# @since: 2026-11-22
"""生活模式共用层（v3.7）：美食 / 伴手礼 / 夜游 / 亲子 / 独处。

为什么这五个模式要单独一层
--------------------------
它们和 daily / visit / date 的差别不在"去几个点"，而在**产出形状**：
用户要的是"今天吃哪三顿、每顿点什么""带什么回去、在哪买、能不能带上飞机"，
而不是一张被算法排出来的站表。所以：

1. **数字仍归引擎**：锚点时刻、在途分钟、预算校验、迟到告警全部复用
   `engine/strategies.py` 的 `date_plan`（锚点切段）。本层只负责"选哪家、几点"。
2. **事实来自数据包**：菜品/价格/排队/保质期/适龄/安静度都在
   `data/cities/<key>/*.csv`；代码里不写任何具体店名或数值。
3. **没有数据就如实说**：这五个模式都按城市建包（与 date 的 `city_date` 同口径，
   宁缺毋假）。缺包时不借用别的城市，也不编，直接告诉用户"该城市暂无"。

对外三个函数
------------
    mode_info(mode, city)      -> 面板初始数据（可选项/字段/是否可用）
    mode_plan(mode, body)      -> 一次完整规划（plan + map + cards）
    cards_of(plan_dict)        -> 从 plan.meta 里取出卡片给前端渲染

卡片是**纯展示结构**（icon/title/sub/lines/sections/notes），前端只认这一种形状，
所以五个模式的界面渲染代码只有一份。
"""

from __future__ import annotations

from typing import Any

from engine.config import ScenarioConfig, load_scenario
from engine.geo import haversine_km
from engine.models import POI


# 模式注册表：图标、名字、数据包、事实表、事实表主键。
# **只描述"数据在哪"**，业务数值仍全部写在 config/scenarios/*.toml。
MODES: dict[str, dict[str, str]] = {
    "food": {
        "name": "美食模式", "icon": "🍜",
        "intro": "到了这座城，先吃明白：早中晚加夜宵，每顿吃什么、去哪家、排多久队。",
        "packet": "pois_food.csv", "guide": "food_guide.csv", "key": "poi_id",
    },
    "gift": {
        "name": "伴手礼模式", "icon": "🎁",
        "intro": "回去带什么：买什么、去哪买、多少钱、保质期多久、能不能带上飞机。",
        "packet": "pois_gift.csv", "guide": "gifts.csv", "key": "shop_id",
    },
    "night": {
        "name": "夜游夜宵", "icon": "🌙",
        "intro": "晚上六点以后去哪：夜景、夜宵、末班车几点，几点必须撤。",
        "packet": "pois_night.csv", "guide": "night_guide.csv", "key": "poi_id",
    },
    "family": {
        "name": "亲子带娃", "icon": "🧒",
        "intro": "带孩子出门：适龄、推车能不能进、哪里换尿布、中午必须留出午睡。",
        "packet": "pois_date.csv", "guide": "family_guide.csv", "key": "poi_id",
    },
    "solo": {
        "name": "一人食 / 独处", "icon": "☕",
        "intro": "一个人的半天：安静、有吧台位、能坐久一点，不尴尬。",
        "packet": "pois_date.csv", "guide": "solo_guide.csv", "key": "poi_id",
    },
    "journey": {
        "name": "全程模式", "icon": "🧳",
        "intro": "从订机票/高铁票开始：去程、住宿、每天玩什么、伴手礼、返程与预算，一条链给全。",
        "packet": "pois_date.csv", "guide": "journey_transport.csv", "key": "poi_id",
    },
}

LIFE_MODES = tuple(MODES)


# ---------------------------------------------------------------- 小工具


def to_min(text: str) -> int | None:
    """'HH:MM' -> 分钟；非法返回 None（绝不抛异常）。"""
    try:
        hh, mm = str(text or "").strip().split(":")
        h, m = int(hh), int(mm)
    except (TypeError, ValueError):
        return None
    if not (0 <= h < 24 and 0 <= m < 60):
        return None
    return h * 60 + m


def to_hhmm(minutes: int) -> str:
    minutes = int(minutes) % (24 * 60)
    return "%02d:%02d" % (minutes // 60, minutes % 60)


def as_int(value: Any, default: int = 0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def split_list(value: Any) -> list[str]:
    """数据表里的 'a|b' / 数组 / 单值统一成字符串列表。"""
    if isinstance(value, (list, tuple, set)):
        return [str(x).strip() for x in value if str(x).strip()]
    return [x.strip() for x in str(value or "").split("|") if x.strip()]


def cfg_of(mode: str) -> ScenarioConfig:
    return load_scenario(mode)


def mode_meta(mode: str) -> dict[str, str]:
    return MODES.get(mode) or {}


def pois_of(mode: str, city: str) -> list[POI]:
    """该模式在当前城市的点位表（走 data/loader 的 `city_pois:` 路由）。"""
    from data.loader import load_pois

    return load_pois(cfg_of(mode), city)


def guide_of(mode: str, city: str) -> dict[str, dict]:
    """事实表 -> {主键: 行}。缺表返回空字典（由上层如实报"暂无数据"）。"""
    from data.loader import city_packet

    meta = mode_meta(mode)
    filename = meta.get("guide") or ""
    key = meta.get("key") or "poi_id"
    if not filename:
        return {}
    out: dict[str, dict] = {}
    for row in city_packet(city, filename):
        k = str(row.get(key) or "").strip()
        if k:
            out[k] = row
    return out


def has_packet(mode: str, city: str) -> bool:
    """这个城市有没有这个模式的数据包（点位表 + 事实表都要有）。"""
    from data.loader import has_city_file

    meta = mode_meta(mode)
    return bool(city) and has_city_file(city, meta.get("packet", "")) \
        and has_city_file(city, meta.get("guide", ""))


def available_cities(mode: str) -> list[dict[str, str]]:
    """哪些城市有这个模式的数据包（前端下拉只列这些）。"""
    from data.cities import city_info, list_cities

    out: list[dict[str, str]] = []
    for key in list_cities():
        if not has_packet(mode, key):
            continue
        info = city_info(key)
        out.append({"key": key, "name": (info.name if info else "") or key})
    return out


def no_data_message(mode: str, city: str) -> str:
    """缺数据包时的**人话**：说清楚为什么没有、哪里有。"""
    meta = mode_meta(mode)
    avail = available_cities(mode)
    names = "、".join(c["name"] for c in avail) or "（暂无）"
    return ("「%s」暂无%s数据包：这个模式按城市各自建包，不借用别的城市的数据。"
            "目前有数据的是：%s。可在 data/cities/<key>/ 下补 %s 与 %s。"
            % (city or "该城市", meta.get("name", mode), names,
               meta.get("packet", "点位表"), meta.get("guide", "事实表")))


# ---------------------------------------------------------------- 卡片


def card(icon: str, title: str, sub: str = "", lines: list[str] | None = None,
         sections: list[dict] | None = None,
         notes: list[str] | None = None) -> dict[str, Any]:
    """纯展示卡片。前端只认这一种形状，五个模式共用一份渲染代码。"""
    return {
        "icon": icon,
        "title": title,
        "sub": sub,
        "lines": [str(x) for x in (lines or []) if str(x).strip()],
        "sections": [s for s in (sections or []) if s],
        "notes": [str(x) for x in (notes or []) if str(x).strip()],
    }


def row(k: str, v: Any) -> dict[str, str]:
    return {"k": str(k), "v": str(v)}


def attach_cards(resp, cards: list[dict]) -> None:
    """把卡片挂到 plan.meta.cards —— 前端与导出都从这一处取。"""
    if not cards:
        return
    resp.meta["cards"] = list(cards)


def cards_of(plan_dict: dict | None) -> list[dict]:
    """从 to_api_dict 的结果里取卡片（没有就是空表，前端不渲染）。"""
    meta = (plan_dict or {}).get("meta") or {}
    cards = meta.get("cards")
    return cards if isinstance(cards, list) else []


def party_card(plan_dict: dict, travelers: int = 2) -> dict | None:
    """「两个人合计」卡片（v3.7 补 date 模式的老缺口：以前只显示人均）。

    引擎的 cost 口径是 **per_person**，所以合计 = 人均 × 人数；
    这不是新事实，只是把用户本来要自己乘的那一步算给他看。
    """
    days = (plan_dict or {}).get("days") or []
    per = round(sum(float(d.get("total_cost") or 0) for d in days), 1)
    if per <= 0:
        return None
    n = max(1, int(travelers or 1))
    if n == 1:
        return None
    return card("👥", "两个人合计",
                "人均 ¥%.0f × %d 人 = ¥%.0f" % (per, n, per * n),
                lines=["人均 ¥%.0f（门票 + 餐饮 + 交通）" % per,
                       "%d 人合计约 ¥%.0f" % (n, per * n)],
                notes=["按人头花费 × 人数估算；电影票/称重海鲜以现场为准。"])


# ---------------------------------------------------------------- 规划


def plan_with_anchors(mode: str, city: str, anchors: list[dict],
                      body: dict[str, Any] | None = None,
                      overrides: dict[str, Any] | None = None):
    """按锚点跑一次引擎排程（与 date 模式同一条路）。

    - `anchors` 由各模式自己选好（哪个点、几点、待多久）；
    - 时间窗默认取"最早锚点 → 最晚锚点 + 缓冲"，不越过场景的 day_start/day_end；
    - 预算/人数/实时数据照旧透传，**不做任何业务裁决**。
    """
    from service.usecases import (
        apply_overrides, build_request, plan_context_for, plan_from_request,
    )

    body = body or {}
    cfg = cfg_of(mode)
    starts = [to_min(a.get("time")) for a in anchors]
    ends = [to_min(a.get("time")) + as_int(a.get("duration_min"), 60)
            for a in anchors]
    day_lo = to_min(cfg.day_start) or 0
    day_hi = to_min(cfg.day_end) or 24 * 60

    def _pick(body_key: str, fallback: int, lo: int, hi: int) -> str:
        v = str(body.get(body_key) or "").strip()
        m = to_min(v)
        if m is None:
            m = fallback
        return to_hhmm(max(lo, min(hi, m)))

    earliest = min([x for x in starts if x is not None] or [day_lo])
    latest = max([x for x in ends if x is not None] or [day_hi])
    ov: dict[str, Any] = {
        "city": city,
        "anchors": anchors,
        # 锚点已定死站数：top_n 给足，避免"节奏系数"把某一顿挤掉
        "top_n": max(1, len(anchors)),
        "start_time": _pick("start_time", earliest - 10, day_lo, day_hi),
        "end_time": _pick("end_time", latest + 30, day_lo, day_hi),
    }
    if body.get("daily_budget") not in (None, ""):
        ov["daily_budget"] = body.get("daily_budget")
    if body.get("travelers") not in (None, ""):
        ov["travelers"] = body.get("travelers")
    if body.get("date"):
        ov["date"] = str(body.get("date")).strip()
    if overrides:
        ov.update(overrides)

    req = build_request(text=str(body.get("query") or ""), scenario=mode,
                        overrides={}, use_llm=False)
    req = apply_overrides(req, {k: v for k, v in ov.items()
                                if v not in (None, "")})
    ctx = plan_context_for(req, enabled=bool(body.get("realtime")))
    strategy = str(body.get("strategy") or "").strip() or cfg.default_strategy
    return plan_from_request(req, scenario=mode, strategy=strategy, ctx=ctx)


def schedule_anchors(mode: str, items: list[dict], cfg: ScenarioConfig, city: str,
                     mobility: str = "", margin: int = 2) -> list[dict]:
    """把锚点按"上一站离开 + 在途时间"顺延，保证不会因为走路 1 分钟就报锚点迟到。

    为什么必须做这一步
    ------------------
    锚点是"到点必须已经开始"，而引擎算 arrive 时会把上一站到这一站的在途时间加上。
    服务层凭"理想时刻"写 21:00 的夜宵，上一站 21:00 才离开，引擎就会如实报
    "21:01 抵达，晚于锚点 21:00" —— 这不是数据错，而是**排的人没留赶路时间**。
    这里用与引擎完全相同的一套取边规则（`_edge_between`）先算一遍，把锚点顺延。

    取边规则必须同源：矩阵边、距离自适应、公交等车时间都在 `_edge_between` 里，
    自己另写一套估算只会制造 1~2 分钟的假迟到与假等待。
    """
    from engine.models import PlanRequest
    from engine.strategies import _edge_between

    out: list[dict] = []
    pois = {p.poi_id: p for p in pois_of(mode, city)}
    req = PlanRequest(city=city, mobility=mobility or cfg.default_mode)
    prev = None
    prev_leave = 0
    for it in items:
        poi = pois.get(str(it.get("poi") or ""))
        at = to_min(it.get("time")) or 0
        dur = as_int(it.get("duration_min"), 60)
        if prev is not None and poi is not None:
            edge = _edge_between(prev, poi, req, cfg)
            need = prev_leave + int(round(edge.minutes)) + max(0, margin)
            at = max(at, need)
        out.append({**it, "time": to_hhmm(at)})
        prev = poi
        prev_leave = at + dur
    return out


def within_budget(cands: list[dict], price_of, cap: float,
                  spent: float) -> tuple[list[dict], bool]:
    """按预算筛候选：返回 (能负担的候选, 是否全部超预算)。

    `cap <= 0` 表示不限预算。**全部超预算时返回空表 + True**，由调用方决定
    "跳过这一站并说明"还是"选最便宜的"—— 生活模式里前者更诚实：
    预算 100 却排了 112 的三站，用户到了店里才发现钱不够。
    """
    if cap is None or cap <= 0:
        return list(cands), False
    ok = [c for c in cands if spent + price_of(c) <= cap + 1e-9]
    return (ok, False) if ok else ([], True)


# ---------------------------------------------------------------- 面板


def field(key: str, label: str, kind: str = "text", **kw) -> dict[str, Any]:
    """面板字段（前端通用渲染器认的几种类型）。"""
    out = {"key": key, "label": label, "type": kind}
    out.update({k: v for k, v in kw.items() if v is not None})
    return out


def base_info(mode: str, city: str) -> dict[str, Any]:
    """每个模式的 info 都以这几个字段开头，前端据此决定怎么画。"""
    meta = mode_meta(mode)
    avail = available_cities(mode)
    ready = has_packet(mode, city)
    return {
        "mode": mode,
        "name": meta.get("name", mode),
        "icon": meta.get("icon", "🧩"),
        "intro": meta.get("intro", ""),
        "city": city,
        "available": ready,
        "reason": "" if ready else no_data_message(mode, city),
        "cities": avail,
        "data_hint": "data/cities/%s/%s + %s" % (
            city or "<key>", meta.get("packet", ""), meta.get("guide", "")),
    }
