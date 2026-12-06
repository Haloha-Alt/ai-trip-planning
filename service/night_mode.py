# @author: 助手
# @since: 2026-11-22
"""夜游夜宵模式（v3.7）：晚上六点以后去哪，几点必须撤。

为什么单独做一个模式
--------------------
晚上出门的风险不在"好不好玩"，而在**白跑**和**回不去**：
咖啡 22:00 打烊、商场 21:30 关门，排晚一步就站在门口；
星海广场站地铁 22:44，错过就得打车。

所以这个模式做三件事：
1. 只用**夜间事实表**（`night_guide.csv`：夜宵/夜景/清吧/夜场 + 最佳时段）里的点；
2. 把"最佳时段"与锚点对齐（夜宵最早 20:00 出摊，就不会排 18:30 去）；
3. 读 `last_trains.csv`，算出**最晚几点必须离开**，写进卡片与 meta。
"""

from __future__ import annotations

from typing import Any

from engine.geo import haversine_km
from service import life_common as lc

DEFAULT_CITY = "dalian"
MODE = "night"


def _slot_specs() -> list[dict]:
    cfg = lc.cfg_of(MODE)
    return [s for s in (cfg.mode.get("slots") or []) if isinstance(s, dict)]


def _candidates(city: str) -> list[dict]:
    guide = lc.guide_of(MODE, city)
    out: list[dict] = []
    for p in lc.pois_of(MODE, city):
        g = guide.get(p.poi_id)
        if not g:
            continue
        out.append({
            "poi": p,
            "types": lc.split_list(g.get("night_type")),
            "from": lc.to_min(g.get("best_from")),
            "to": lc.to_min(g.get("best_to")),
            "note": str(g.get("note") or "").strip(),
        })
    return out


def _last_trains(city: str) -> list[dict]:
    """末班车表：kind/line/station/last_time。缺表返回空（如实说没有）。"""
    from data.loader import load_last_trains

    return load_last_trains(None, city)


def _retreat_time(city: str, cfg) -> tuple[str, list[dict]]:
    """最晚几点必须离开 = 最早的末班车 - 进站缓冲。没有数据就退回保守默认。"""
    buffer_min = lc.as_int(cfg.mode.get("last_train_buffer_min"), 20)
    trains = []
    for t in _last_trains(city):
        at = lc.to_min(t.get("last_time"))
        if at is None:
            continue
        trains.append({**t, "_min": at})
    if not trains:
        fallback = str(cfg.mode.get("fallback_retreat_time") or "")
        return fallback, []
    first = min(trains, key=lambda x: x["_min"])
    return lc.to_hhmm(first["_min"] - buffer_min), trains


def night_info(city: str = DEFAULT_CITY) -> dict[str, Any]:
    info = lc.base_info(MODE, city)
    cfg = lc.cfg_of(MODE)
    info["slots"] = [{"name": str(s.get("name")), "time": str(s.get("time"))}
                     for s in _slot_specs()]
    info["defaults"] = {
        "slots": [s["name"] for s in _slot_specs()],
        "start_time": str(cfg.mode.get("start_time") or "19:00"),
        "daily_budget": cfg.daily_budget,
    }
    info["fields"] = [
        lc.field("slots", "晚上想干什么", "multi",
                 options=[{"value": s["name"],
                           "label": "%s %s" % (s["time"], s["name"])}
                          for s in info["slots"]]),
        lc.field("start_time", "几点出门", "time", default=info["defaults"]["start_time"]),
        lc.field("daily_budget", "预算（元）", "number",
                 min=0, step=10, default=cfg.daily_budget),
    ]
    if not info["available"]:
        return info
    retreat, trains = _retreat_time(city, cfg)
    info["retreat_time"] = retreat
    info["last_trains"] = [{"line": t.get("line"), "station": t.get("station"),
                            "last_time": t.get("last_time"), "note": t.get("note")}
                           for t in trains]
    info["spots"] = [{
        "poi_id": c["poi"].poi_id, "name": c["poi"].name,
        "types": c["types"], "from": c["from"], "to": c["to"],
        "close_time": c["poi"].close_time, "note": c["note"],
    } for c in _candidates(city)]
    return info


def night_plan(body: dict[str, Any]) -> dict[str, Any]:
    from service.dto import to_api_dict, to_map_points

    body = dict(body or {})
    city = str(body.get("city") or DEFAULT_CITY).strip() or DEFAULT_CITY
    if not lc.has_packet(MODE, city):
        raise ValueError(lc.no_data_message(MODE, city))

    cfg = lc.cfg_of(MODE)
    notes: list[str] = []
    specs = _slot_specs()
    wanted = body.get("slots")
    if isinstance(wanted, str):
        wanted = [x.strip() for x in wanted.replace("，", ",").split(",") if x.strip()]
    names = {str(x).strip() for x in (wanted or []) if str(x).strip()}
    slots = [s for s in specs if not names or str(s.get("name")) in names]
    if not slots:
        slots = specs
    slots.sort(key=lambda s: lc.to_min(s.get("time")) or 0)

    cands = _candidates(city)
    if not cands:
        raise ValueError("「%s」夜间数据不完整（没有可用的夜间点位）。" % city)

    start_floor = lc.to_min(body.get("start_time")) or 0
    budget = float(body.get("daily_budget") or cfg.daily_budget or 0)
    spend_cap = budget * 0.9 if budget > 0 else 0.0
    used: set[str] = set()
    picked: list[dict] = []
    spent = 0.0
    prev = None
    for slot in slots:
        types = [str(x) for x in (slot.get("night_types") or [])]
        pool = [c for c in cands
                if c["poi"].poi_id not in used
                and (not types or any(t in c["types"] for t in types))]
        if not pool:
            notes.append("%s：夜间数据里没有符合条件的点（已跳过）" % slot.get("name"))
            continue
        at = max(lc.to_min(slot.get("time")) or 0, start_floor)
        timed: list[dict] = []
        for c in pool:
            best_from = c["from"] if c["from"] is not None else at
            # 出摊时间晚于锚点的，直接顺延到出摊时刻（夜市 20:00 才开）
            t = max(at, best_from)
            dur = lc.as_int(slot.get("duration_min"), 60)
            close = lc.to_min(c["poi"].close_time)
            if close is not None and t + dur > close:
                continue
            timed.append({"c": c, "t": t})
        if not timed:
            notes.append("%s：候选点在这个时段都打烊了（已跳过）" % slot.get("name"))
            continue
        timed, broke = lc.within_budget(timed, lambda e: float(e["c"]["poi"].cost or 0),
                                        spend_cap, spent)
        if broke:
            notes.append("%s：预算不够这一站（剩余约 %.0f 元），已跳过。"
                         % (slot.get("name"), max(0.0, spend_cap - spent)))
            continue
        best = max(
            timed,
            key=lambda e: (float(e["c"]["poi"].score or 0.5)
                           - (min(0.3, haversine_km(prev.lat, prev.lon,
                                                    e["c"]["poi"].lat, e["c"]["poi"].lon) / 8.0)
                              if prev is not None else 0.0)))
        used.add(best["c"]["poi"].poi_id)
        spent += float(best["c"]["poi"].cost or 0)
        prev = best["c"]["poi"]
        picked.append({"slot": slot, "c": best["c"], "time": best["t"]})

    if not picked:
        raise ValueError("「%s」排不出夜间行程：换一个晚一点的时间，或去掉某个想玩的类型。" % city)

    anchors = [{
        "poi": x["c"]["poi"].poi_id,
        "time": lc.to_hhmm(x["time"]),
        "duration_min": lc.as_int(x["slot"].get("duration_min"), 60),
        "label": "%s · %s" % (x["slot"].get("name"), x["c"]["poi"].name),
    } for x in picked]
    anchors = lc.schedule_anchors(MODE, anchors, cfg, city)
    for x, a in zip(picked, anchors):
        x["time"] = lc.to_min(a["time"]) or x["time"]

    resp = lc.plan_with_anchors(MODE, city, anchors, body)
    retreat, trains = _retreat_time(city, cfg)
    if not trains:
        notes.append("没有该城市的末班车数据，按保守口径建议 %s 前撤离。" % retreat)

    resp.meta["night"] = {
        "city": city, "retreat_time": retreat,
        "last_trains": [{k: t.get(k) for k in ("kind", "line", "station", "last_time", "note")}
                        for t in trains],
        "stops": [{
            "slot": x["slot"].get("name"), "time": lc.to_hhmm(x["time"]),
            "name": x["c"]["poi"].name, "poi_id": x["c"]["poi"].poi_id,
            "type": x["c"]["types"], "close_time": x["c"]["poi"].close_time,
            "note": x["c"]["note"],
        } for x in picked],
        "notes": list(notes),
    }
    lc.attach_cards(resp, night_cards(resp.meta["night"], notes))
    d = to_api_dict(resp)
    return {"plan": d, "map": to_map_points(resp), "cards": lc.cards_of(d)}


def night_cards(meta: dict, notes: list[str] | None = None) -> list[dict]:
    stops = meta.get("stops") or []
    if not stops:
        return []
    lines = ["%s %s · %s（%s 关门）"
             % (s.get("time"), s.get("slot"), s.get("name"), s.get("close_time"))
             for s in stops]
    sections = []
    for s in stops:
        rows = [lc.row("时间", "%s · %s" % (s.get("time"), s.get("slot"))),
                lc.row("类型", "、".join(s.get("type") or []) or "—"),
                lc.row("关门", s.get("close_time") or "未知")]
        if s.get("note"):
            rows.append(lc.row("注意", s["note"]))
        sections.append({"title": s.get("name"), "rows": rows})

    card_notes = list(notes or [])
    if meta.get("retreat_time"):
        card_notes.insert(0, "最晚 **%s** 必须离开（末班车 + 进站缓冲）。"
                             % meta["retreat_time"])
    for t in (meta.get("last_trains") or [])[:3]:
        card_notes.append("%s %s %s 末班 %s%s"
                          % (t.get("kind") or "", t.get("line") or "",
                             t.get("station") or "", t.get("last_time") or "",
                             ("（%s）" % t["note"]) if t.get("note") else ""))
    return [lc.card("🌙", "今晚这样走",
                    "%d 站 · 最晚 %s 撤" % (len(stops), meta.get("retreat_time") or "—"),
                    lines=lines, sections=sections, notes=card_notes)]
