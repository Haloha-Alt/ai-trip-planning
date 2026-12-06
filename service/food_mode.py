# @author: 助手
# @since: 2026-11-22
"""美食模式（v3.7）：一天三到五顿，每顿"吃什么、去哪家、排多久队"。

产出不是"逛了几个点"，而是**一张吃饭时间表**：
    08:30 早餐 · 老张焖子铺（焖子 / 豆腐脑，人均 ¥12，排队 5 分钟）
    12:00 午餐 · 星海渔港（清蒸海鱼 / 海胆蒸蛋，人均 ¥95，排队 20 分钟）
    ...

三条铁规矩
----------
1. **每顿是一个锚点**：到点就得已经进店（复用 date 的锚点切段）。
   排队时间**计入停留**，所以"排队 20 分钟"会真的把这一顿排长 20 分钟，
   而不是像以前那样只写在 tips 里、时间表照样乐观。
2. **忌口是硬约束，口味是软偏好**：说了"不吃海鲜"就不会出现海鲜店；
   说了"想吃辣"只是加分，找不到也不会编。
3. **缺数据就如实说**：这个模式按城市建包，没建的城市直接告诉用户去哪补，
   不借用别的城市的菜单（与 date 的 `city_date` 同口径）。
"""

from __future__ import annotations

from typing import Any

from engine.geo import haversine_km
from service import life_common as lc

DEFAULT_CITY = "dalian"
MODE = "food"


# ---------------------------------------------------------------- 事实装配


def _slot_specs() -> list[dict]:
    """场景配置里的餐段（早/午/下午茶/晚/夜宵）。"""
    cfg = lc.cfg_of(MODE)
    return [s for s in (cfg.mode.get("slots") or []) if isinstance(s, dict)]


def _candidates(city: str) -> list[dict]:
    """点位表 + 事实表拼成候选：只有两边都在才算一条可用事实。"""
    guide = lc.guide_of(MODE, city)
    out: list[dict] = []
    for p in lc.pois_of(MODE, city):
        g = guide.get(p.poi_id)
        if not g:
            continue          # 没有菜单数据的店不冒充"推荐"，宁缺毋假
        out.append({
            "poi": p,
            "dishes": lc.split_list(g.get("dishes")),
            "price": float(g.get("price") or p.cost or 0),
            "queue": lc.as_int(g.get("queue_min")),
            "tastes": lc.split_list(g.get("taste")),
            "avoids": lc.split_list(g.get("avoid")),
            "slots": lc.split_list(g.get("slot")),
            "note": str(g.get("note") or "").strip(),
        })
    return out


def _slot_names(c: dict) -> list[str]:
    return c["slots"]


def _pick_slots(body: dict[str, Any], cfg) -> list[dict]:
    """用户勾了哪些餐段；没勾就按时间窗给一个合理默认（最多 max_slots）。"""
    specs = _slot_specs()
    if not specs:
        return []
    wanted = body.get("slots")
    if isinstance(wanted, str):
        wanted = [x.strip() for x in wanted.replace("，", ",").split(",") if x.strip()]
    if wanted:
        names = {str(x).strip() for x in wanted if str(x).strip()}
        picked = [s for s in specs if str(s.get("name")) in names]
        if picked:
            return sorted(picked, key=lambda s: lc.to_min(s.get("time")) or 0)

    # 默认：装得进时间窗的餐段，最多 max_slots 个；优先午/晚/早/夜宵/下午茶
    start = lc.to_min(body.get("start_time")) or lc.to_min(cfg.day_start) or 0
    end = lc.to_min(body.get("end_time")) or lc.to_min(cfg.day_end) or 24 * 60
    cap = lc.as_int(cfg.mode.get("max_slots"), 4)
    fits = [s for s in specs
            if (lc.to_min(s.get("time")) or 0) >= start - 30
            and (lc.to_min(s.get("time")) or 0) + lc.as_int(s.get("duration_min"), 60) <= end]
    priority = ["午餐", "晚餐", "早餐", "夜宵", "下午茶"]
    fits.sort(key=lambda s: priority.index(str(s.get("name")))
              if str(s.get("name")) in priority else 99)
    return sorted(fits[:max(1, cap)], key=lambda s: lc.to_min(s.get("time")) or 0)


def _fits_poi(c: dict, slot: dict) -> bool:
    """这家店算不算这个餐段的候选。

    先看事实表的 slot 列（最准，来自"这家店几点做什么"），
    没填再用 category 对场景配置里的 categories（兜底）。
    """
    name = str(slot.get("name") or "")
    if c["slots"]:
        return name in c["slots"]
    cats = [str(x) for x in (slot.get("categories") or [])]
    return any(cat in (c["poi"].category or "") for cat in cats)


def _open_at(c: dict, at: int, dur: int) -> bool:
    p = c["poi"]
    o, cl = lc.to_min(p.open_time), lc.to_min(p.close_time)
    if o is None or cl is None:
        return True
    return at >= o and at + dur <= cl


def _score(c: dict, taste: str, budget: float, prev, slot: dict) -> float:
    s = float(c["poi"].score or 0.5)
    if taste and taste != "不限":
        s += 0.35 if taste in c["tastes"] else -0.20
    # 排队越久越扣分：45 分钟封顶
    s -= min(0.30, c["queue"] / 150.0)
    # 太贵的店在预算里要扣分，但不硬排除（用户可能就是想吃这顿）
    if budget > 0:
        s -= min(0.25, max(0.0, c["price"] - budget * 0.45) / max(budget, 1.0))
    if prev is not None:
        s -= min(0.30, haversine_km(prev.lat, prev.lon,
                                    c["poi"].lat, c["poi"].lon) / 6.0)
    return s


# ---------------------------------------------------------------- 面板


def food_info(city: str = DEFAULT_CITY) -> dict[str, Any]:
    info = lc.base_info(MODE, city)
    cfg = lc.cfg_of(MODE)
    info["slots"] = [{"name": str(s.get("name")), "time": str(s.get("time"))}
                     for s in _slot_specs()]
    info["defaults"] = {
        "slots": [s["name"] for s in _pick_slots({}, cfg)],
        "taste": str(cfg.mode.get("default_taste") or "不限"),
        "avoid": [],
        "daily_budget": cfg.daily_budget,
    }
    info["fields"] = [
        lc.field("slots", "想吃哪几顿", "multi",
                 options=[{"value": s["name"], "label": "%s %s" % (s["time"], s["name"])}
                          for s in info["slots"]]),
        lc.field("taste", "口味", "select",
                 options=[{"value": "不限", "label": "不限"}] +
                         [{"value": t, "label": t} for t in info.get("tastes", [])]),
        lc.field("avoid", "忌口（多选）", "multi",
                 options=[{"value": a, "label": a} for a in info.get("avoids", [])]),
        lc.field("daily_budget", "预算（元 / 人）", "number",
                 min=0, step=10, default=cfg.daily_budget),
    ]
    if not info["available"]:
        return info

    cands = _candidates(city)
    info["restaurants"] = [{
        "poi_id": c["poi"].poi_id, "name": c["poi"].name,
        "category": c["poi"].category, "zone": c["poi"].zone,
        "price": c["price"], "queue_min": c["queue"],
        "dishes": c["dishes"], "taste": c["tastes"],
    } for c in cands]
    info["tastes"] = sorted({t for c in cands for t in c["tastes"]})
    info["avoids"] = sorted({a for c in cands for a in c["avoids"]})
    # 上面 fields 已经用到了 tastes/avoids，这里补全后同步一遍（顺序稳定）
    info["fields"][1]["options"] = ([{"value": "不限", "label": "不限"}]
                                    + [{"value": t, "label": t} for t in info["tastes"]])
    info["fields"][2]["options"] = [{"value": a, "label": a} for a in info["avoids"]]
    return info


# ---------------------------------------------------------------- 规划


def food_plan(body: dict[str, Any]) -> dict[str, Any]:
    from service.usecases import plan_from_request
    from service.dto import to_api_dict, to_map_points

    body = dict(body or {})
    city = str(body.get("city") or DEFAULT_CITY).strip() or DEFAULT_CITY
    if not lc.has_packet(MODE, city):
        raise ValueError(lc.no_data_message(MODE, city))

    cfg = lc.cfg_of(MODE)
    notes: list[str] = []
    taste = str(body.get("taste") or cfg.mode.get("default_taste") or "不限").strip()
    avoid = set(lc.split_list(body.get("avoid")))
    budget = float(body.get("daily_budget") or cfg.daily_budget or 0)
    floor = float(cfg.mode.get("budget_floor") or 0)
    if 0 < budget < floor:
        notes.append("预算 %.0f 元低于这个模式的下限 %.0f 元：会优先选便宜的店，"
                     "想吃得像样建议至少 %.0f 元" % (budget, floor, floor))
    # 留出交通余量：引擎的预算校验把车费也算进去，不预留就会稳定报 BUDGET_OVER
    ratio = float(cfg.mode.get("budget_reserve_ratio") or 1.0)
    spend_cap = budget * ratio if budget > 0 else 0.0

    cands = _candidates(city)
    slots = _pick_slots(body, cfg)
    if not cands or not slots:
        raise ValueError("「%s」的美食数据不完整（缺餐段或候选店），无法排程。" % city)

    used: set[str] = set()
    picked: list[dict] = []
    prev = None
    spent = 0.0
    for slot in slots:
        name = str(slot.get("name") or "")
        at = lc.to_min(slot.get("time")) or 0
        dur = lc.as_int(slot.get("duration_min"), 60)
        pool = [c for c in cands
                if c["poi"].poi_id not in used and _fits_poi(c, slot)
                and not (avoid & set(c["avoids"]))]
        if not pool:
            notes.append("%s：没有符合口味/忌口条件的店（已跳过这顿）" % name)
            continue
        # 打烊/开门过滤；全被过滤掉时放开时间限制，但如实提示
        timed = [c for c in pool if _open_at(c, at, dur + c["queue"])]
        if not timed:
            timed = pool
            notes.append("%s：候选店在 %s 都已打烊或未开门，时间已按最近可行安排提醒"
                         % (name, slot.get("time")))
        # 预算内优先；都不够就选最便宜的，并如实说
        affordable = [c for c in timed
                      if spend_cap <= 0 or spent + c["price"] <= spend_cap]
        reason = ""
        if not affordable:
            affordable = sorted(timed, key=lambda c: (c["price"], c["queue"]))
            reason = "预算偏紧，已选较便宜的一家（人均 ¥%.0f）" % affordable[0]["price"]
            notes.append("%s：%s" % (name, reason))
        best = max(affordable, key=lambda c: _score(c, taste, budget, prev, slot))
        used.add(best["poi"].poi_id)
        spent += best["price"]
        prev = best["poi"]
        picked.append({"slot": slot, "c": best, "reason": reason})

    if not picked:
        raise ValueError("「%s」没有可排的餐段：请放宽忌口或把预算调高一些。" % city)

    anchors = []
    for x in picked:
        slot, c = x["slot"], x["c"]
        anchors.append({
            "poi": c["poi"].poi_id,
            "time": str(slot.get("time")),
            # 排队计入停留：时间表不再"看起来吃得完"
            "duration_min": lc.as_int(slot.get("duration_min"), 60) + c["queue"],
            "label": "%s · %s" % (slot.get("name"), "、".join(c["dishes"][:2]) or c["poi"].name),
        })
    # 按上一顿离开 + 赶路把后一顿顺延：否则"21:00 夜宵、21:00 才从上一站走"会报迟到
    anchors = lc.schedule_anchors(MODE, anchors, cfg, city)
    for x, a in zip(picked, anchors):
        x["time"] = a["time"]          # 卡片与 meta 用**实际排定**的时刻，不是理想时刻

    resp = lc.plan_with_anchors(MODE, city, anchors, body)
    # 说明性文字（哪顿被跳过、预算不够）只进卡片与 meta，不进 warnings：
    # warnings 会按条扣 feasibility，这些不是行程缺陷。
    resp.meta["food_notes"] = list(notes)

    total = sum(x["c"]["price"] for x in picked)
    queue_total = sum(x["c"]["queue"] for x in picked)
    resp.meta["food"] = {
        "city": city, "taste": taste, "avoid": sorted(avoid),
        "budget": budget or None,
        "total": round(total, 1),
        "queue_total_min": queue_total,
        "slots": [{
            "slot": x["slot"].get("name"),
            "time": x.get("time") or x["slot"].get("time"),
            "poi_id": x["c"]["poi"].poi_id, "name": x["c"]["poi"].name,
            "dishes": x["c"]["dishes"], "price": x["c"]["price"],
            "queue_min": x["c"]["queue"], "taste": x["c"]["tastes"],
        } for x in picked],
    }
    lc.attach_cards(resp, food_cards(resp.meta["food"], picked, notes))
    return {"plan": to_api_dict(resp), "map": to_map_points(resp),
            "cards": lc.cards_of(to_api_dict(resp))}


# ---------------------------------------------------------------- 卡片


def queue_notes(city: str, plan_dict: dict) -> list[str]:
    """给**已排好的行程**补一条"这家店饭点排队多久"（约会/日常也能用）。

    只读事实表、只写提示：不改时刻、不改站点 —— 排队时间进时间轴是美食模式
    自己的口径（那是它排程的一部分）；对 date/daily 而言，擅改时刻会让
    "14:30 的电影"和"18:00 的订座"全部错位，所以这里只提醒。
    """
    guide = lc.guide_of(MODE, city)
    out: list[str] = []
    for d in (plan_dict or {}).get("days") or []:
        for it in d.get("items") or []:
            if (it.get("category") or "") not in ("餐饮", "海鲜"):
                continue
            g = guide.get(it.get("poi_id") or "")
            if not g:
                continue
            q = lc.as_int(g.get("queue_min"))
            if q <= 0:
                continue
            out.append("%s：饭点排队约 %d 分钟%s"
                       % (it.get("name"), q,
                          "（已订座可跳过排队）" if "订座" in str(g.get("note") or "") else ""))
    return out[:3]


def queue_note_card(city: str, plan_dict: dict) -> dict | None:
    notes = queue_notes(city, plan_dict)
    if not notes:
        return None
    return lc.card("⏳", "这几家可能要排队", "", lines=notes,
                   notes=["排队没有算进这份行程的时刻；想准时赴约，提前 10–20 分钟到或提前订座。"])


def food_cards(meta: dict, picked: list[dict] | None = None,
               notes: list[str] | None = None) -> list[dict]:
    """吃饭时间表：每顿一行，招牌菜/人均/排队/口味全在卡上。"""
    slots = meta.get("slots") or []
    if not slots:
        return []
    lines = []
    sections = []
    for s in slots:
        lines.append("%s %s · %s（人均 ¥%.0f）"
                     % (s.get("time"), s.get("slot"), s.get("name"), s.get("price") or 0))
        rows = [lc.row("时间", "%s · %s" % (s.get("time"), s.get("slot")))]
        if s.get("dishes"):
            rows.append(lc.row("招牌", "、".join(s["dishes"])))
        rows.append(lc.row("人均", "¥%.0f" % (s.get("price") or 0)))
        if s.get("queue_min"):
            rows.append(lc.row("排队", "约 %d 分钟（已计入停留时间）" % s["queue_min"]))
        if s.get("taste"):
            rows.append(lc.row("口味", "、".join(s["taste"])))
        sections.append({"title": "%s · %s" % (s.get("name"), s.get("slot")), "rows": rows})

    notes = list(notes or [])
    if meta.get("queue_total_min"):
        notes.append("今天排队合计约 %d 分钟，已算进行程时间（不是仅提示）。"
                     % meta["queue_total_min"])
    if meta.get("avoid"):
        notes.append("忌口：%s —— 这些成分的店已被排除。" % "、".join(meta["avoid"]))
    if meta.get("total") and meta.get("budget"):
        notes.append("人均合计约 ¥%.0f，预算 ¥%.0f（预留了交通余量）。"
                     % (meta["total"], meta["budget"]))
    notes.append("店名/菜价为参考信息，未逐家核实；地图上空心点表示坐标是手填近似值。")
    return [lc.card("🍜", "今天吃这几顿",
                    "人均约 ¥%.0f · %d 顿 · 口味 %s"
                    % (meta.get("total") or 0, len(slots), meta.get("taste") or "不限"),
                    lines=lines, sections=sections, notes=notes)]
