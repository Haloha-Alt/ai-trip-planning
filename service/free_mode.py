# @author: 甲
# @reviewer: 乙
# @since: 2026-11-16
"""自由探索模式（v3.6）：引擎不支持的目的地，交给大模型出「灵感建议」。

铁律（与本项目一贯哲学一致）
------------------------------
1. **数字归引擎**：自由模式绝不输出引擎格式的逐时刻行程 —— 蒙德这种地方
   没有点位表、没有路网、没有时刻数据，模型硬排"09:00 到 A、10:30 到 B"
   就是纯幻觉，会回到 v3.5 之前"驴唇不对马嘴"的老路。它只出灵感建议。
2. **模型产出必须如实标注**：回复固定带「大模型生成，未经核实」前缀，
   并往 warnings 里写一条，前端可以据此换样式。
3. **网络佐证能查到多少说多少**：先用高德 geocode 验一下地名 ——
   虚构地名（蒙德）检索不到就如实告诉用户"地图里没有这个地方"；
   真实小众地名（秦皇岛）能拿到坐标就顺手给一条天气（Open-Meteo，免 Key）。
4. **永不抛异常**：模型不可用（没配 Key / no_llm / 调用失败）返回 None，
   由调用方退回 v3.5 的如实拒绝 —— 自由模式是锦上添花，不是必经之路。

为什么高德检索不出来还要检索一次：这不是多余步骤。它给了模型一个
"事实锚点" —— 检索不到时提示词里就写明"地图里没有这个地名"，
模型会顺着"可能是虚构作品地点"的方向聊，而不是装作去过。
"""

from __future__ import annotations

from llm.client import LLMError

# 条件 code → 中文（只覆盖 realtime._CODE_MAP 出的那几档）
_CN = {"clear": "晴", "cloudy": "多云", "rain": "雨", "snow": "雪",
       "storm": "大风/雷雨", "unknown": ""}

FREE_SYSTEM = (
    "你是一位「旅行灵感顾问」。用户的行程引擎不支持他提到的目的地，"
    "由你来给他出主意。但你**不是行程引擎**，禁止输出逐时刻的行程表"
    "（不要出现「09:00 到某处、12:00 吃饭」这种格式）。\n"
    "要求：\n"
    "1. 给 3-5 条灵感建议：值得看的方向、大致怎么玩、要注意什么。\n"
    "2. 不编造精确数字：不编电话号码、精确票价、营业时刻表、班次表；"
    "拿不准就说「大致」「通常」。\n"
    "3. 如果给的地名在现实中查不到（可能是游戏/小说里的虚构地点），"
    "要如实指出，并顺着「如果是指某作品里的地点」的角度聊它的设定与取景地。\n"
    "4. 只输出中文纯文本，不输出 JSON，不用 markdown 表格。\n"
    "5. 语气自然像朋友聊天，100-200 字。"
)


def amap_geocode(address: str) -> dict | None:
    """高德地理编码：查真实地名。查不到返回 None，**永不抛异常**。

    返回 {"name", "province", "city", "lat", "lon"} 或 None。
    注意：address 传原文 —— `_amap_get` 内部会统一 urlencode，
    这里再 quote 一次就成了双重编码（实测秦皇岛都会查挂）。
    """
    from tools.new_city import _amap_get

    addr = (address or "").strip()
    if not addr:
        return None
    payload = _amap_get("geocode/geo", {"address": addr})
    if not payload or str(payload.get("status")) != "1":
        return None
    geos = payload.get("geocodes") or []
    if not geos or not isinstance(geos[0], dict):
        return None
    g = geos[0]
    loc = (g.get("location") or "").split(",")
    if len(loc) != 2:
        return None
    try:
        lon, lat = float(loc[0]), float(loc[1])
    except ValueError:
        return None
    return {"name": g.get("formatted_address") or addr,
            "province": (g.get("province") or "").strip("[]"),
            "city": (g.get("city") or "").strip("[]"),
            "lat": lat, "lon": lon}


def weather_line(lat: float, lon: float) -> str:
    """一条人话天气（复用 engine.realtime，失败返回空串，不抛异常）。"""
    from engine.realtime import fetch_weather

    facts = fetch_weather(lat, lon, days=1)
    if not facts:
        return ""
    w = facts[0]
    cn = _CN.get(w.condition, "")
    if not cn:
        return ""
    parts = ["明天天气%s" % cn]
    if w.temp_c is not None:
        parts.append("最高 %.0f°C" % w.temp_c)
    if (w.precip_mm or 0) > 1.0:
        parts.append("有降水，记得带伞")
    return "，".join(parts)


def build_free_reply(dest: str, message: str, client,
                     current_city: str = "") -> dict | None:
    """自由探索一轮。成功返回 {"reply", "warnings"}；模型不可用返回 None。

    `dest` 是引擎认不出的目的地（如「蒙德」「秦皇岛」），`message` 是用户原话。
    """
    if client is None or not getattr(client, "enabled", False):
        return None

    # ---- 事实锚点：高德能查到多少说多少 ----
    geo = amap_geocode(dest)
    if geo:
        fact = ("地图检索：「%s」在现实里存在 —— %s%s，坐标约 %.3f, %.3f"
                % (dest, geo["province"], geo["city"], geo["lon"], geo["lat"]))
        wl = weather_line(geo["lat"], geo["lon"])
        if wl:
            fact += "\n" + wl
    else:
        fact = ("地图检索：高德里查不到「%s」这个地名 —— 它可能不在现实世界里"
                "（游戏/小说地名），或者太小众、太新。" % dest)

    user = ("用户的话：%s\n\n引擎不支持的目的地：%s\n\n%s\n\n"
            "请以灵感顾问身份回复。" % (message, dest, fact))
    try:
        text = client.chat(FREE_SYSTEM, user, task="free",
                           timeout=12.0, max_tokens=500)
    except LLMError:
        return None
    text = (text or "").strip()
    if not text:
        return None

    reply = "🧭 自由探索（大模型生成，未经核实，仅供灵感参考，不是引擎行程）\n\n%s" % text
    warns = ["以上为模型生成的灵感建议，未经核实，不构成引擎行程"]
    if not geo:
        warns.append("「%s」在高德地图检索不到，请自行核实真实性" % dest)
    return {"reply": reply, "warnings": warns}
