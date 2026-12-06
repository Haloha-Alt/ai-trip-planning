# @author: 助手
# @since: 2026-11-22
"""一人食 / 独处模式（v3.7）：一个人的半天，安静、能坐、不尴尬。

这个模式不追求"多去几个点"，而是三件一个人出门才在意的事：
    · 安静度 —— 商场中庭的咖啡和面海的一人位是两种体验；
    · 有没有吧台/小桌 —— 一个人点一桌菜会尴尬；
    · 能坐多久 —— 咖啡馆不赶人，才敢带本书坐一下午。

事实来自 `data/cities/<key>/solo_guide.csv`（安静度 1-5 / 吧台位 / 可坐时长），
点位复用城市约会包。安静度是**硬门槛**（低于配置下限不进候选），
吧台位与可坐时长是加分与上限。
"""

from __future__ import annotations

from typing import Any

from engine.geo import haversine_km
from service import life_common as lc

DEFAULT_CITY = "dalian"
MODE = "solo"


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
            "quiet": lc.as_int(g.get("quiet"), 3),
            "bar_seat": _flag(g.get("bar_seat")),
            "solo_ok": _flag(g.get("solo_ok")),
            "stay_max": lc.as_int(g.get("stay_max"), 0),
            "note": str(g.get("note") or "").strip(),
        })
    return out


def _slot_specs() -> list[dict]:
    cfg = lc.cfg_of(MODE)
    return [s for s in (cfg.mode.get("slots") or []) if isinstance(s, dict)]


def solo_info(city: str = DEFAULT_CITY) -> dict[str, Any]:
    info = lc.base_info(MODE, city)
    cfg = lc.cfg_of(MODE)
    info["defaults"] = {
        "quiet": lc.as_int(cfg.mode.get("min_quiet"), 3),
        "stay": lc.as_int(cfg.mode.get("default_stay_min"), 90),
        "daily_budget": cfg.daily_budget,
    }
    info["fields"] = [
        lc.field("quiet", "想要的安静程度（1-5）", "number", min=1, max=5,
                 default=info["defaults"]["quiet"]),
        lc.field("stay", "想坐多久（分钟）", "number", min=30, step=15,
                 default=info["defaults"]["stay"]),
        lc.field("daily_budget", "预算（元）", "number", min=0, step=10,
                 default=cfg.daily_budget),
    ]
    if not info["available"]:
        return info
    info["spots"] = [{
        "poi_id": c["poi"].poi_id, "name": c["poi"].name,
        "category": c["poi"].category, "quiet": c["quiet"],
        "bar_seat": c["bar_seat"], "stay_max": c["stay_max"],
        "note": c["note"],
    } for c in _candidates(city)]
    return info


def solo_plan(body: dict[str, Any]) -> dict[str, Any]:
    from service.dto import to_api_dict, to_map_points

    body = dict(body or {})
    city = str(body.get("city") or DEFAULT_CITY).strip() or DEFAULT_CITY
    if not lc.has_packet(MODE, city):
        raise ValueError(lc.no_data_message(MODE, city))

    cfg = lc.cfg_of(MODE)
    notes: list[str] = []
    min_quiet = lc.as_int(body.get("quiet"), lc.as_int(cfg.mode.get("min_quiet"), 3))
    min_quiet = max(1, min(5, min_quiet))
    stay_pref = lc.as_int(body.get("stay"), lc.as_int(cfg.mode.get("default_stay_min"), 90))
    max_stops = lc.as_int(cfg.mode.get("max_stops"), 3)
    quiet_w = float(cfg.mode.get("quiet_weight") or 0.0)

    cands = [c for c in _candidates(city)
             if c["solo_ok"] and c["quiet"] >= min_quiet]
    if not cands:
        raise ValueError("没有安静度 ≥ %d 的独处点位；把安静程度调低一级再试。" % min_quiet)

    slots = _slot_specs()
    if not slots:
        raise ValueError("独处场景缺少 [mode.slots] 配置。")

    used: set[str] = set()
    picked: list[dict] = []
    prev = None
    budget = float(body.get("daily_budget") or cfg.daily_budget or 0)
    spend_cap = budget * 0.9 if budget > 0 else 0.0
    spent = 0.0
    blocked_by_budget = 0
    for slot in slots:
        if len(picked) >= max(0, max_stops):
            notes.append("已排满 %d 站：一个人逛到这里刚好，再多就累了。" % max_stops)
            break
        cats = [str(x) for x in (slot.get("categories") or [])]
        pool = [c for c in cands
                if c["poi"].poi_id not in used
                and (not cats or any(cat in (c["poi"].category or "") for cat in cats))]
        if not pool:
            notes.append("%s：没有符合安静度的点（已跳过）" % slot.get("name"))
            continue
        pool, broke = lc.within_budget(pool, lambda c: float(c["poi"].cost or 0),
                                       spend_cap, spent)
        if broke:
            blocked_by_budget += 1
            notes.append("%s：预算只够前面几站（剩余约 %.0f 元），这一站已跳过。"
                         % (slot.get("name"), max(0.0, spend_cap - spent)))
            continue

        def score(c: dict) -> float:
            s = float(c["poi"].score or 0.5)
            s += (c["quiet"] / 5.0) * quiet_w
            if c["bar_seat"]:
                s += 0.08              # 一个人有吧台位更自在
            if prev is not None:
                s -= min(0.25, haversine_km(prev.lat, prev.lon,
                                           c["poi"].lat, c["poi"].lon) / 8.0)
            return s

        best = max(pool, key=score)
        dur = min(stay_pref, lc.as_int(slot.get("duration_min"), 90))
        if best["stay_max"]:
            dur = min(dur, best["stay_max"])
        used.add(best["poi"].poi_id)
        spent += float(best["poi"].cost or 0)
        prev = best["poi"]
        picked.append({"slot": slot, "c": best, "duration": dur})

    if not picked:
        if blocked_by_budget:
            raise ValueError("预算 %.0f 元不够排任何一站；把预算调高，或少选一个时段。"
                             % budget)
        raise ValueError("排不出独处行程：候选点都不可用。")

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
    resp.meta["solo"] = {
        "city": city, "min_quiet": min_quiet, "stay_pref": stay_pref,
        "stops": [{
            "slot": x["slot"].get("name"), "time": x.get("time"),
            "name": x["c"]["poi"].name, "poi_id": x["c"]["poi"].poi_id,
            "quiet": x["c"]["quiet"], "bar_seat": x["c"]["bar_seat"],
            "duration": x["duration"], "note": x["c"]["note"],
        } for x in picked],
        "notes": list(notes),
    }
    lc.attach_cards(resp, solo_cards(resp.meta["solo"]))
    d = to_api_dict(resp)
    return {"plan": d, "map": to_map_points(resp), "cards": lc.cards_of(d)}


def solo_cards(meta: dict) -> list[dict]:
    stops = meta.get("stops") or []
    if not stops:
        return []
    lines = ["%s %s · %s（安静 %d/5，可坐约 %d 分钟）"
             % (s.get("time"), s.get("slot"), s.get("name"),
                s.get("quiet") or 0, s.get("duration") or 0)
             for s in stops]
    sections = []
    for s in stops:
        rows = [lc.row("安静度", "%d / 5" % (s.get("quiet") or 0)),
                lc.row("吧台位", "有" if s.get("bar_seat") else "未标注"),
                lc.row("建议停留", "约 %d 分钟" % (s.get("duration") or 0))]
        if s.get("note"):
            rows.append(lc.row("提示", s["note"]))
        sections.append({"title": "%s（%s）" % (s.get("name"), s.get("slot")),
                         "rows": rows})
    notes = list(meta.get("notes") or [])
    notes.append("安静的店通常座位少：一个人去反而好找位，但也别把包放旁边占座。")
    return [lc.card("☕", "一个人的半天",
                    "安静度 ≥ %d · %d 站 · 每站可坐约 %d 分钟"
                    % (meta.get("min_quiet") or 0, len(stops),
                       meta.get("stay_pref") or 0),
                    lines=lines, sections=sections, notes=notes)]
