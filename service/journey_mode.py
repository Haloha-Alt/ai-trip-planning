# @author: 助手
# @since: 2026-11-23
"""全程模式（v3.10）：从订机票/高铁票开始，到返程与伴手礼结束，一条链给全。

它解决的问题
------------
用户做一趟旅行要在四五个 App 之间来回切：订票、订房、查攻略、排每天行程、买特产。
每一次切换都要重新算"来不来得及、钱够不够、会不会误机" —— 这就是"纠结"的来源。
全程模式把这些**收进一次请求**：

    去程班次 → 抵达（机场/车站）→ 住哪 → 每天玩什么/吃什么 →
    最后一天买伴手礼 → 返程班次 → 预算与待确认清单

怎么做到"不另起炉灶"
--------------------
1. **班次/房价/特产都是数据**：`journey_transport.csv` / `stays.csv` / `gifts.csv`；
2. **每天仍由引擎排**：抵达日、畅游日、返程日各给一个时间窗，锚点分别是
   "落地/出站""特产店""返程站"，其余交给 `date` 策略（锚点切段 + 段内贪心）；
3. **景点 + 特产店 + 机场车站同一张候选表**：靠场景配置的 `extra_pois`（v3.10 新增），
   不复制点位、不改契约；
4. **订票只给"可订信息"，不假装能下单**：班次是示例数据，卡片明确写"去 12306/航司 App 下单"。

诚实边界
--------
* 班次/票价/房价都是**示例数据**（`source=demo`），不能当实时库存；
* 机场/车站坐标是手填近似值（`source=seed`），地图上画空心圈；
* 城市没有全程数据包时直接报"暂无"，不借别的城市。
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from engine import constraints
from engine.geo import haversine_km, estimate_minutes
from engine.models import DayPlan, PlanRequest, PlanResponse
from service import life_common as lc

DEFAULT_CITY = "dalian"
MODE = "journey"

CARRY = {"plane": "飞机", "train": "高铁", "car": "自驾", "any": ""}


# ---------------------------------------------------------------- 数据


def _packet_ok(city: str) -> bool:
    from data.loader import has_city_file

    return all(has_city_file(city, f) for f in
               ("pois_date.csv", "journey_transport.csv", "stays.csv"))


def _available_cities() -> list[dict[str, str]]:
    from data.cities import city_info, list_cities

    out = []
    for key in list_cities():
        if _packet_ok(key):
            info = city_info(key)
            out.append({"key": key, "name": (info.name if info else "") or key})
    return out


def _transport(city: str) -> list[dict]:
    from data.loader import city_packet

    return [r for r in city_packet(city, "journey_transport.csv") if r.get("mode")]


def _stays(city: str) -> list[dict]:
    from data.loader import city_packet

    return city_packet(city, "stays.csv")


def _pois(city: str):
    return lc.pois_of(MODE, city)


def _origins(city: str) -> list[str]:
    seen: list[str] = []
    for r in _transport(city):
        if str(r.get("direction")) == "outbound":
            o = str(r.get("from_city") or "").strip()
            if o and o not in seen:
                seen.append(o)
    return seen


def _hub(place: str, mode: str, pois) -> Any:
    """把"周水子机场/大连北站"这种文字对上点位表里的机场/车站。

    只在**机场/车站**类点位里匹配：否则"周水子机场"会先命中"周水子机场特产店"，
    于是抵达第一站变成去买海参、返程锚点也变成了特产店。
    """
    hubs = [p for p in pois if p.category in ("机场", "车站")]
    place = (place or "").strip()
    for p in hubs:
        if p.name == place:
            return p
    for p in hubs:
        if place and (place in p.name or p.name in place):
            return p
    want = "机场" if "飞机" in (mode or "") else "车站"
    for p in hubs:
        if p.category == want:
            return p
    return hubs[0] if hubs else None


def _at_hub(shop) -> bool:
    """这家特产店就在机场/车站里（应该放在返程前最后一站买）。"""
    name = shop.name or ""
    return "机场" in name or "站前" in name or "车站" in name


# ---------------------------------------------------------------- 选班次 / 住宿


def _pick_leg(rows: list[dict], direction: str, origin: str,
              pref: str) -> dict:
    want = {"plane": "飞机", "train": "高铁"}.get(pref or "", "")
    city_key = "from_city" if direction == "outbound" else "to_city"
    pool = [r for r in rows
            if str(r.get("direction")) == direction
            and str(r.get(city_key) or "").strip() == origin
            and (not want or want in str(r.get("mode") or ""))]
    if not pool:
        options = sorted({str(r.get(city_key) or "").strip() for r in rows
                          if str(r.get("direction")) == direction})
        raise ValueError("「%s」没有%s班次数据；可选出发城市：%s。"
                         % (origin, ("飞机" if want == "飞机" else
                                    ("高铁" if want == "高铁" else "交通")),
                            "、".join(o for o in options if o)))
    if direction == "outbound":
        # 去程：上午出发、下午前到最省心；同等条件下便宜优先
        def key(r: dict):
            dep = lc.to_min(r.get("depart")) or 0
            arr = lc.to_min(r.get("arrive")) or 0
            early = 0 if 6 * 60 <= dep <= 12 * 60 and arr <= 17 * 60 else 1
            return (early, float(r.get("price") or 0), dep)
    else:
        # 返程：下午/傍晚走，上午还能买伴手礼
        def key(r: dict):
            dep = lc.to_min(r.get("depart")) or 0
            late = 0 if dep >= 15 * 60 else 1
            return (late, float(r.get("price") or 0), dep)
    return min(pool, key=key)


def _pick_stay(stays: list[dict], budget_pp: float) -> dict:
    if not stays:
        raise ValueError("该城市没有住宿数据（stays.csv）。")
    ordered = sorted(stays, key=lambda s: float(s.get("price_per_night") or 0))
    if budget_pp <= 0:
        return ordered[len(ordered) // 2] if len(ordered) > 1 else ordered[0]
    if budget_pp <= 1500:
        return ordered[0]
    if budget_pp <= 3000:
        mid = [s for s in ordered if float(s.get("price_per_night") or 0) <= 400]
        return mid[-1] if mid else ordered[0]
    return ordered[-1]


# ---------------------------------------------------------------- 面板


def journey_info(city: str = DEFAULT_CITY) -> dict[str, Any]:
    from datetime import datetime

    info = lc.base_info(MODE, city)
    info["available"] = bool(city) and _packet_ok(city)
    info["cities"] = _available_cities()
    if not info["available"]:
        names = "、".join(c["name"] for c in info["cities"]) or "（暂无）"
        info["reason"] = ("「%s」暂无全程数据包：需要 pois_date.csv + journey_transport.csv + "
                          "stays.csv（景点 + 班次 + 住宿）。目前有：%s。"
                          % (city or "该城市", names))
        info["fields"] = []
        return info

    cfg = lc.cfg_of(MODE)
    origins = _origins(city)
    start_default = (datetime.now() + timedelta(days=7)).date().isoformat()
    info["defaults"] = {
        "origin": origins[0] if origins else "",
        "start_date": start_default,
        "days": 3,
        "travelers": 2,
        "daily_budget": 3000,
        "transport": "any",
        "interests": ["经典景点", "美食"],
        "gift_for": str(cfg.mode.get("default_gift_for") or "通用"),
        "carry": str(cfg.mode.get("default_carry") or "any"),
    }
    info["fields"] = [
        lc.field("origin", "从哪出发", "select",
                 options=[{"value": o, "label": o} for o in origins]),
        lc.field("start_date", "出发日期", "date", default=start_default),
        lc.field("days", "玩几天", "number",
                 min=lc.as_int(cfg.mode.get("min_days"), 2),
                 max=lc.as_int(cfg.mode.get("max_days"), 6), default=3),
        lc.field("travelers", "几个人", "number", min=1, max=10, default=2),
        lc.field("daily_budget", "总预算（元/人，含往返交通与住宿）", "number",
                 min=0, step=500, default=3000),
        lc.field("transport", "去程/返程偏好", "select", options=[
            {"value": "any", "label": "不限（按时间与价格挑）"},
            {"value": "plane", "label": "飞机"},
            {"value": "train", "label": "高铁"},
        ]),
        lc.field("interests", "想玩什么", "multi", options=[
            {"value": "经典景点", "label": "经典景点"},
            {"value": "海边", "label": "海边"},
            {"value": "博物馆", "label": "博物馆"},
            {"value": "拍照", "label": "拍照打卡"},
            {"value": "美食", "label": "吃好吃的"},
        ]),
        lc.field("gift_for", "伴手礼送谁", "select", options=[
            {"value": "通用", "label": "通用"},
            {"value": "长辈", "label": "长辈"},
            {"value": "同事", "label": "同事"},
            {"value": "朋友", "label": "朋友"},
            {"value": "孩子", "label": "孩子"},
        ]),
        lc.field("carry", "怎么带回去", "select", options=[
            {"value": "any", "label": "都行"},
            {"value": "plane", "label": "坐飞机"},
            {"value": "train", "label": "高铁"},
        ]),
    ]
    info["origins"] = origins
    info["transport_options"] = [
        {"direction": r.get("direction"), "origin": r.get("from_city"),
         "mode": r.get("mode"), "no": r.get("service_no"),
         "depart": r.get("depart"), "arrive": r.get("arrive"),
         "price": r.get("price")}
        for r in _transport(city)
    ]
    info["stays"] = _stays(city)
    return info


# ---------------------------------------------------------------- 规划


def _shop_near_hub(shop, hub) -> bool:
    """特产店要和返程站点匹配：机场店只适合坐飞机，站前店只适合坐火车。

    不匹配的话会出现"在机场买完海鲜干货，再横穿城市去火车站"这种荒唐路线。
    """
    name = shop.name or ""
    hub_name = hub.name or ""
    if "机场" in name and "机场" not in hub_name:
        return False
    if ("站前" in name or "车站" in name) and "站" not in hub_name:
        return False
    return True


def _day_request(city: str, *, day_date: str, start: int, end: int,
                 top_n: int, interests: list[str], anchors: list[dict],
                 travelers: int, daily_budget: float,
                 exclude: list[str] | None = None) -> PlanRequest:
    from service.usecases import apply_overrides, build_request

    ov: dict[str, Any] = {
        "city": city,
        "date": day_date,
        "start_time": lc.to_hhmm(start),
        "end_time": lc.to_hhmm(end),
        "top_n": max(1, top_n),
        "travelers": travelers,
        "interests": interests,
        "anchors": anchors,
    }
    if exclude:
        ov["exclude_poi_ids"] = list(exclude)
    if daily_budget > 0:
        ov["daily_budget"] = round(daily_budget, 2)
    req = build_request(text="", scenario=MODE, overrides={}, use_llm=False)
    return apply_overrides(req, ov)


def journey_plan(body: dict[str, Any]) -> dict[str, Any]:
    from service.dto import to_api_dict, to_map_points
    from service.usecases import plan_from_request

    body = dict(body or {})
    city = str(body.get("city") or DEFAULT_CITY).strip() or DEFAULT_CITY
    if not _packet_ok(city):
        raise ValueError(
            "「%s」暂无全程数据包：需要 pois_date.csv + journey_transport.csv + stays.csv。"
            "目前有：%s。" % (city, "、".join(c["name"] for c in _available_cities()) or "（暂无）"))

    cfg = lc.cfg_of(MODE)
    notes: list[str] = []
    origins = _origins(city)
    origin = str(body.get("origin") or (origins[0] if origins else "")).strip()
    if origin not in origins:
        raise ValueError("出发城市「%s」不在全程数据里；可选：%s。"
                         % (origin, "、".join(origins)))

    days = max(lc.as_int(cfg.mode.get("min_days"), 2),
               min(lc.as_int(cfg.mode.get("max_days"), 6),
                   lc.as_int(body.get("days"), 3)))
    travelers = max(1, min(10, lc.as_int(body.get("travelers"), 2)))
    budget = float(body.get("daily_budget") or 0)
    pref = str(body.get("transport") or "any").strip()
    gift_for = str(body.get("gift_for") or cfg.mode.get("default_gift_for") or "通用")
    carry_key = str(body.get("carry") or cfg.mode.get("default_carry") or "any")
    if carry_key not in CARRY:
        carry_key = "any"
    interests = lc.split_list(body.get("interests")) or ["经典景点", "美食"]

    try:
        start_day = date.fromisoformat(str(body.get("start_date") or "").strip())
    except ValueError:
        start_day = date.today() + timedelta(days=7)

    rows = _transport(city)
    out_leg = _pick_leg(rows, "outbound", origin, pref)
    ret_leg = _pick_leg(rows, "return", origin, pref)
    stay = _pick_stay(_stays(city), budget)
    nights = max(1, days - 1)

    pois = _pois(city)
    hub_in = _hub(str(out_leg.get("to_place") or ""), str(out_leg.get("mode") or ""), pois)
    hub_out = _hub(str(ret_leg.get("from_place") or ""), str(ret_leg.get("mode") or ""), pois)
    if hub_in is None or hub_out is None:
        raise ValueError("数据里找不到%s的机场/车站点位，无法把抵达与返程接进行程。"
                         % city)

    # ---- 伴手礼：用伴手礼模式的选品逻辑，预算取"人均预算 × 比例"，有上限 ----
    share = float(cfg.mode.get("souvenir_share") or 0.15)
    cap = float(cfg.mode.get("souvenir_cap") or 800)
    gift_budget = min(cap, budget * travelers * share) if budget > 0 else cap
    gift_notes: list[str] = []
    try:
        from service.gift_mode import pick_gift_items

        gift_items = pick_gift_items(city, for_who=gift_for, carry_key=carry_key,
                                     budget=gift_budget,
                                     max_items=lc.as_int(cfg.mode.get("max_gift_shops"), 2) * 3,
                                     notes=gift_notes)
    except Exception as e:                      # noqa: BLE001 - 伴手礼失败不拖垮全程
        gift_items = []
        notes.append("伴手礼这次没排出来：%s" % e)
    notes.extend(gift_notes)
    gift_shops: list = []
    for i in gift_items:
        if i["shop"].poi_id not in [s.poi_id for s in gift_shops]:
            gift_shops.append(i["shop"])
    gift_shops = [s for s in gift_shops if _shop_near_hub(s, hub_out)]
    gift_shops = gift_shops[:lc.as_int(cfg.mode.get("max_gift_shops"), 2)]
    shop_ids = {s.poi_id for s in gift_shops}
    gift_items = [i for i in gift_items if i["shop"].poi_id in shop_ids]

    # ---- 预算拆解（人均口径）----
    transport_pp = float(out_leg.get("price") or 0) + float(ret_leg.get("price") or 0)
    rooms = max(1, (travelers + 1) // 2)
    stay_total = float(stay.get("price_per_night") or 0) * nights * rooms
    stay_pp = stay_total / travelers
    souvenir_total = sum(float(i["price"] or 0) for i in gift_items)
    fixed_pp = transport_pp + stay_pp + souvenir_total / travelers
    remaining_pp = (budget - fixed_pp) if budget > 0 else 0.0
    local_day_budget = (remaining_pp / days) if remaining_pp > 0 else 0.0
    if budget > 0 and remaining_pp <= 0:
        notes.append("预算 %.0f 元/人 不够覆盖往返交通+住宿+伴手礼（已占 %.0f），"
                     "当地餐饮门票只能按最低配排。" % (budget, fixed_pp))

    arrive = lc.to_min(out_leg.get("arrive")) or 10 * 60
    depart = lc.to_min(ret_leg.get("depart")) or 18 * 60
    checkin_min = lc.as_int(
        cfg.mode.get("flight_checkin_min" if "飞机" in str(ret_leg.get("mode")) else "train_checkin_min"),
        60)
    transfer = lc.as_int(cfg.mode.get("transfer_min"), 45)
    # 返程：最晚几点必须到站/到机场 = 起飞/发车 - 提前量；从市区出发再减接驳
    hub_time = max(6 * 60, depart - checkin_min - transfer)
    hub_leave_center = max(6 * 60, hub_time - transfer)

    day_plans: list[DayPlan] = []
    warnings: list[str] = []
    visited: set[str] = set()          # 多天去重：第 1 天去过的地方第 2 天不再排
    from engine.strategies import _edge_between

    # 特产店与机场/车站不进"景点候选"：它们只在返程日/抵达日当锚点。
    # 两套数据放在同一张候选表里（extra_pois），不排掉就会串味。
    gift_tags = set(cfg.mode.get("gift_tags") or [])
    hub_cats = set(cfg.mode.get("hub_categories") or [])
    static_excluded = {p.poi_id for p in pois
                       if (gift_tags and set(p.tags) & gift_tags)
                       or (p.category in hub_cats)}

    for idx in range(1, days + 1):
        day_date = (start_day + timedelta(days=idx - 1)).isoformat()
        anchors: list[dict] = []
        if idx == 1:
            start = min(arrive, 21 * 60)
            end = 21 * 60
            top_n = lc.as_int(cfg.mode.get("top_n_arrival"), 3)
            anchors = [{"poi": hub_in.poi_id, "time": lc.to_hhmm(arrive),
                        "duration_min": lc.as_int(cfg.mode.get("arrival_buffer_min"), 25),
                        "label": "抵达 · 取行李/出站"}]
            theme = "抵达日"
        elif idx == days:
            start = 9 * 60
            end = min(23 * 60, hub_time + 30)
            top_n = lc.as_int(cfg.mode.get("top_n_return"), 4)
            theme = "返程日"
            # 特产店：上午买，并且**先算一遍真实赶路时间**，赶不上站/机场的店直接不排。
            # 只按"离返程还有多久"估算是不够的：两家店可能在城市两头。
            shop_anchors: list[dict] = []
            t = max(start, 9 * 60)
            # 机场/站里的店放在返程前最后一站；市区店上午先买。
            ordered = ([s for s in gift_shops if not _at_hub(s)]
                       + [s for s in gift_shops if _at_hub(s)])
            for shop in ordered:
                open_at = lc.to_min(shop.open_time) or 0
                when = max(open_at, hub_time - 60) if _at_hub(shop) else max(t, open_at)
                shop_anchors.append({"poi": shop.poi_id, "time": lc.to_hhmm(when),
                                     "duration_min": 30,
                                     "label": "买伴手礼 · %s" % shop.name})
                if not _at_hub(shop):
                    t = when + 50
            shop_anchors.sort(key=lambda a: lc.to_min(a["time"]) or 0)
            shop_anchors = lc.schedule_anchors(MODE, shop_anchors, cfg, city)
            probe = PlanRequest(city=city, mobility=cfg.default_mode)
            poi_of = {p.poi_id: p for p in pois}
            keep: list[dict] = []
            for a in shop_anchors:
                p = poi_of.get(a["poi"])
                if p is None:
                    continue
                leave = (lc.to_min(a["time"]) or 0) + 30
                travel = int(round(_edge_between(p, hub_out, probe, cfg).minutes))
                if leave + travel <= hub_time - 20:
                    keep.append(a)
            dropped = len(shop_anchors) - len(keep)
            if dropped > 0:
                notes.append("返程时间不够：%d 家特产店没排（买完赶不上车/机），"
                             "其余建议前一天晚上买。" % dropped)
            anchors = keep
            gift_shops = [s for s in gift_shops if s.poi_id in {a["poi"] for a in keep}]
            shop_ids = {s.poi_id for s in gift_shops}
            gift_items = [i for i in gift_items if i["shop"].poi_id in shop_ids]
            souvenir_total = sum(float(i["price"] or 0) for i in gift_items)
            anchors.append({"poi": hub_out.poi_id, "time": lc.to_hhmm(hub_time),
                            "duration_min": 20,
                            "label": "返程 · 提前 %d 分钟到站/到机场" % checkin_min})
        else:
            start = 9 * 60
            end = 21 * 60
            top_n = lc.as_int(cfg.mode.get("top_n_regular"), 5)
            theme = "畅游日"

        req = _day_request(city, day_date=day_date, start=start, end=end,
                           top_n=top_n, interests=interests, anchors=anchors,
                           travelers=travelers, daily_budget=local_day_budget,
                           exclude=sorted(visited | static_excluded))
        resp = plan_from_request(req, scenario=MODE, strategy="date")
        day = resp.days[0] if resp.days else DayPlan(day_index=idx)
        day.day_index = idx
        day.date = day_date
        day.theme = theme
        day_plans.append(day)
        # 每天都是单独调用引擎（单日请求的 day_index 恒为 1），告警前缀要改成真实第几天，
        # 否则第 4 天的关门问题会显示成「[Day1]」。
        for w in resp.warnings:
            warnings.append(str(w).replace("[Day1]", "[Day%d]" % idx, 1))
        visited.update(it.poi_id for it in day.items)

    # ---- 汇总：日程 + 预算 + 全约束再检查一次 ----
    req_all = PlanRequest(city=city, days=days, start_time="09:00", end_time="21:00",
                          travelers=travelers, interests=interests, date=start_day.isoformat())
    out = PlanResponse(request=req_all, days=day_plans, warnings=[],
                       strategy="journey", scenario=MODE,
                       generated_at=datetime.now().isoformat(timespec="seconds"))
    out.metrics = constraints.score(out, cfg)

    local_pp = sum(float(d.total_cost or 0) for d in day_plans)
    total_group = transport_pp * travelers + stay_total + local_pp * travelers + souvenir_total
    total_pp = total_group / travelers
    over = (total_pp - budget) if budget > 0 else 0.0
    if budget > 0 and over > 0:
        warnings.insert(0, "BUDGET_OVER: 全程人均约 %.0f 元，超出预算 %.0f 元"
                           "（交通 %.0f + 住宿 %.0f + 当地 %.0f + 伴手礼 %.0f/人）"
                           % (total_pp, over, transport_pp, stay_pp, local_pp,
                              souvenir_total / travelers))

    out.meta["journey"] = {
        "origin": origin, "destination": city,
        "start_date": start_day.isoformat(), "days": days, "nights": nights,
        "travelers": travelers, "budget_pp": budget or None,
        "outbound": dict(out_leg), "return": dict(ret_leg),
        "stay": dict(stay), "rooms": rooms,
        "gift": {"for": gift_for, "carry": CARRY.get(carry_key, "") or "不限",
                 "items": [{"item": i["item"], "price": i["price"], "shop": i["shop"].name,
                            "shelf_life": i["shelf_life"], "carry": i["carry"]}
                           for i in gift_items],
                 "shops": [{"poi_id": s.poi_id, "name": s.name, "address": s.address}
                           for s in gift_shops]},
        "budget": {"transport_pp": round(transport_pp, 1),
                   "stay_pp": round(stay_pp, 1),
                   "local_pp": round(local_pp, 1),
                   "souvenir_total": round(souvenir_total, 1),
                   "souvenir_pp": round(souvenir_total / travelers, 1),
                   "total_pp": round(total_pp, 1),
                   "total_group": round(total_group, 1),
                   "over_pp": round(max(0.0, over), 1)},
        "checkin_min": checkin_min, "transfer_min": transfer,
        "arrival_buffer_min": lc.as_int(cfg.mode.get("arrival_buffer_min"), 25),
        "hub_time": lc.to_hhmm(hub_time), "hub_leave_center": lc.to_hhmm(hub_leave_center),
        "notes": list(notes),
    }
    # 说明性文字只进卡片与 meta；warnings 留给真正的约束问题（如 BUDGET_OVER），
    # 否则"班次示例"这类说明会按条扣 feasibility。
    out.warnings = warnings
    lc.attach_cards(out, journey_cards(out.meta["journey"]))
    d = to_api_dict(out)
    return {"plan": d, "map": to_map_points(out), "cards": lc.cards_of(d)}


# ---------------------------------------------------------------- 卡片


def _leg_rows(leg: dict, label: str) -> list[dict]:
    return [
        lc.row(label, "%s %s" % (leg.get("mode") or "", leg.get("service_no") or "")),
        lc.row("时刻", "%s → %s（%s 分钟）"
               % (leg.get("depart"), leg.get("arrive"), leg.get("duration_min"))),
        lc.row("站点", "%s → %s" % (leg.get("from_place"), leg.get("to_place"))),
        lc.row("票价", "¥%.0f / 人（示例价）" % float(leg.get("price") or 0)),
    ]


def journey_cards(meta: dict) -> list[dict]:
    cards: list[dict] = []
    nights = meta.get("nights") or 1
    travelers = meta.get("travelers") or 1
    stay = meta.get("stay") or {}
    out_leg, ret_leg = meta.get("outbound") or {}, meta.get("return") or {}
    budget = meta.get("budget") or {}
    gift = meta.get("gift") or {}
    notes = meta.get("notes") or []

    # 1) 总览
    cards.append(lc.card(
        "🧳", "全程总览",
        "%s → %s · %d 天 %d 晚 · %d 人"
        % (meta.get("origin"), meta.get("destination"), meta.get("days"), nights, travelers),
        lines=[
            "去程：%s %s %s–%s" % (out_leg.get("mode"), out_leg.get("service_no"),
                                  out_leg.get("depart"), out_leg.get("arrive")),
            "返程：%s %s %s–%s" % (ret_leg.get("mode"), ret_leg.get("service_no"),
                                  ret_leg.get("depart"), ret_leg.get("arrive")),
            "住宿：%s · %s（¥%.0f/晚 × %d 晚）"
            % (stay.get("zone"), stay.get("kind"),
               float(stay.get("price_per_night") or 0), nights),
            "人均合计约 ¥%.0f%s" % (
                budget.get("total_pp") or 0,
                ("（预算 ¥%.0f，超 ¥%.0f）" % (meta.get("budget_pp"), budget.get("over_pp"))
                 if budget.get("over_pp") else "（预算内）") if meta.get("budget_pp") else ""),
        ],
        notes=["班次、票价、房价均为**示例数据**，下单前请按实际日期核对。",
               "这条链把订票、住宿、每日安排、伴手礼、返程放在同一份计划里，减少来回比价。"],
    ))

    # 2) 去程
    rows = _leg_rows(out_leg, "班次")
    rows += [
        lc.row("提前", "%d 分钟到站/到机场" % (meta.get("checkin_min") or 60)),
        lc.row("抵达后", "取行李/出站约 %d 分钟，再进城约 %d 分钟"
               % (meta.get("arrival_buffer_min") or 25, meta.get("transfer_min") or 45)),
    ]
    cards.append(lc.card("✈️", "去程", "订票信息可直接照着买", sections=[
        {"title": "%s → %s" % (out_leg.get("from_place"), out_leg.get("to_place")),
         "rows": rows}],
        notes=["购票：12306（高铁）/ 航司 App 或 OTA（飞机）；带身份证。",
               "行李：充电宝随身、液体托运；高铁对大件行李更宽松。"]))

    # 3) 住宿
    cards.append(lc.card("🏨", "住哪", "%s · %d 晚 · %d 间" % (
        stay.get("zone") or "—", nights, meta.get("rooms") or 1),
        sections=[{"title": "%s（%s）" % (stay.get("zone"), stay.get("area")),
                   "rows": [lc.row("类型", stay.get("kind") or "—"),
                            lc.row("每晚", "¥%.0f / 间（示例价）"
                                   % float(stay.get("price_per_night") or 0)),
                            lc.row("共", "¥%.0f / %d 人" % (
                                float(stay.get("price_per_night") or 0) * nights
                                * (meta.get("rooms") or 1), travelers)),
                            lc.row("为什么", stay.get("note") or "—")]}],
        notes=["按 2 人 1 间估算；带娃或三人以上请按实际房型调整。"]))

    # 4) 伴手礼
    items = gift.get("items") or []
    gift_rows = [lc.row(i["item"], "¥%.0f · %s · %s" % (
        i["price"], i.get("shop") or "", ("保质 " + i["shelf_life"]) if i.get("shelf_life") else ""))
        for i in items]
    shop_rows = [lc.row(s["name"], s.get("address") or "—") for s in (gift.get("shops") or [])]
    sections = []
    if gift_rows:
        sections.append({"title": "买什么（送%s）" % (gift.get("for") or "通用"), "rows": gift_rows})
    if shop_rows:
        sections.append({"title": "在哪买", "rows": shop_rows})
    cards.append(lc.card(
        "🎁", "返程伴手礼",
        "最后一天上午买 · %d 件 · 约 ¥%.0f" % (len(items), budget.get("souvenir_total") or 0),
        lines=["采购时段已排进返程日（特产店 → 机场/车站），不额外占一天。"] if items else
              ["这次没有排到合适的伴手礼（可能预算或携带方式限制）。"],
        sections=sections,
        notes=["携带方式：%s —— 清单已按这个口径排除带不走的。" % (gift.get("carry") or "不限"),
               "价格为参考价，出发前建议电话确认有货。"]))

    # 5) 返程
    rows = _leg_rows(ret_leg, "班次")
    rows += [
        lc.row("最晚出发", "%s 从市区出发（%s 前到站/到机场）"
               % (meta.get("hub_leave_center"), meta.get("hub_time"))),
        lc.row("提前", "%d 分钟到站/到机场" % (meta.get("checkin_min") or 60)),
    ]
    cards.append(lc.card("🚄", "返程", "买完伴手礼直接走", sections=[
        {"title": "%s → %s" % (ret_leg.get("from_place"), ret_leg.get("to_place")),
         "rows": rows}],
        notes=["伴手礼易碎品随身、液体托运；海鲜冷冻类不能带上飞机。",
               "若班次延误，优先改签而不是压缩到站时间。"]))

    # 6) 预算
    b = budget
    cards.append(lc.card(
        "💰", "预算汇总（人均）",
        "合计约 ¥%.0f / 人 · %d 人共 ¥%.0f"
        % (b.get("total_pp") or 0, travelers, b.get("total_group") or 0),
        sections=[{"title": "钱花在哪", "rows": [
            lc.row("往返交通", "¥%.0f" % (b.get("transport_pp") or 0)),
            lc.row("住宿", "¥%.0f" % (b.get("stay_pp") or 0)),
            lc.row("当地吃玩", "¥%.0f" % (b.get("local_pp") or 0)),
            lc.row("伴手礼", "¥%.0f（%d 人共 ¥%.0f）"
                   % (b.get("souvenir_pp") or 0, travelers, b.get("souvenir_total") or 0)),
            lc.row("合计", "¥%.0f / 人" % (b.get("total_pp") or 0)),
        ]}],
        notes=[("预算 ¥%.0f/人，超出 ¥%.0f" % (meta.get("budget_pp"), b.get("over_pp")))
               if (b.get("over_pp") or 0) > 0 else
               ("预算 ¥%.0f/人，还有余量" % meta.get("budget_pp"))
               if meta.get("budget_pp") else "未设预算：按示例价估算。",
               "交通与住宿为示例价；当地花费来自景点/餐饮数据的人均估算。"]))

    # 7) 待确认
    confirm = ["班次为示例数据：请按出发日核对实际车次/航班与票价。",
               "房价为示例价：下单前确认可取消政策与是否含早。",
               "景点开放时间与门票以官方为准（数据里标了来源与核对日期）。",
               "证件（身份证/学生证）、天气、限行；海边注意风大。"]
    if notes:
        confirm.extend(str(n) for n in notes[:3])
    cards.append(lc.card("📋", "出发前要确认的", "", lines=confirm))
    return cards
