# @author: 助手
"""约会模式的服务层：给网页/接口提供「选商圈、选场次、定位、组锚点」的数据。

职责边界
--------
这里只回答三类"用户能说出来的问题"，不做任何排程：

    date_info()          -> 有哪些商圈 / 哪几家影院 / 各有什么场次
    locate(lat, lon)     -> 我在这，离哪个商圈最近（网页"定位"按钮用）
    anchors_from_body()  -> 把界面勾选的电影场次/晚餐订座拼成引擎锚点
    query_overrides()    -> 从一句话行程里抽出用户写明的时刻/地点（v1.6.3：
                            与面板筛选冲突时，一句话优先）

排程本身仍走 `usecases.plan_from_request`（scenario="date" + strategy="date"），
简报走 `llm.date_brief`。本模块返回的都是纯 dict —— 与引擎契约解耦，
前端不需要知道 POI dataclass 长什么样。

事实来源：`data/cities/<city>/pois_date.csv`（商圈/影院）与
`data/cities/<city>/showtimes.json`（场次）。场次是**演示数据**，这里把
`source` 字段透传出去，前端与答辩口径统一为"演示数据"。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from engine.config import load_scenario
from engine.geo import haversine_km
from engine.models import POI

DEFAULT_CITY = "dalian"
DEFAULT_SCENARIO = "date"
FAR_KM = 40.0        # 超过这个直线距离就认为"定位不可信"，只提示不强推


def _pois(city: str = DEFAULT_CITY, scenario: str = DEFAULT_SCENARIO) -> list[POI]:
    from data.loader import load_pois

    return load_pois(load_scenario(scenario), city)


def _showtimes(city: str = DEFAULT_CITY) -> dict[str, Any]:
    root = Path(__file__).resolve().parents[1] / "data" / "cities" / city
    p = root / "showtimes.json"
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _poi_out(p: POI) -> dict[str, Any]:
    """POI -> 前端要的最小字段集（与 service.dto.to_map_points 口径对齐）。"""
    return {
        "poi_id": p.poi_id,
        "name": p.name,
        "category": p.category,
        "lat": p.lat,
        "lon": p.lon,
        "zone": p.zone,
        "stay_min": p.stay_min,
        "cost": p.cost,
        "tags": p.tags,
    }


def date_info(city: str = DEFAULT_CITY, scenario: str = DEFAULT_SCENARIO) -> dict[str, Any]:
    """约会模式面板的初始数据：商圈、影院与场次。

    返回结构::

        {"city", "scenario", "source", "updated",
         "zones":  ["西安路", "星海"],                  # 去重保序
         "centers":     [商圈类 POI（约会中心，面板"从哪开始"默认值）],
         "restaurants": [餐饮类 POI（晚餐订座候选）],
         "cinemas": [{"poi_id", "name", "zone", "shows": [{time,title,hall,price}]}]}
    """
    pois = _pois(city, scenario)
    st = _showtimes(city)
    shows = st.get("cinemas") or {}

    zones: list[str] = []
    centers: list[dict] = []
    restaurants: list[dict] = []
    cinemas: list[dict] = []
    for p in pois:
        if p.zone and p.zone not in zones:
            zones.append(p.zone)
        if p.category == "商圈":
            centers.append(_poi_out(p))
        if p.category == "餐饮":
            restaurants.append(_poi_out(p))
        if p.category == "电影":
            cinemas.append({**_poi_out(p),
                            "shows": shows.get(p.poi_id, [])})

    return {
        "city": city,
        "scenario": scenario,
        "source": st.get("source", ""),
        "updated": st.get("updated", ""),
        "zones": zones,
        "centers": centers,
        "restaurants": restaurants,
        "cinemas": cinemas,
    }


def default_cinema(city: str = DEFAULT_CITY, zone: str = "") -> str:
    """本商圈（没选就全城）的默认影院名 —— 用户只说"看电影"没说哪家时用它。

    为什么不是"随便挑一家"：影院决定锚点坐标，选错商圈会让整条路线横穿城市。
    """
    pois = _pois(city, DEFAULT_SCENARIO)
    cinemas = [p for p in pois if p.category == "电影"]
    if zone:
        inzone = [p for p in cinemas if p.zone == zone]
        if inzone:
            return inzone[0].name
    return cinemas[0].name if cinemas else ""


def locate(lat: float, lon: float,
           city: str = DEFAULT_CITY, scenario: str = DEFAULT_SCENARIO,
           coord: str = "wgs84") -> dict[str, Any]:
    """按坐标找最近的商圈：网页「我在这里」按钮的后端。

    坐标系口径（v1.6.7 修）
    ----------------------
    `coord` 说明**传进来的坐标是哪个坐标系**：

        "wgs84"（默认）浏览器 navigator.geolocation / GPS 轨迹 / OSM
        "gcj02"        高德口径（AMap SDK、pois*.csv 里的坐标）

    POI 表里的点是高德导出的 GCJ-02，而浏览器定位只给 WGS-84；在大连两者
    相差约 **450 米**，直接混算会在商圈边界选错。所以这里先统一到 GCJ-02。

    距离用该商圈的**商圈类 POI 坐标**（锚点）算；只有该商圈没有锚点时，
    才退回"同商圈所有 POI 的质心"——质心会被周边零散门店拉偏几百米。
    """
    if coord not in ("wgs84", "gcj02"):
        raise ValueError("coord 只能是 wgs84 或 gcj02")

    from engine.coord import wgs84_to_gcj02

    lat, lon = float(lat), float(lon)
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        raise ValueError("lat/lon 超出合法范围")
    if coord == "wgs84":
        lat, lon = wgs84_to_gcj02(lat, lon)

    pois = _pois(city, scenario)
    by_zone: dict[str, list[POI]] = {}
    for p in pois:
        if p.zone:
            by_zone.setdefault(p.zone, []).append(p)
    if not by_zone:
        return {"city": city, "zone": "", "distance_km": None, "center": None,
                "coord": "gcj02", "far": False, "hint": ""}

    def _anchor(group: list[POI]) -> tuple[float, float]:
        centers = [x for x in group if x.category == "商圈"]
        if centers:
            return centers[0].lat, centers[0].lon
        return (sum(x.lat for x in group) / len(group),
                sum(x.lon for x in group) / len(group))

    best_zone, best_d, best_anchor_used = "", float("inf"), False
    for zone, group in by_zone.items():
        a_lat, a_lon = _anchor(group)
        d = haversine_km(lat, lon, a_lat, a_lon)
        if d < best_d:
            best_zone, best_d = zone, d
            best_anchor_used = any(x.category == "商圈" for x in group)

    # 距离离谱就别硬推荐：多半是浏览器给了 IP 级粗定位（或根本不在本地）
    far = best_d > FAR_KM
    hint = ""
    if far:
        hint = ("你离最近的商圈还有 %.0f km，定位多半是 IP 级粗定位；"
                "手动选商圈更靠谱" % best_d)
    elif not best_anchor_used:
        hint = "该商圈没有商圈类锚点，距离按同商圈 POI 质心估算"

    centers = [p for p in by_zone[best_zone] if p.category == "商圈"]
    return {
        "city": city,
        "zone": best_zone,
        "distance_km": round(best_d, 2),
        "center": _poi_out(centers[0]) if centers else _poi_out(by_zone[best_zone][0]),
        "coord": "gcj02",
        "far": far,
        "hint": hint,
    }


def anchors_from_body(body: dict[str, Any],
                      city: str = DEFAULT_CITY,
                      scenario: str = DEFAULT_SCENARIO) -> list[dict]:
    """把面板勾选的「电影场次 / 晚餐订座」拼成引擎锚点列表。

    body 里认三种东西（都可选，凑不出就返回空表，引擎退化为贪心）：

        {"movie":  {"poi": "DL205", "time": "14:30"}}       # 电影开场
        {"dinner": {"poi": "星海渔港", "time": "18:00"}}    # 晚餐订座
        {"anchors": [ ...直接给好的锚点... ]}               # 高级用法，原样透传

    `poi` 写 poi_id 或名称都行（引擎两侧都认）。duration 不用前端填：
    按 POI 表的 stay_min 取（电影 120、晚餐 60~90），取不到回退 120。
    """
    direct = body.get("anchors")
    if isinstance(direct, (list, tuple)):
        return [dict(a) for a in direct if isinstance(a, dict)]

    from service.usecases import sanitize_anchors

    pois = _pois(city, scenario)
    stay_of: dict[str, int] = {}
    for p in pois:
        stay_of[p.poi_id] = p.stay_min or 120
        stay_of[p.name] = p.stay_min or 120

    out: list[dict] = []
    for key, label in (("movie", "电影开场"), ("dinner", "晚餐订座")):
        sel = body.get(key)
        if not isinstance(sel, dict):
            continue
        poi = str(sel.get("poi") or "").strip()
        time = str(sel.get("time") or "").strip()
        if not poi or not time:
            continue
        out.append({
            "poi": poi,
            "time": time,
            # v1.6.11：一句话里给了区间（"18:05 到 20:25"）就用区间长度当片长，
            # 数据里的 120 只是默认值 —— 140 分钟的片子按 120 排，散场就会错 20 分钟。
            "duration_min": int(sel.get("duration_min") or stay_of.get(poi, 120)),
            "label": str(sel.get("label") or label),
        })
    return sanitize_anchors(out)


# ---------------------------------------------------------------- 一句话优先（v1.6.3）

_MOVIE_KW = ("电影", "场次", "看场", "影院", "影城", "imax")
_DINNER_KW = ("晚餐", "晚饭", "午餐", "午饭", "订座", "吃饭", "聚餐", "吃")
_PM_WORDS = ("中午", "午后", "下午", "傍晚", "晚上", "夜里", "今晚")
_AM_WORDS = ("凌晨", "早上", "早晨", "上午")


_CN_DIGIT = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
             "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}


def _cn_to_int(token: str) -> int | None:
    """「两」「十」「十一」「二十」→ int；阿拉伯数字原样。"""
    token = (token or "").strip()
    if not token:
        return None
    if token.isdigit():
        return int(token)
    if token.startswith("零"):              # "零五" 这种分钟写法
        return _cn_to_int(token[1:]) or 0
    if token in _CN_DIGIT:
        return _CN_DIGIT[token]
    if token.startswith("十"):
        return 10 + (_CN_DIGIT.get(token[1:], 0) if len(token) > 1 else 0)
    if "十" in token:
        tens, _, ones = token.partition("十")
        return _CN_DIGIT.get(tens, 1) * 10 + _CN_DIGIT.get(ones, 0)
    return None


def _chinese_time_to_hhmm(text: str) -> list[tuple[str, int]]:
    """把「下午2点半」「晚上七点」「十一点前」这类时刻抽成 (HH:MM, 位置)。

    为什么手写规则而不是让模型抽：这是**硬时刻**，错一分钟就是错过一场电影。
    规则可测、离线、逐字可复现 —— 模型抽出来的时间只能当参考，不能当锚点。

    v1.6.11：支持中文数字（"两点""十一点"）。以前只认阿拉伯数字，
    于是"下午大概两点出发""十一点之前赶回学校"这两句全被忽略。
    """
    out: list[tuple[str, int]] = []
    last_pm = False
    # 时段词和数字之间允许夹一点口语（"下午**大概**两点""晚上**七点**"），
    # 否则"下午大概两点出发"会被抽成 02:00（实测踩过）。
    for m in re.finditer(r"(凌晨|早上|早晨|上午|中午|午后|下午|傍晚|晚上|夜里|今晚)?"
                         r"(?:(?!凌晨|早上|早晨|上午|中午|午后|下午|傍晚|晚上|夜里|今晚)[^0-9一二两三四五六七八九十]){0,4}"
                         r"([一二两三四五六七八九十\d]{1,3})\s*点\s*"
                         r"(半|一刻|三刻|([零一二两三四五六七八九十\d]{1,3})\s*分?)?",
                         text):
        word, hour_raw, part, digit = m.group(1) or "", m.group(2), m.group(3), m.group(4)
        hour = _cn_to_int(hour_raw)
        if hour is None or not (0 <= hour <= 23):
            continue
        if word:
            last_pm = word in _PM_WORDS
            if last_pm and hour < 12:
                hour += 12
        elif last_pm and hour < 12:
            # "…看电影，最后十一点之前赶回学校"：后半句没写"晚上"，但承接前文的晚间语境
            hour += 12
        if part == "半":
            minute = 30
        elif part == "一刻":
            minute = 15
        elif part == "三刻":
            minute = 45
        elif digit:
            # "十八点零五"：分钟是中文（零五）也要认，否则会静默变成整点
            minute = _cn_to_int(str(digit).strip()) or 0
            if minute >= 60:
                minute = 0
        else:
            minute = 0
        out.append(("%02d:%02d" % (hour, minute), m.start()))
    return out


def query_overrides(text: str, city: str = DEFAULT_CITY,
                    scenario: str = DEFAULT_SCENARIO) -> dict[str, Any]:
    """从一句话行程里抽出与面板筛选可能冲突的信息 —— **文本说了算**。

    返回::

        {"movie_time", "movie_poi", "dinner_time", "dinner_poi",
         "zone", "must_visit": [...], "picked": [...一句里认出了什么...]}

    只认「写明确的」：写出的具体时刻、点名的地点。没写就是没说，
    绝不脑补 —— 没写的维度照旧由面板筛选决定。
    """
    text = (text or "").strip()
    out: dict[str, Any] = {"movie_time": "", "movie_poi": "", "dinner_time": "",
                           "dinner_poi": "", "zone": "", "must_visit": [],
                           "start_time": "", "return_by": "", "return_requested": False,
                           "movie_duration": 0,
                           "picked": []}
    if not text:
        return out

    pois = _pois(city, scenario)
    zones = sorted({p.zone for p in pois if p.zone}, key=len, reverse=True)
    for z in zones:
        if z in text:
            out["zone"] = z
            out["picked"].append("商圈「%s」" % z)
            break

    # 时间候选：显式 HH:MM 优先（它比中文时刻精确），同一段话里都有就都要
    times: list[tuple[str, int]] = [
        ("%02d:%02d" % (int(m.group(1)), int(m.group(2))), m.start())
        for m in re.finditer(r"([01]?\d|2[0-3])[:：]([0-5]\d)", text)]
    times += _chinese_time_to_hhmm(text)

    # 「看18：05到20：25的电影」这种**区间写法**：关键字往往跟在结束时刻后面，
    # 但场次/订座认的都是开始时间 —— 把区间终点映射回区间起点，别认成散场时间。
    range_end_to_start: dict[int, str] = {}
    for m in re.finditer(
            r"([01]?\d|2[0-3])[:：]([0-5]\d)\s*(?:到|至|~|～|-|—|–)\s*"
            r"([01]?\d|2[0-3])[:：]([0-5]\d)", text):
        range_end_to_start[m.start(3)] = "%02d:%02d" % (int(m.group(1)), int(m.group(2)))

    def near_kw(pos: int, kws: tuple[str, ...]) -> bool:
        lo, hi = max(0, pos - 12), min(len(text), pos + 12)
        return any(k in text[lo:hi] for k in kws)

    for t, pos in times:
        eff = range_end_to_start.get(pos, t)
        tag = "" if eff == t else "（区间起点）"
        # 顺序即优先级：返程 > 电影 > 用餐 > 出发。
        # "十一点之前赶回学校" 的 ±12 字窗口里常常也扫到"吃饭"，
        # 先判返程才不会把回校时刻认成晚餐（实测踩过）。
        if near_kw(pos, ("回学校", "返校", "回宿舍", "赶回", "回校", "前得回", "前回")) \
                and not out["return_by"]:
            out["return_by"] = eff
            out["picked"].append("返程截止 %s" % eff)
        elif near_kw(pos, _MOVIE_KW) and not out["movie_time"]:
            out["movie_time"] = eff
            out["picked"].append("电影场次 %s%s" % (eff, tag))
        elif near_kw(pos, _DINNER_KW) and not out["dinner_time"]:
            out["dinner_time"] = eff
            out["picked"].append("用餐时间 %s%s" % (eff, tag))
        elif near_kw(pos, ("出发", "出门", "动身", "开始")) and not out["start_time"]:
            out["start_time"] = eff
            out["picked"].append("出发时间 %s" % eff)

    # 「回学校」这个动作本身：决定要不要在末尾补一段返程
    if any(k in text for k in ("回学校", "返校", "回宿舍", "回校", "赶回")):
        out["return_requested"] = True

    # 「18:05 到 20:25」这类区间：区间长度就是这场电影的时长（默认 120 是错的）
    for m in re.finditer(
            r"([01]?\d|2[0-3])[:：]([0-5]\d)\s*(?:到|至|~|～|-|—|–)\s*"
            r"([01]?\d|2[0-3])[:：]([0-5]\d)", text):
        if not (near_kw(m.start(), _MOVIE_KW) or near_kw(m.end(), _MOVIE_KW)):
            continue
        span = (int(m.group(3)) * 60 + int(m.group(4))) - (int(m.group(1)) * 60 + int(m.group(2)))
        if 20 <= span <= 300:
            out["movie_duration"] = span
            out["picked"].append("片长 %d 分钟（按 %s–%s 算）"
                                 % (span, m.group(1).zfill(2) + ":" + m.group(2),
                                    m.group(3).zfill(2) + ":" + m.group(4)))
            break

    # 点名的地点：点位表里认得出来的名字才算数（防止"去个安静的地方"被硬安到某店）。
    # 带分店后缀的名称（"星海渔港(星海广场店)"）用括号前的短名做匹配，
    # 用户只会写"星海渔港"，不会把分店名抄全。
    # v1.6.11：按**出现顺序**排 —— 用户说"先去雕塑公园"，它就是第一站。
    located: list[tuple[int, str]] = []
    for p in pois:
        short = re.split(r"[（(]", p.name)[0].strip()
        hit_name, hit_at = "", -1
        if len(p.name) >= 3 and p.name in text:
            hit_name, hit_at = p.name, text.find(p.name)
        elif len(short) >= 3 and short in text:
            hit_name, hit_at = short, text.find(short)
        else:
            # v1.6.11：用户写"雕塑公园"，数据里叫"大连雕塑公园" —— 全名对不上。
            # 用**最长可识别后缀**兜底（"大连雕塑公园"→"雕塑公园"），
            # 最短 3 个字，避免"公园""影城"这类 2 字后缀到处误伤。
            for cut in range(1, max(1, len(short) - 2)):
                tail = short[cut:]
                if len(tail) >= 3 and tail in text:
                    hit_name, hit_at = tail, text.find(tail)
                    break
        if not hit_name:
            continue
        if p.category == "电影" and not out["movie_poi"]:
            out["movie_poi"] = p.name
        elif p.category == "餐饮" and not out["dinner_poi"]:
            out["dinner_poi"] = p.name
        elif p.name not in out["must_visit"]:
            located.append((hit_at, p.name))
        if ("地点「%s」" % hit_name) not in out["picked"]:
            out["picked"].append("地点「%s」" % hit_name)
    located.sort()
    out["must_visit"] = [n for _, n in located]
    return out
