# @author: 助手
# @since: 2026-11-22
"""伴手礼模式（v3.7）：回去带什么、去哪买、带得走吗。

和"找个特产店"的区别在于**它会替用户排除带不走的东西**：
    选了「飞机」→ 冷冻水饺、老汽水、海凉粉直接不进清单，并说明原因；
    5 月之外选樱桃 → 说明樱桃是 5-7 月季节货；
    给长辈 vs 给同事 → 同一预算下推荐的品类完全不同。

产出：一张**购买清单**（品名/店/参考价/保质期/携带/送谁）+ 一条**买货路线**
（按店铺分组，用 date 的锚点切段排出"几点到哪家店"）。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from engine.geo import estimate_minutes, haversine_km
from service import life_common as lc

DEFAULT_CITY = "dalian"
MODE = "gift"

# 携带方式：面板值 -> 数据表里的中文口径
CARRY = {"plane": "飞机", "train": "高铁", "car": "自驾", "any": ""}

# 清单的品类优先级：先干货、再工艺、再零食/饮品/即食，生鲜最后（易损）
KIND_ORDER = ["海鲜干货", "工艺", "零食", "饮品", "即食", "生鲜"]


# ---------------------------------------------------------------- 事实装配


def _items(city: str) -> list[dict]:
    """商品事实：一行一件。`gifts.csv` 按商品成行，一个店有多行。"""
    from data.loader import load_gifts

    shops = {p.poi_id: p for p in lc.pois_of(MODE, city)}
    out: list[dict] = []
    for row in load_gifts(city):
        shop_id = str(row.get("shop_id") or "").strip()
        shop = shops.get(shop_id)
        if shop is None:
            continue                      # 店不在点位表 → 路线排不出来，不硬编
        out.append({
            "shop": shop,
            "item": str(row.get("item") or "").strip(),
            "kind": str(row.get("kind") or "").strip(),
            "price": float(lc.as_int(row.get("price"))),
            "unit": str(row.get("unit") or "").strip(),
            "shelf_life": str(row.get("shelf_life") or "").strip(),
            "carry": lc.split_list(row.get("carry")),
            "for_gift": lc.split_list(row.get("for_gift")),
            "season": str(row.get("season") or "").strip(),
            "note": str(row.get("note") or "").strip(),
        })
    return out


def _in_season(season: str, month: int) -> bool:
    """'5-7 月' / '秋冬' / '全年' -> 现在有没有。拿不准就算有（宁多提示不误杀）。"""
    s = (season or "").strip()
    if not s or "全年" in s:
        return True
    if "夏" in s and month in (6, 7, 8):
        return True
    if "秋" in s and month in (9, 10, 11):
        return True
    if "冬" in s and month in (12, 1, 2):
        return True
    if "春" in s and month in (3, 4, 5):
        return True
    import re

    m = re.search(r"(\d{1,2})\s*[-~到]\s*(\d{1,2})", s)
    if m:
        lo, hi = int(m.group(1)), int(m.group(2))
        return lo <= month <= hi
    return True


# ---------------------------------------------------------------- 面板


def gift_info(city: str = DEFAULT_CITY) -> dict[str, Any]:
    info = lc.base_info(MODE, city)
    cfg = lc.cfg_of(MODE)
    info["defaults"] = {
        "for": str(cfg.mode.get("default_for") or "通用"),
        "daily_budget": cfg.daily_budget,
        "carry": str(cfg.mode.get("default_carry") or "any"),
    }
    info["fields"] = [
        lc.field("for", "送给谁", "select", options=[
            {"value": "通用", "label": "通用"},
            {"value": "长辈", "label": "长辈"},
            {"value": "同事", "label": "同事"},
            {"value": "朋友", "label": "朋友"},
            {"value": "孩子", "label": "孩子"},
        ]),
        lc.field("daily_budget", "预算（元）", "number",
                 min=0, step=50, default=cfg.daily_budget),
        lc.field("carry", "怎么带回去", "select", options=[
            {"value": "any", "label": "都行（只排除明显带不走的）"},
            {"value": "plane", "label": "坐飞机"},
            {"value": "train", "label": "高铁 / 火车"},
            {"value": "car", "label": "自驾"},
        ]),
    ]
    if not info["available"]:
        return info
    items = _items(city)
    info["shops"] = [{"poi_id": p.poi_id, "name": p.name, "category": p.category,
                      "zone": p.zone, "address": p.address}
                     for p in lc.pois_of(MODE, city)]
    info["kinds"] = sorted({i["kind"] for i in items if i["kind"]},
                           key=lambda k: KIND_ORDER.index(k) if k in KIND_ORDER else 99)
    info["items"] = [{"item": i["item"], "kind": i["kind"], "price": i["price"],
                      "shop": i["shop"].name, "carry": i["carry"],
                      "for_gift": i["for_gift"], "season": i["season"]}
                     for i in items]
    return info


# ---------------------------------------------------------------- 选品


def _pick_items(items: list[dict], *, want: str, carry_key: str,
                budget: float, cap: float, max_items: int,
                notes: list[str]) -> list[dict]:
    """按"送礼对象 / 携带方式 / 预算 / 季节"挑一张清单。

    顺序刻意是**先排除、再排序、最后卡预算**：先排除的原因要写进 notes，
    用户才知道为什么樱桃没出现、为什么水饺不在飞机清单里。
    """
    want_carry = CARRY.get(carry_key, "")
    excluded: dict[str, list[str]] = {"carry": [], "season": [], "for": []}
    month = datetime.now().month

    pool: list[dict] = []
    for i in items:
        if not i["item"]:
            continue
        if want_carry and i["carry"] and want_carry not in i["carry"]:
            excluded["carry"].append("%s（%s）" % (i["item"], "、".join(i["carry"])))
            continue
        if not _in_season(i["season"], month):
            excluded["season"].append("%s（%s）" % (i["item"], i["season"]))
            continue
        if want and want != "通用" and want not in i["for_gift"]:
            excluded["for"].append(i["item"])
            continue
        pool.append(i)

    if excluded["carry"]:
        notes.append("按「%s」排除了 %d 件带不走的：%s"
                     % (want_carry, len(excluded["carry"]),
                        "、".join(excluded["carry"][:4])))
    if excluded["season"]:
        notes.append("不在季节，已排除：%s" % "、".join(excluded["season"][:4]))
    if not pool:
        raise ValueError("没有符合「送%s + %s」的商品；换个送礼对象或携带方式试试。"
                         % (want or "通用", want_carry or "都行"))

    # 品类优先级：同一品类里挑"最接近人均预算"的那件 ——
    # 一味挑最便宜会出现"送长辈却选了 22 元海带结"，一味挑最贵又会一件吃掉全部预算。
    target = max(1.0, min(cap, budget if budget > 0 else cap) / max(1, min(max_items, 4)))

    def _rank(i: dict) -> tuple:
        kind_i = KIND_ORDER.index(i["kind"]) if i["kind"] in KIND_ORDER else 99
        # 越接近 target 越靠前；同距离时便宜一点更稳
        return (kind_i, abs(i["price"] - target), i["price"])

    pool.sort(key=_rank)
    picked: list[dict] = []
    used_kinds: set[str] = set()
    spent = 0.0

    # 第一轮：每个品类最多一件，保证清单"有搭配"
    for i in pool:
        if len(picked) >= max_items or spent + i["price"] > cap:
            continue
        if i["kind"] in used_kinds:
            continue
        picked.append(i)
        used_kinds.add(i["kind"])
        spent += i["price"]

    # 第二轮：预算还有剩，就补同品类里便宜的那几件（伴手礼通常要送好几个人）
    for i in pool:
        if len(picked) >= max_items or spent + i["price"] > cap:
            continue
        if i in picked:
            continue
        picked.append(i)
        spent += i["price"]

    if not picked:
        raise ValueError("预算不够买任何一件：最便宜的是 ¥%.0f，当前预算 ¥%.0f。"
                         % (min(i["price"] for i in pool), budget))
    return picked


# ---------------------------------------------------------------- 规划


def gift_plan(body: dict[str, Any]) -> dict[str, Any]:
    from service.dto import to_api_dict, to_map_points

    body = dict(body or {})
    city = str(body.get("city") or DEFAULT_CITY).strip() or DEFAULT_CITY
    if not lc.has_packet(MODE, city):
        raise ValueError(lc.no_data_message(MODE, city))

    cfg = lc.cfg_of(MODE)
    notes: list[str] = []
    want = str(body.get("for") or cfg.mode.get("default_for") or "通用").strip()
    carry_key = str(body.get("carry") or cfg.mode.get("default_carry") or "any").strip()
    if carry_key not in CARRY:
        carry_key = "any"
    budget = float(body.get("daily_budget") or cfg.daily_budget or 0)
    slack = float(cfg.mode.get("budget_slack") or 0.9)
    cap = budget * slack if budget > 0 else 1e9
    max_items = lc.as_int(cfg.mode.get("max_items"), 6)
    max_shops = lc.as_int(cfg.mode.get("max_shops"), 3)
    per_shop = lc.as_int(cfg.mode.get("per_shop_min"), 30)

    picked = _pick_items(_items(city), want=want, carry_key=carry_key,
                         budget=budget, cap=cap, max_items=max_items, notes=notes)

    # ---- 按店分组；店太多就砍掉"清单价值最低"的那家（并在 notes 里如实说）----
    by_shop: dict[str, list[dict]] = {}
    for i in picked:
        by_shop.setdefault(i["shop"].poi_id, []).append(i)
    # 保留哪几家：按"这家店为本次清单贡献的金额"排序，而不是先到先得 ——
    # 否则会出现"留下 22 元海带结那家、砍掉 158 元礼盒那家"的荒唐结果。
    shop_order = sorted(by_shop, key=lambda k: -sum(x["price"] for x in by_shop[k]))
    if len(shop_order) > max_shops:
        dropped = shop_order[max_shops:]
        dropped_names = [by_shop[k][0]["shop"].name for k in dropped]
        for k in dropped:
            by_shop.pop(k, None)
        shop_order = shop_order[:max_shops]
        picked = [i for i in picked if i["shop"].poi_id in by_shop]
        notes.append("为了少跑两家店，已放弃：%s（清单里对应商品已移除）"
                     % "、".join(dropped_names))

    # ---- 店铺顺序：从最近的开始，依次挑下一家最近的（不追求全局最优）----
    start = str(body.get("origin") or "").strip()
    start_poi = None
    if start:
        for p in lc.pois_of(MODE, city):
            if p.name == start or p.poi_id == start:
                start_poi = p
                break
    ordered: list[str] = []
    cur = start_poi
    remaining = list(shop_order)
    while remaining:
        nxt = min(remaining, key=lambda k: haversine_km(
            (cur.lat if cur else by_shop[k][0]["shop"].lat),
            (cur.lon if cur else by_shop[k][0]["shop"].lon),
            by_shop[k][0]["shop"].lat, by_shop[k][0]["shop"].lon))
        ordered.append(nxt)
        remaining.remove(nxt)
        cur = by_shop[nxt][0]["shop"]

    # ---- 时间轴：每家店按"到店时刻 + 挑货时间"排，中间按估算在途留够 ----
    start_at = lc.to_min(body.get("start_time")) or lc.to_min(cfg.mode.get("start_time")) or 10 * 60
    anchors: list[dict] = []
    clock = start_at
    prev = start_poi
    for shop_id in ordered:
        shop = by_shop[shop_id][0]["shop"]
        if prev is not None and prev.poi_id != shop.poi_id:
            km = haversine_km(prev.lat, prev.lon, shop.lat, shop.lon)
            clock += int(round(estimate_minutes(km, cfg.default_mode, cfg)))
        anchors.append({
            "poi": shop.poi_id,
            "time": lc.to_hhmm(clock),
            "duration_min": per_shop,
            "label": "买%s" % "、".join(i["item"] for i in by_shop[shop_id][:2]),
        })
        clock += per_shop
        prev = shop
    anchors = lc.schedule_anchors(MODE, anchors, cfg, city, margin=5)

    resp = lc.plan_with_anchors(MODE, city, anchors, body)
    # 说明性文字（排除了什么、为什么少跑一家店）只进卡片与 meta，不进 warnings：
    # warnings 会按条扣 feasibility，"按飞机排除了 6 件"不是行程缺陷，不该扣分。
    resp.meta["gift_notes"] = list(notes)

    total = sum(i["price"] for i in picked)
    # 引擎只看到"店"（门票 0 元），花费在清单里 —— 把预算友好度按真实花费改写，
    # 否则评分会显示"一分没花"，与卡上的合计打架。
    if budget > 0:
        resp.metrics.cost = round(max(0.0, min(1.0, 1.0 - total / budget)), 4)

    resp.meta["gift"] = {
        "city": city, "for": want,
        "carry": CARRY.get(carry_key, "") or "不限",
        "budget": budget or None,
        "total": round(total, 1),
        "items": [{
            "item": i["item"], "kind": i["kind"], "price": i["price"],
            "shop_id": i["shop"].poi_id, "shop": i["shop"].name,
            "shelf_life": i["shelf_life"], "carry": i["carry"],
            "for_gift": i["for_gift"], "note": i["note"],
        } for i in picked],
        "shops": [by_shop[k][0]["shop"].name for k in ordered],
    }
    lc.attach_cards(resp, gift_cards(resp.meta["gift"], by_shop, ordered, notes))
    d = to_api_dict(resp)
    return {"plan": d, "map": to_map_points(resp), "cards": lc.cards_of(d)}


# ---------------------------------------------------------------- 卡片


def pick_gift_items(city: str, for_who: str = "通用", carry_key: str = "any",
                    budget: float | None = None, max_items: int = 6,
                    notes: list[str] | None = None) -> list[dict]:
    """给别的模式用的公开入口：按对象/携带方式/预算挑一张伴手礼清单。

    全程模式（journey）用它把"返程前买什么"接进行程；`money` 与数量口径
    与伴手礼模式完全一致，不另写一套选品逻辑。失败（没数据/预算不够）抛 ValueError。
    """
    cfg = lc.cfg_of(MODE)
    budget = float(budget if budget is not None else (cfg.daily_budget or 0))
    cap = budget * float(cfg.mode.get("budget_slack") or 0.9) if budget > 0 else 1e9
    return _pick_items(_items(city), want=for_who, carry_key=carry_key,
                       budget=budget, cap=cap, max_items=max_items,
                       notes=notes if notes is not None else [])


def gift_suggestion_card(city: str, for_who: str = "通用",
                         budget: float | None = None,
                         limit: int = 3) -> dict | None:
    """「临走带点特产」卡片：给 visit / date 这类行程末尾补一份伴手礼建议。

    刻意只做**建议**：不改行程、不加站点。用户如果真要去买，
    切到伴手礼模式就能拿到完整的清单和买货路线。
    """
    if not lc.has_packet(MODE, city):
        return None
    cfg = lc.cfg_of(MODE)
    budget = float(budget or cfg.daily_budget or 0)
    notes: list[str] = []
    try:
        picked = _pick_items(_items(city), want=for_who, carry_key="any",
                             budget=budget, cap=budget or 1e9,
                             max_items=max(1, int(limit)), notes=notes)
    except ValueError:
        return None
    total = sum(i["price"] for i in picked)
    lines = ["%s · %s ¥%.0f" % (i["shop"].name, i["item"], i["price"])
             for i in picked]
    return lc.card("🎁", "临走带点特产",
                   "%d 件 · 约 ¥%.0f" % (len(picked), total),
                   lines=lines,
                   notes=["价格与库存未核实，出发前建议电话确认。",
                          "要完整清单（保质期/能不能带上飞机），切到「伴手礼模式」。"])


def gift_cards(meta: dict, by_shop: dict, ordered: list[str],
               notes: list[str] | None = None) -> list[dict]:
    items = meta.get("items") or []
    if not items:
        return []
    sections = []
    for shop_id in ordered or []:
        group = by_shop.get(shop_id) or []
        if not group:
            continue
        shop = group[0]["shop"]
        rows = []
        for i in group:
            extra = []
            if i["shelf_life"] and i["shelf_life"] != "无":
                extra.append("保质 " + i["shelf_life"])
            if i["carry"]:
                extra.append("可" + "、".join(i["carry"]))
            v = "¥%.0f / %s%s" % (i["price"], i["unit"] or "件",
                                  ("（%s）" % "；".join(extra)) if extra else "")
            if i["note"]:
                v += "  —— " + i["note"]
            rows.append(lc.row(i["item"], v))
        addr = shop.address or ""
        sections.append({
            "title": "%s%s" % (shop.name, ("  ·  " + addr) if addr else ""),
            "rows": rows,
        })

    lines = ["%s ¥%.0f" % (i["item"], i["price"]) for i in items]
    card_notes = list(notes or [])
    card_notes.append("合计 ¥%.0f%s。" % (
        meta.get("total") or 0,
        ("，预算 ¥%.0f" % meta["budget"]) if meta.get("budget") else ""))
    if meta.get("carry"):
        card_notes.append("携带方式：%s —— 清单已按这个口径排除带不走的商品。"
                          % meta["carry"])
    card_notes.append("价格为参考价，未逐店核实；出发前建议打电话确认有货。")
    return [lc.card("🎁", "带这些回去",
                    "送%s · %d 件 · %d 家店 · 合计约 ¥%.0f"
                    % (meta.get("for") or "通用", len(items),
                       len(ordered or []), meta.get("total") or 0),
                    lines=lines, sections=sections, notes=card_notes)]
