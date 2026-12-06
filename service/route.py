# @author: 助手
# @since: 2026-11-30
"""真实到达时间校准：拿高德的步行 / 公交 / 驾车路线，校正行程里的在途分钟。

为什么不把它直接接进引擎
------------------------
引擎必须**离线可跑、结果可复现**：同一请求跑两次要逐字节一致，评测基线也锁着。
实时路况、临时封路每天都不一样，接进引擎会让"同一份需求、两次结果不同"，
还会让没有网/没有 Key 的环境直接排不出行程。

所以做成**校准层**：
- 不改时刻表、不改评分，只给每一段一个"实测分钟"和与估算的差异；
- 用户看到差异后，自己决定要不要早点出门；
- 网络失败 / 没 Key 就如实说"校准不可用"，绝不用编的数字顶上。

缓存由 `data/amap.py` 负责（`.cache/amap/*.json`），同一段路第二次调用不花钱。
"""

from __future__ import annotations

from typing import Any

from data import amap

MODES = {"walk": "步行", "drive": "驾车", "transit": "公交"}


def available() -> bool:
    return bool(amap.available())


def calibrate(plan: dict, mode: str = "walk", city: str = "") -> dict[str, Any]:
    """逐段校准；只返回差异，不改原 plan。

    ``plan`` 是 `/api/plan` 的 DTO 字典。第一段（transport.mode=start）没有上一站
    坐标，跳过并在 `skipped` 里如实计数。
    """
    mode = mode if mode in MODES else "walk"
    if not amap.available():
        return {"available": False, "mode": mode, "legs": [], "skipped": 0,
                "totals": {}, "reason": "未配置 MAP_API_KEY，无法取真实路线"}

    legs: list[dict[str, Any]] = []
    skipped = 0
    est_total = real_total = 0.0
    no_route = 0
    for d in plan.get("days") or []:
        prev: dict | None = None
        for it in d.get("items") or []:
            t = it.get("transport") or {}
            if prev is None or t.get("mode") in (None, "start"):
                prev = it
                continue
            if not (prev.get("lat") and prev.get("lon") and it.get("lat") and it.get("lon")):
                skipped += 1
                prev = it
                continue
            r = amap.route((prev["lat"], prev["lon"]), (it["lat"], it["lon"]),
                           mode, city, timeout=6.0)
            if not r:
                no_route += 1
                prev = it
                continue
            est = float(t.get("minutes") or 0)
            real = float(r.get("minutes") or 0)
            est_total += est
            real_total += real
            legs.append({
                "day": d.get("day_index"),
                "seq": it.get("seq"),
                "name": it.get("name") or "",
                "from": prev.get("name") or "",
                "from_id": prev.get("poi_id") or "",
                "to_id": it.get("poi_id") or "",
                "estimated": round(est, 1),
                "real": round(real, 1),
                "distance_km": r.get("distance_km"),
                "source": r.get("source") or "amap",
                "cached": bool(r.get("cached")),
            })
            prev = it

    return {
        "available": True,
        "mode": mode,
        "mode_label": MODES[mode],
        "legs": legs,  # 每段带 from_id/to_id，供"按实测重排"注入引擎
        "skipped": skipped,
        "no_route": no_route,
        "totals": {
            "estimated": round(est_total, 1),
            "real": round(real_total, 1),
            "legs": len(legs),
            "diff": round(real_total - est_total, 1),
        },
    }


def edges_from(calibration: dict, mode: str = "walk"):
    """把校准结果变成 `TravelEdge`，交给 `data.loader.runtime_edges` 注入引擎。

    只转有 poi_id 的段；缺 id 的段（理论不该出现）直接跳过，绝不用名字去猜点位。
    """
    from engine.models import TravelEdge

    out = []
    for leg in calibration.get("legs") or []:
        fid, tid = leg.get("from_id"), leg.get("to_id")
        if not fid or not tid:
            continue
        out.append(TravelEdge(from_id=fid, to_id=tid, mode=mode,
                              minutes=float(leg.get("real") or 0),
                              distance_km=float(leg.get("distance_km") or 0)))
    return out
