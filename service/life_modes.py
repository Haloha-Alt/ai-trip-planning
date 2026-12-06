# @author: 助手
# @since: 2026-11-22
"""生活模式注册表（v3.7）：把五个模式收成一处，接口层只认这一个入口。

为什么要有这一层
----------------
`api/routes.py` 不想写五个 if，`service/agent.py` 也不想各 import 一遍；
模式增删只改这张表。每个模式对外只有两个动作：

    info(city)      -> 面板初始数据（可选字段 / 是否可用 / 数据位置）
    plan(body)      -> 规划结果（plan + map + cards）

两者都**只返回纯 dict**，与引擎契约解耦 —— 前端不需要知道 POI dataclass。
"""

from __future__ import annotations

from typing import Any, Callable

from service import family_mode, food_mode, gift_mode, journey_mode, night_mode, solo_mode
from service import life_common as lc

INFO: dict[str, Callable[[str], dict[str, Any]]] = {
    "food": food_mode.food_info,
    "gift": gift_mode.gift_info,
    "night": night_mode.night_info,
    "family": family_mode.family_info,
    "solo": solo_mode.solo_info,
    "journey": journey_mode.journey_info,
}

PLAN: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "food": food_mode.food_plan,
    "gift": gift_mode.gift_plan,
    "night": night_mode.night_plan,
    "family": family_mode.family_plan,
    "solo": solo_mode.solo_plan,
    "journey": journey_mode.journey_plan,
}


def all_modes() -> list[str]:
    return list(INFO)


def is_mode(name: str) -> bool:
    return str(name or "").strip() in INFO


def mode_info(mode: str, city: str = "dalian") -> dict[str, Any]:
    """面板数据；未知模式抛 KeyError（由接口层转成 400）。"""
    name = str(mode or "").strip()
    if name not in INFO:
        raise KeyError("未知生活模式 '%s'，可选：%s" % (name, all_modes()))
    return INFO[name](city)


def mode_plan(mode: str, body: dict[str, Any]) -> dict[str, Any]:
    """规划；未知模式抛 KeyError，缺数据/参数非法由各模式抛 ValueError。"""
    name = str(mode or "").strip()
    if name not in PLAN:
        raise KeyError("未知生活模式 '%s'，可选：%s" % (name, all_modes()))
    return PLAN[name](body)


def mode_summary(city: str = "") -> list[dict[str, Any]]:
    """一站式列出五个模式的可用性（给 options / 首页用）。"""
    out = []
    for name in all_modes():
        meta = lc.mode_meta(name)
        out.append({
            "mode": name,
            "name": meta.get("name", name),
            "icon": meta.get("icon", "🧩"),
            "intro": meta.get("intro", ""),
            "available": lc.has_packet(name, city) if city else bool(lc.available_cities(name)),
            "cities": lc.available_cities(name),
        })
    return out
