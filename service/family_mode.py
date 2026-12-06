# @author: 助手
# @since: 2026-11-22
"""亲子带娃模式（v3.7）：适龄、推车、母婴室、午睡窗。

带娃出门的硬约束不是"想去哪"，而是：
    · 孩子几岁 → 有些点根本玩不了（1.2 米以下进不了的项目）；
    · 带没带推车 → 推车进不去的地方等于去不了；
    · 中午必须留白 → 午睡窗口不排任何点，否则下午全程崩。

事实来自 `data/cities/<key>/family_guide.csv`（适龄区间/推车/母婴室/停留上限），
点位复用城市约会包。**年龄/推车是硬过滤，母婴室是软加分** —— 没有母婴室不等于
不能去，但会排在后面，并在卡片上写明。
"""

from __future__ import annotations

from typing import Any

from engine.geo import haversine_km
from service import life_common as lc

DEFAULT_CITY = "dalian"
MODE = "family"


def _flag(value: Any) -> bool:
    return str(value or "").strip().lower() in ("y", "yes", "1", "true", "是", "有")


def _candidates(city: str) -> list[dict]:
    guide = lc.guide_of(MODE, city)
    out: list[dict] = []
    for p in lc.pois_of(MODE, city):
        g = guide.get(p.poi_id)
        if not g:
            continue
        out.append({
            "poi": p,
            "age_min": lc.as_int(g.get("age_min"), 0),
            "age_max": lc.as_int(g.get("age_max"), 99),
            "stroller": _flag(g.get("stroller")),
            "baby_room": _flag(g.get("baby_room")),
            "nap_ok": _flag(g.get("nap_ok")),
            "stay_max": lc.as_int(g.get("stay_max"), 0),
            "note": str(g.get("note") or "").strip(),
        })
    return out


def _slot_specs() -> list[dict]:
    cfg = lc.cfg_of(MODE)
    return [s for s in (cfg.mode.get("slots") or []) if isinstance(s, dict)]


def family_info(city: str = DEFAULT_CITY) -> dict[str, Any]:
    info = lc.base_info(MODE, city)
    cfg = lc.cfg_of(MODE)
    info["defaults"] = {
        "age": lc.as_int(cfg.mode.get("default_age"), 5),
        "stroller": bool(cfg.mode.get("stroller_default")),
        "daily_budget": cfg.daily_budget,
    }
    info["fields"] = [
        lc.field("age", "孩子几岁", "number",
                 min=lc.as_int(cfg.mode.get("age_min"), 0),
                 max=lc.as_int(cfg.mode.get("age_max"), 14),
                 default=info["defaults"]["age"]),
        lc.field("stroller", "推车", "select", options=[
            {"value": "yes", "label": "带推车（只看推车能进的地方）"},
            {"value": "no", "label": "不带推车"},
        ], default="yes" if info["defaults"]["stroller"] else "no"),
        lc.field("daily_budget", "预算（元 / 人）", "number",
                 min=0, step=50, default=cfg.daily_budget),
    ]
    if not info["available"]:
        return info
    info["spots"] = [{
        "poi_id": c["poi"].poi_id, "name": c["poi"].name,
        "category": c["poi"].category,
        "age_min": c["age_min"], "age_max": c["age_max"],
        "stroller": c["stroller"], "baby_room": c["baby_room"],
        "note": c["note"],
    } for c in _candidates(city)]
    info["nap_window"] = [str(x) for x in (cfg.mode.get("nap_window") or [])]
    return info


def family_plan(body: dict[str, Any]) -> dict[str, Any]:
    from service.dto import to_api_dict, to_map_points

    body = dict(body or {})
    city = str(body.get("city") or DEFAULT_CITY).strip() or DEFAULT_CITY
    if not lc.has_packet(MODE, city):
        raise ValueError(lc.no_data_message(MODE, city))

    cfg = lc.cfg_of(MODE)
    notes: list[str] = []
    age = lc.as_int(body.get("age"), lc.as_int(cfg.mode.get("default_age"), 5))
    stroller_req = str(body.get("stroller") or "yes").strip().lower() != "no"
    cap_stay = lc.as_int(cfg.mode.get("stay_cap_min"), 120)
    max_stops = lc.as_int(cfg.mode.get("max_stops"), 3)
    lunch_time = str(cfg.mode.get("lunch_time") or "12:00")
    lunch_dur = lc.as_int(cfg.mode.get("lunch_duration_min"), 90)
    nap = [str(x) for x in (cfg.mode.get("nap_window") or [])]

    cands = [c for c in _candidates(city)
             if c["age_min"] <= age <= c["age_max"]
             and (not stroller_req or c["stroller"])]
    if not cands:
        raise ValueError("没有适合 %d 岁、%s的亲子点位；换个年龄或关掉「带推车」试试。"
                         % (age, "推车可进" if stroller_req else "不限推车"))

    activities = [c for c in cands if (c["poi"].category or "") != "餐饮"]
    meals = [c for c in cands if (c["poi"].category or "") == "餐饮"]
    if not activities:
        raise ValueError("适合 %d 岁的活动点位为空（数据包里只有餐厅）。" % age)

    slots = _slot_specs()
    if not slots:
        raise ValueError("亲子场景缺少 [mode.slots] 配置。")

    used: set[str] = set()
    picked: list[dict] = []
    prev = None
    budget = float(body.get("daily_budget") or cfg.daily_budget or 0)
    spend_cap = budget * 0.9 if budget > 0 else 0.0
    spent = 0.0

    def _choose(pool: list[dict], slot: dict) -> dict | None:
        nonlocal prev
        pool = [c for c in pool if c["poi"].poi_id not in used]
        if not pool:
            return None

        def score(c: dict) -> float:
            s = float(c["poi"].score or 0.5)
            if c["baby_room"]:
                s += 0.06            # 有母婴室加分，但不是硬门槛
            if c["stroller"]:
                s += 0.04
            if prev is not None:
                s -= min(0.30, haversine_km(prev.lat, prev.lon,
                                           c["poi"].lat, c["poi"].lon) / 8.0)
            return s

        best = max(pool, key=score)
        return best

    for slot in slots:
        if len(picked) >= max(0, max_stops):
            notes.append("已排满 %d 站：带娃一天再多就走不动了。" % max_stops)
            break
        kind = str(slot.get("kind") or "activity")
        pool = meals if kind == "meal" else activities
        pool, broke = lc.within_budget(pool, lambda c: float(c["poi"].cost or 0),
                                       spend_cap, spent)
        if broke:
            notes.append("%s：预算不够这一站（剩余约 %.0f 元），已跳过。"
                         % (slot.get("name"), max(0.0, spend_cap - spent)))
            continue
        best = _choose(pool, slot)
        if best is None:
            notes.append("%s：没有合适的%s候选（已跳过）" % (
                slot.get("name"), "餐厅" if kind == "meal" else "活动"))
            continue
        dur = lc.as_int(slot.get("duration_min"), 90)
        if best["stay_max"]:
            dur = min(dur, best["stay_max"])
        dur = min(dur, cap_stay)
        used.add(best["poi"].poi_id)
        spent += float(best["poi"].cost or 0)
        prev = best["poi"]
        picked.append({"slot": slot, "c": best, "duration": dur})

    if not picked:
        raise ValueError("排不出亲子行程：候选点都不可用。")

    anchors = [{
        "poi": x["c"]["poi"].poi_id,
        "time": str(x["slot"].get("time")),
        "duration_min": x["duration"],
        "label": "%s · %s" % (x["slot"].get("name"), x["c"]["poi"].name),
    } for x in picked]
    anchors = lc.schedule_anchors(MODE, anchors, cfg, city)
    for x, a in zip(picked, anchors):
        x["time"] = a["time"]

    resp = lc.plan_with_anchors(MODE, city, anchors, body)
    resp.meta["family"] = {
        "city": city, "age": age, "stroller": stroller_req,
        "nap_window": nap,
        "stops": [{
            "slot": x["slot"].get("name"), "time": x.get("time"),
            "name": x["c"]["poi"].name, "poi_id": x["c"]["poi"].poi_id,
            "age_min": x["c"]["age_min"], "age_max": x["c"]["age_max"],
            "stroller": x["c"]["stroller"], "baby_room": x["c"]["baby_room"],
            "duration": x["duration"], "note": x["c"]["note"],
        } for x in picked],
        "notes": list(notes),
    }
    lc.attach_cards(resp, family_cards(resp.meta["family"]))
    d = to_api_dict(resp)
    return {"plan": d, "map": to_map_points(resp), "cards": lc.cards_of(d)}


def family_cards(meta: dict) -> list[dict]:
    stops = meta.get("stops") or []
    if not stops:
        return []
    lines = ["%s %s · %s（约 %d 分钟）"
             % (s.get("time"), s.get("slot"), s.get("name"), s.get("duration") or 0)
             for s in stops]
    sections = []
    for s in stops:
        rows = [lc.row("适龄", "%d-%d 岁" % (s.get("age_min") or 0, s.get("age_max") or 99)),
                lc.row("推车", "可以推" if s.get("stroller") else "推车不便"),
                lc.row("母婴室", "有" if s.get("baby_room") else "未标注"),
                lc.row("建议停留", "约 %d 分钟" % (s.get("duration") or 0))]
        if s.get("note"):
            rows.append(lc.row("注意", s["note"]))
        sections.append({"title": "%s（%s）" % (s.get("name"), s.get("slot")),
                         "rows": rows})
    notes = list(meta.get("notes") or [])
    nap = meta.get("nap_window") or []
    if len(nap) == 2:
        notes.insert(0, "午睡窗口 %s–%s 不排任何点：午饭后就近休息，下午再出发。"
                        % (nap[0], nap[1]))
    notes.append("适龄与母婴室为数据包记录，出行前建议再确认一次（尤其临时改造/闭馆）。")
    return [lc.card("🧒", "带娃这样排",
                    "%d 岁 · %s · %d 站"
                    % (meta.get("age") or 0,
                       "带推车" if meta.get("stroller") else "不带推车",
                       len(stops)),
                    lines=lines, sections=sections, notes=notes)]
