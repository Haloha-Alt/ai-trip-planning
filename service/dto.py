# @author: 甲
# @reviewer: 乙
# @since: 2026-10-28
"""对外数据形状（Data Transfer Object）：API / 前端与引擎之间的翻译层。

为什么不直接把 PlanResponse 丢给前端
----------------------------------
PlanResponse 是**契约**，改一个字段要三方签字；而前端要的是"好用的形状"
（比如地图只要 `[{lat, lon, name}]`，不要一整个 dataclass）。
让前端直接依赖契约，会导致"前端想加一个字段"变成"改契约" —— 权力倒挂。

所以：
- 前端 / API 只认 `to_api_dict()` 的输出；
- 契约想改就改，只要同步改这里的一个函数，前端不动。
"""

from __future__ import annotations

from typing import Any

from engine.models import CONTRACT_VERSION, DayPlan, PlanResponse
from service import links as links_mod


def _verified(source: str, source_date: str) -> bool:
    """坐标是否经过查证。

    判据刻意保守：`seed`（建库手填）与空来源一律算"未核实"，即使带了日期；
    只有来自外部数据源（amap / osm）且写明核对日期的才算。
    """
    return (source or "").strip() not in ("", "seed") and bool((source_date or "").strip())


def item_to_api(it, place: str = "") -> dict[str, Any]:
    """单站点的前端形状。

    ``place`` 是搜索关键词里的地点（城市名 / 校名），由 ``to_api_dict`` 统一传入：
    「这一个点」的链接不该让前端自己拼 —— 导出层也要用同一份口径。
    """
    return {
        "seq": it.seq,
        "poi_id": it.poi_id,
        "name": it.name,
        "category": it.category,
        "address": it.address,
        "lat": it.lat,
        "lon": it.lon,
        "arrive": it.arrive,
        "leave": it.leave,
        "stay_min": it.stay_min,
        "cost": it.cost,
        "transport": {
            "mode": it.transport.mode,
            "minutes": it.transport.minutes,
            "distance_km": it.transport.distance_km,
            "cost": it.transport.cost,
        },
        "reason": it.reason,
        "tips": it.tips,
        "flags": list(it.flags),
        "url": it.url,
        "wait_min": it.wait_min,          # v1.1(B2)
        "tasks": list(it.tasks),          # v1.1(E3)
        # v1.6.7：坐标可信度。前端据此在图上区分"查证过的点"与"手填近似值"，
        # 免得把数据侧的偏差误当成引擎画错。
        "source": it.source,
        "source_date": it.source_date,
        "verified": _verified(it.source, it.source_date),
        # v1.6.8：晚到锚点多少分钟（0 = 没迟到；>0 时前端要标出来）
        "late_min": it.late_min,
        # v4.5：可点链接（详情 / B站 / 抖音 / 小红书 搜索直达）。
        # 服务端算好再下发：网页、对话页、导出三处必须同一份口径，前端不自己拼。
        "links": links_mod.item_links(it, place),
    }


def day_to_api(day: DayPlan, place: str = "") -> dict[str, Any]:
    """一天的行程。"""
    return {
        "day_index": day.day_index,
        "date": day.date,
        "weather": day.weather,
        "theme": day.theme,
        "total_cost": day.total_cost,
        "total_stay_min": day.total_stay_min,
        "total_travel_min": day.total_travel_min,
        "total_distance_km": day.total_distance_km,
        "task_min": day.task_min,         # v1.1(E3)
        "items": [item_to_api(it, place) for it in day.items],
    }


def to_api_dict(resp: PlanResponse) -> dict[str, Any]:
    """PlanResponse → 前端/API 的字典。

    顶层永远带 `contract`（契约版本）与 `meta`，方便前端判断要不要兼容。
    """
    m = resp.metrics
    city_key = (resp.request.city or "").strip()
    place = links_mod.city_place(city_key)
    return {
        "contract": CONTRACT_VERSION,
        "strategy": resp.strategy,
        "scenario": resp.scenario,
        "generated_at": resp.generated_at,
        "city": resp.request.city,
        "request": resp.request.to_dict(),
        "days": [day_to_api(d, place) for d in resp.days],
        "warnings": list(resp.warnings),
        "metrics": {
            "satisfaction": m.satisfaction,
            "cost": m.cost,
            "time": m.time,
            "distance": m.distance,
            "feasibility": m.feasibility,
            # 总分必须用**本次生效的场景权重**（引擎写在 meta["weights"] 里），
            # 否则换个场景后，页面上的总分和评测表里的总分就对不上了。
            "overall": m.overall(resp.meta.get("weights") or None),
        },
        "meta": dict(resp.meta),
        "realtime": dict(resp.realtime),
        # v4.5：官方入口（访客入校 / 校外预约）+ 完整导览须知页。
        # 入口来自 visitor_guide.json 的已核实 url；没有就返回空列表，前端不显示按钮。
        "links": links_mod.plan_links(city_key),
    }


def to_map_points(resp: PlanResponse) -> list[dict[str, Any]]:
    """地图只要这些字段 —— 前端拿它直接打点，不用理解整个行程结构。

    `verified` 一定要带：卫星图上"这一点落在隔壁楼"，多半不是地图算错，
    而是这行坐标本来就是手填近似值。让前端能把两类点画得不一样，
    比事后解释一百句都管用。
    """
    pts: list[dict[str, Any]] = []
    for d in resp.days:
        for it in d.items:
            if it.lat or it.lon:
                pts.append({
                    "day": d.day_index,
                    "seq": it.seq,
                    "name": it.name,
                    "lat": it.lat,
                    "lon": it.lon,
                    "arrive": it.arrive,
                    "category": it.category,
                    "source": it.source,
                    "verified": _verified(it.source, it.source_date),
                })
    return pts
