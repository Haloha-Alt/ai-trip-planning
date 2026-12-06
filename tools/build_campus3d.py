# -*- coding: utf-8 -*-
"""生成「校园 3D 沙盘」数据（凌水校区）。

产物
----
    data/cities/dalian/campus3d.json      —— 规范的 JSON（可被编辑器导入 / 被别的程序读）
    web/campus3d/campus3d-data.js         —— 同一份数据的 JS 版（file:// 双击也能跑，不用起服务）

用法
----
    .venv\\Scripts\\python.exe tools\\build_campus3d.py

数据从哪来（每一栋都带 src 字段，页面上会显示成小圆点）
----
    osm        OpenStreetMap 楼栋中心（WGS-84 → 已转 GCJ-02），最可信
    gaode      高德 POI 坐标，可信
    seed       建库时手填的近似值（偏差可达数百米，页面上标成「待校正」）
    inferred   按地址文字推断（只有主楼一栋）

体量（长宽 / 层数 / 朝向）是按楼型估的，不是测绘数据 —— 轮廓可以在
web/campus3d/editor.html 里对着截图逐栋改。这份文件是**生成物**，
要改楼请改上面的 OVR / 表，或直接在编辑器里改完导出。
"""

from __future__ import annotations

import csv
import json
import math
import os
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DALIAN = ROOT / "data" / "cities" / "dalian"
WEB3D = ROOT / "web" / "campus3d"

# 调试用：把产物写到别的目录（沙箱里进程写不进老仓库时用）
_OUT = os.environ.get("CAMPUS3D_OUT", "").strip()
if _OUT:
    OUT_JSON_DIR = Path(_OUT)
    WEB3D = Path(_OUT)
else:
    OUT_JSON_DIR = DALIAN
    WEB3D = ROOT / "web" / "campus3d"

# ---------------------------------------------------------------- 坐标

LON0, LAT0 = 121.5290, 38.8818          # 沙盘原点（校区几何中心附近）
KX = 111320.0 * math.cos(math.radians(LAT0))
KY = 110540.0


def ll(x: float, y: float):
    """米（东 x / 北 y）→ GCJ-02 经纬度。"""
    return [round(LON0 + x / KX, 6), round(LAT0 + y / KY, 6)]


def xy(lon: float, lat: float):
    return ((lon - LON0) * KX, (lat - LAT0) * KY)


# ---------------------------------------------------------------- 楼型与配色
# shape: rect / bar / l / u / t / oct
# 墙面色 / 屋顶色走"纸模型"配色，别用纯灰，屋顶要能一眼分出行政/教学/生活

CAT_STYLE = {
    "library":  dict(wall="#c9d6ce", roof="#5f7169", w=66, d=46, floors=5, shape="u"),
    "teaching": dict(wall="#ded5c4", roof="#8a7d6c", w=72, d=24, floors=5, shape="bar"),
    "canteen":  dict(wall="#e5cfb9", roof="#a2745a", w=46, d=32, floors=3, shape="rect"),
    "dorm":     dict(wall="#dbd1c1", roof="#8f7f68", w=58, d=16, floors=6, shape="bar"),
    "gym":      dict(wall="#cbd3d6", roof="#6f7d84", w=76, d=56, floors=3, shape="oct"),
    "activity": dict(wall="#d8ccd4", roof="#8a7180", w=44, d=30, floors=4, shape="l"),
    "medical":  dict(wall="#e3dad2", roof="#8d8175", w=38, d=22, floors=4, shape="rect"),
    "museum":   dict(wall="#d9cdb5", roof="#7c6a51", w=34, d=22, floors=2, shape="rect"),
    "service":  dict(wall="#d9d4ca", roof="#9b9488", w=15, d=12, floors=2, shape="rect"),
    "gate":     dict(wall="#c9b597", roof="#a08363", w=16, d=8, floors=1, shape="rect"),
    "main":     dict(wall="#d6cbb8", roof="#7d6a55", w=110, d=40, floors=8, shape="u"),
    "context":  dict(wall="#d7d1c4", roof="#8d8578", w=52, d=18, floors=4, shape="bar"),
}

# 单栋覆盖：尺寸 / 层数 / 形状 / 朝向（不写就按楼型默认）
OVR = {
    "DL001": dict(w=104, d=22, floors=6, shape="bar"),
    "DL002": dict(w=96, d=22, floors=6, shape="bar"),
    "DL003": dict(w=76, d=54, floors=5, shape="u", gap=28, dep=22),
    "DL004": dict(w=72, d=50, floors=5, shape="u", gap=26, dep=20),
    "DL005": dict(w=52, d=34, floors=9, shape="rect"),
    "DL006": dict(w=48, d=34, floors=4, shape="l"),
    "DL007": dict(w=44, d=30, floors=3),
    "DL008": dict(w=40, d=28, floors=3),
    "DL009": dict(w=38, d=26, floors=3),
    "DL010": dict(w=26, d=20, floors=2),
    "DL014": dict(w=42, d=24, floors=2, shape="rect"),
    "DL021": dict(w=40, d=24, floors=4),
    "DL023": dict(w=0, d=0),                      # 田径场：地面上画，不立楼
    "DL024": dict(w=88, d=62, floors=3, shape="oct"),
    "DL025": dict(w=58, d=40, floors=2, shape="rect"),
    "DL030": dict(w=44, d=30, floors=1, shape="rect"),   # 西山广场：低矮的连廊/看台
    "DL036": dict(w=30, d=20, floors=3),
    "DL038": dict(w=34, d=24, floors=3),
    "DL046": dict(w=36, d=26, floors=3),
    "DL062": dict(w=40, d=26, floors=3),
    "DL063": dict(w=34, d=18, floors=6, shape="bar"),
    "DL064": dict(w=44, d=30, floors=3),
    "DL066": dict(w=44, d=30, floors=3),
    "DL067": dict(w=40, d=26, floors=3),
    "DL068": dict(w=44, d=30, floors=3),
    "DL069": dict(w=52, d=18, floors=6, shape="bar"),
    "DL070": dict(w=46, d=16, floors=6, shape="bar"),
    "DL071": dict(w=54, d=16, floors=6, shape="bar"),
    "DL072": dict(w=54, d=16, floors=6, shape="bar"),
    "DL073": dict(w=50, d=16, floors=6, shape="bar"),
    "DL074": dict(w=56, d=16, floors=6, shape="bar"),
    "DL075": dict(w=52, d=16, floors=6, shape="bar"),
    "DL076": dict(w=48, d=16, floors=6, shape="bar"),
    "DL079": dict(w=0, d=0),
    "DL080": dict(w=0, d=0),
    "DL081": dict(w=0, d=0),
    "DL082": dict(w=0, d=0),
    "DL083": dict(w=0, d=0),
    "DL084": dict(w=0, d=0),
    "DL118": dict(w=36, d=24, floors=2),
}

# 不在 POI 表里、但沙盘上少了会认不出的楼（src=inferred，页面上会标注）
EXTRA = [
    dict(id="MAIN", poi_id="", name="主楼", cat="main", lon=121.52935, lat=38.88042,
         w=118, d=42, floors=8, shape="u", gap=34, dep=24, rot=-8, src="inferred",
         note="位置按「校史馆（主楼东侧）」推算，误差约百米"),
]

ZONES = [
    ("凌水主校区", 121.5298, 38.8812),
    ("西山生活区", 121.5243, 38.8778),
    ("北山生活区", 121.5303, 38.8891),
    ("西部校区", 121.5155, 38.8880),
]

# 地面上的运动场地（POI 里的「运动」大多其实是停车场，别混）
SPORTS = [
    dict(id="DL023", name="田径场", kind="track", lon=121.5304, lat=38.8859, w=118, d=78, rot=-8, rim="#3f8fd0"),
    dict(id="DL079", name="七七足球场", kind="field", lon=121.5291, lat=38.8850, w=92, d=58, rot=-8),
    dict(id="DL026", name="室外篮球场", kind="court", lon=121.5282, lat=38.8858, w=58, d=34, rot=-8),
    dict(id="DL080", name="体育场", kind="track", lon=121.5302, lat=38.8774, w=132, d=86, rot=-4, rim="#c05a48"),
    dict(id="DL081", name="东门篮球场", kind="court", lon=121.5330, lat=38.8779, w=46, d=30, rot=6),
    dict(id="DL084", name="东门网球场", kind="court", lon=121.5330, lat=38.8770, w=40, d=26, rot=6),
    dict(id="DL083", name="西山体育中心", kind="court", lon=121.5229, lat=38.8787, w=40, d=28, rot=12),
    dict(id="DL113", name="喷泉广场", kind="plaza", lon=121.5291, lat=38.8777, w=64, d=52, rot=0),
]

# 绿地（示意）
GREENS = [
    [121.5262, 38.8770, 121.5282, 38.8772, 121.5284, 38.8788, 121.5264, 38.8786],
    [121.5166, 38.8836, 121.5186, 38.8838, 121.5188, 38.8852, 121.5168, 38.8850],
    [121.5222, 38.8782, 121.5242, 38.8784, 121.5244, 38.8802, 121.5224, 38.8800],
    [121.5288, 38.8880, 121.5312, 38.8882, 121.5314, 38.8898, 121.5290, 38.8896],
    [121.5250, 38.8856, 121.5272, 38.8858, 121.5274, 38.8872, 121.5252, 38.8870],
    [121.5326, 38.8826, 121.5344, 38.8828, 121.5346, 38.8846, 121.5328, 38.8844],
]

# 水系：凌水河的一条支流（示意，沿校区西北边走）
WATER = [
    [121.5256, 38.8886, 121.5238, 38.8874, 121.5212, 38.8858, 121.5192, 38.8832,
     121.5178, 38.8806, 121.5172, 38.8782],
]

# 湖面（照着校方那套 3D 截图里的"湖 + 岛 + 白桥"做的示意水面，放在西山生活区的空地上）
LAKES = [
    dict(
        name="湖面（示意）",
        poly=[121.5232, 38.8786, 121.5246, 38.8790, 121.5248, 38.8800,
              121.5238, 38.8804, 121.5229, 38.8798, 121.5229, 38.8791],
        islands=[[121.5237, 38.8793, 121.5241, 38.8794, 121.5241, 38.8797, 121.5237, 38.8796]],
        bridges=[(121.5231, 38.8792, 121.5244, 38.8796, 6.0)],
    ),
]

# 道路（示意骨架：两条主轴 + 环路 + 四个校门）
ROADS = [
    dict(name="凌工路（校内段）", w=13, pts=[(121.5212, 38.8766), (121.5246, 38.8774), (121.5282, 38.8779), (121.5310, 38.8782), (121.5342, 38.8786)]),
    dict(name="明德路", w=11, pts=[(121.5296, 38.8752), (121.5298, 38.8790), (121.5300, 38.8826), (121.5305, 38.8860), (121.5309, 38.8888)]),
    dict(name="西环路", w=9, pts=[(121.5230, 38.8762), (121.5234, 38.8800), (121.5242, 38.8836), (121.5250, 38.8868)]),
    dict(name="北环路", w=9, pts=[(121.5248, 38.8876), (121.5284, 38.8879), (121.5312, 38.8878), (121.5340, 38.8870)]),
    dict(name="东环路", w=9, pts=[(121.5336, 38.8768), (121.5338, 38.8810), (121.5340, 38.8850), (121.5336, 38.8872)]),
    dict(name="中南路", w=9, pts=[(121.5222, 38.8818), (121.5262, 38.8820), (121.5300, 38.8821), (121.5336, 38.8822)]),
    dict(name="体育场路", w=8, pts=[(121.5282, 38.8772), (121.5306, 38.8774), (121.5330, 38.8776)]),
    dict(name="西山一路", w=8, pts=[(121.5220, 38.8778), (121.5236, 38.8796), (121.5252, 38.8812)]),
    dict(name="北门路", w=8, pts=[(121.5309, 38.8870), (121.5307, 38.8898)]),
    dict(name="西门路", w=8, pts=[(121.5269, 38.8784), (121.5294, 38.8782)]),
    dict(name="东门路", w=8, pts=[(121.5327, 38.8786), (121.5344, 38.8786)]),
    dict(name="西部校区路", w=9, pts=[(121.5238, 38.8852), (121.5196, 38.8856), (121.5158, 38.8860), (121.5130, 38.8864)]),
]

# 小路（人行步道，窄一点）
PATHS = [
    [(121.5272, 38.8778), (121.5286, 38.8786), (121.5298, 38.8792)],
    [(121.5286, 38.8800), (121.5272, 38.8812), (121.5260, 38.8820)],
    [(121.5166, 38.8846), (121.5152, 38.8872), (121.5146, 38.8892)],
    [(121.5290, 38.8866), (121.5276, 38.8878), (121.5270, 38.8890)],
]


# ---------------------------------------------------------------- 楼体几何

def _rot(pts, deg):
    c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    return [(x * c - y * s, x * s + y * c) for x, y in pts]


def make_shape(shape: str, w: float, d: float, opt: dict):
    hw, hd = w / 2.0, d / 2.0
    if shape == "rect":
        pts = [(-hw, -hd), (hw, -hd), (hw, hd), (-hw, hd)]
    elif shape == "bar":
        pts = [(-hw, -hd), (hw, -hd), (hw, hd), (-hw, hd)]
    elif shape == "l":
        cw, cd = w * 0.42, d * 0.40
        pts = [(-hw, -hd), (hw, -hd), (hw, hd - cd), (hw - cw, hd - cd), (hw - cw, hd), (-hw, hd)]
    elif shape == "u":
        gap = opt.get("gap", w * 0.38)
        dep = opt.get("dep", d * 0.42)
        pts = [(-hw, -hd), (hw, -hd), (hw, hd), (gap / 2, hd), (gap / 2, hd - dep),
               (-gap / 2, hd - dep), (-gap / 2, hd), (-hw, hd)]
    elif shape == "oct":
        cx, cy = w * 0.20, d * 0.20
        pts = [(-hw + cx, -hd), (hw - cx, -hd), (hw, -hd + cy), (hw, hd - cy),
               (hw - cx, hd), (-hw + cx, hd), (-hw, hd - cy), (-hw, -hd + cy)]
    else:
        pts = [(-hw, -hd), (hw, -hd), (hw, hd), (-hw, hd)]
    return pts


def poly_area(pts):
    s = 0.0
    for i in range(len(pts)):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % len(pts)]
        s += x1 * y2 - x2 * y1
    return abs(s) / 2.0


def default_rot(lon, lat):
    if lon < 121.5215:
        return -18
    if lat > 38.8872:
        return 6
    if lon < 121.5255 and lat < 38.8810:
        return 12
    return -8


# ---------------------------------------------------------------- 读 POI

def read_rows():
    campus = list(csv.DictReader(open(DALIAN / "pois_campus.csv", encoding="utf-8-sig")))
    main = {r["name"]: r for r in csv.DictReader(open(DALIAN / "pois.csv", encoding="utf-8-sig"))}
    rows = []
    for r in campus:
        m = main.get(r["name"])
        if m and m.get("source") == "osm":          # 校正过的点位以 osm 行为准
            r = dict(r, lat=m["lat"], lon=m["lon"], source="osm")
        rows.append(r)
    return rows


SKIP_CATS = {"交通", "公园"}


def classify(r):
    """→ (kind, cat)。kind: building / service / sport / parking / gate / skip"""
    name, cat = r["name"], r["category"]
    if cat == "运动" or cat == "体育馆" or "体育场" in name or "操场" in name:
        if cat == "体育馆":
            return "building", "gym"
        if "停车场" in name:
            return "parking", "parking"
        return "sport", "sport"
    if cat == "校门":
        return "gate", "gate"
    if cat in SKIP_CATS:
        return "skip", "skip"
    if cat == "教学楼":
        return "building", "teaching"
    if cat == "图书馆":
        return "building", "library"
    if cat == "食堂":
        return "building", "canteen"
    if cat == "宿舍":
        return "building", "dorm"
    if cat == "活动中心":
        return "building", "activity"
    if cat == "医疗":
        return "building", "medical"
    if cat == "展馆":
        return "building", "museum"
    return "service", "service"


PRIORITY = {"osm": 3, "gaode": 2, "seed": 1, "inferred": 0}


def build_buildings(rows):
    out = []
    for r in rows:
        kind, cat = classify(r)
        if kind not in ("building", "service"):
            continue
        lon, lat = float(r["lon"]), float(r["lat"])
        style = dict(CAT_STYLE[cat])
        ov = OVR.get(r["poi_id"], {})
        if ov.get("w") == 0:                        # 0 尺寸 = 地面设施，跳过
            continue
        w = ov.get("w", style["w"])
        d = ov.get("d", style["d"])
        floors = ov.get("floors", style["floors"])
        shape = ov.get("shape", style["shape"])
        rot = ov.get("rot", default_rot(lon, lat))
        local = make_shape(shape, w, d, ov)
        cx, cy = xy(lon, lat)
        out.append(dict(
            id=r["poi_id"], poi_id=r["poi_id"], name=r["name"], cat=cat, kind=kind,
            floors=floors, height=round(floors * 3.7 + 1.4, 1),
            src=r.get("source", "seed"), lon=lon, lat=lat,
            cx=cx, cy=cy, w=w, d=d, shape=shape, rot=rot,
            local=local, _priority=PRIORITY.get(r.get("source", "seed"), 1),
            note="", area=round(poly_area(local)),
        ))
    for e in EXTRA:
        style = dict(CAT_STYLE[e["cat"]])
        cx, cy = xy(e["lon"], e["lat"])
        out.append(dict(
            id=e["id"], poi_id="", name=e["name"], cat=e["cat"], kind="building",
            floors=e["floors"], height=round(e["floors"] * 3.7 + 1.4, 1),
            src=e["src"], lon=e["lon"], lat=e["lat"], cx=cx, cy=cy,
            w=e["w"], d=e["d"], shape=e["shape"], rot=e["rot"],
            local=make_shape(e["shape"], e["w"], e["d"], e), _priority=3,
            note=e.get("note", ""), area=round(poly_area(make_shape(e["shape"], e["w"], e["d"], e))),
        ))
    return out


# 这些 POI 其实在某栋楼里（学院牌子挂在主楼），单独立一栋就穿模了
ABSORB = {
    "大连理工大学水利工程学院": "MAIN",
}


def dedupe(buildings):
    """同一栋楼被录了两遍（如「活动中心」和「自习室(活动中心)」）→ 只留一栋，另一条降级成 POI 点。"""
    kept, dropped = [], []
    for b in sorted(buildings, key=lambda x: (-x["_priority"], -x["w"] * x["d"])):
        if b["name"] in ABSORB:
            host = ABSORB[b["name"]]
            dropped.append(dict(name=b["name"], poi_id=b["poi_id"], pt=[b["lon"], b["lat"]],
                                host=host, note="挂在 %s 里" % host))
            continue
        dup = None
        for k in kept:
            d = math.hypot(b["cx"] - k["cx"], b["cy"] - k["cy"])
            if d < 120 and (b["name"] in k["name"] or k["name"] in b["name"]) and len(b["name"]) > 2:
                dup = k
                break
            if d < 26:
                dup = k
                break
        if dup:
            dropped.append(dict(name=b["name"], poi_id=b["poi_id"], pt=[b["lon"], b["lat"]],
                                host=dup["id"], note="与 %s 同一栋" % dup["name"]))
        else:
            kept.append(b)
    return kept, dropped


def add_context(buildings, rnd):
    """补「背景体量」：不具名的灰楼，只为把校园的密度和肌理撑起来。

    不是凭空造楼 —— 只挨着已有的宿舍 / 教学 / 食堂成排补，页面上有开关可整层关掉，
    编辑器里也能删。答辩说法：「具名楼是我们核过的；灰色体量是示意背景」。
    """
    boxes = []
    for b in buildings:
        boxes.append((b["cx"] - b["w"] / 2 - 5, b["cy"] - b["d"] / 2 - 5,
                      b["cx"] + b["w"] / 2 + 5, b["cy"] + b["d"] / 2 + 5))

    def free(cx, cy, w, d):
        for (x1, y1, x2, y2) in boxes:
            if cx + w / 2 > x1 and cx - w / 2 < x2 and cy + d / 2 > y1 and cy - d / 2 < y2:
                return False
        return True

    out = []
    anchors = [b for b in buildings if b["cat"] in ("dorm", "teaching", "canteen", "service", "activity")]
    for b in anchors:
        rad = math.radians(b["rot"])
        along = (math.cos(rad), math.sin(rad))          # 楼长方向
        across = (-math.sin(rad), math.cos(rad))        # 楼深方向

        # 宿舍：照着截图里那种"一排一模一样"的做法，沿长轴补 4–6 栋
        if b["cat"] == "dorm" and b["area"] < 1400:
            w, d = b["w"] * 0.92, b["d"]
            step = w * 0.55 + 13
            for k in (-3, -2, -1, 1, 2, 3):
                if len(out) > 120:
                    break
                cx = b["cx"] + along[0] * step * k + across[0] * rnd.uniform(-4, 4)
                cy = b["cy"] + along[1] * step * k + across[1] * rnd.uniform(-4, 4)
                if not free(cx, cy, w, d):
                    continue
                floors = b["floors"]
                out.append(dict(
                    id="CTX%02d" % (len(out) + 1), poi_id="", name="", cat="dorm", kind="context",
                    floors=floors, height=round(floors * 3.7 + 1.2, 1),
                    src="context", lon=ll(cx, cy)[0], lat=ll(cx, cy)[1],
                    cx=cx, cy=cy, w=w, d=d, shape="bar", rot=b["rot"],
                    local=make_shape("bar", w, d, {}), _priority=0,
                    note="背景体量（示意）", area=round(w * d),
                ))
                boxes.append((cx - w / 2 - 5, cy - d / 2 - 5, cx + w / 2 + 5, cy + d / 2 + 5))
            continue

        n = 2 if b["area"] > 700 else 1
        for k in range(n):
            for attempt in range(8):
                dist = b["d"] / 2 + 24 + attempt * 9 + rnd.uniform(0, 12)
                cx = b["cx"] + across[0] * dist + along[0] * rnd.uniform(-24, 24)
                cy = b["cy"] + across[1] * dist + along[1] * rnd.uniform(-24, 24)
                w = rnd.choice([44, 50, 56, 62])
                d = rnd.choice([14, 17, 20])
                if not free(cx, cy, w, d):
                    continue
                floors = rnd.choice([3, 4, 5, 6])
                out.append(dict(
                    id="CTX%02d" % (len(out) + 1), poi_id="", name="", cat="context", kind="context",
                    floors=floors, height=round(floors * 3.7 + 1.2, 1),
                    src="context", lon=ll(cx, cy)[0], lat=ll(cx, cy)[1],
                    cx=cx, cy=cy, w=w, d=d, shape="bar", rot=b["rot"] + rnd.choice([-1.5, 0, 1.5]),
                    local=make_shape("bar", w, d, {}), _priority=0,
                    note="背景体量（示意）", area=round(w * d),
                ))
                boxes.append((cx - w / 2 - 5, cy - d / 2 - 5, cx + w / 2 + 5, cy + d / 2 + 5))
                break
    return out


def infill(buildings, plates, rnd, target=360):
    """街区级补全：按抖动网格把校园"填满"，让每一片都有楼。

    这些楼**不具名**（kind=context），因为公开数据里没有它们的名字；
    页面上可以一键关掉，编辑器里也能删。具名楼一律不动。
    """
    plate_xy = [[xy(*p) for p in pl] for pl in plates]
    if not plate_xy:
        return []

    # 已有楼：用半径近似占位
    boxes = []
    for b in buildings:
        r = 0.5 * math.hypot(b["w"], b["d"]) * 0.52
        boxes.append((b["cx"], b["cy"], r))

    # 道路：线段 + 半宽
    segs = []
    for rd in ROADS:
        pts = [xy(*p) for p in rd["pts"]]
        for i in range(len(pts) - 1):
            segs.append((pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1], rd["w"] / 2 + 5))

    # 水面 / 运动场：不许压
    blocked = []
    for w in WATER:
        blocked.append([xy(p[0], p[1]) for p in zip(w[0::2], w[1::2])])
    for lk in LAKES:
        blocked.append([xy(p[0], p[1]) for p in zip(lk["poly"][0::2], lk["poly"][1::2])])
    for s in SPORTS:
        scx, scy = xy(s["lon"], s["lat"])
        base = [(-s["w"] / 2, -s["d"] / 2), (s["w"] / 2, -s["d"] / 2),
                (s["w"] / 2, s["d"] / 2), (-s["w"] / 2, s["d"] / 2)]
        blocked.append([(scx + x, scy + y) for x, y in _rot(base, s["rot"])])

    def free(cx, cy, rad):
        if any((cx - bx) ** 2 + (cy - by) ** 2 < (br + rad + 8) ** 2 for bx, by, br in boxes):
            return False
        for (x1, y1, x2, y2, w) in segs:
            if _seg_dist(cx, cy, x1, y1, x2, y2) < w + rad * 0.8:
                return False
        for pl in blocked:
            if inside(pl, cx, cy):
                return False
        return True

    xs = [p[0] for pl in plate_xy for p in pl]
    ys = [p[1] for pl in plate_xy for p in pl]
    minx, maxx = min(xs), max(xs)
    miny, maxy = min(ys), max(ys)

    kinds = [
        ("dorm", 0.32, dict(w=(56, 74), d=(15, 18), floors=(5, 7))),
        ("teaching", 0.30, dict(w=(70, 100), d=(22, 30), floors=(4, 6))),
        ("courtyard", 0.16, dict(w=(52, 72), d=(40, 52), floors=(3, 5))),
        ("service", 0.22, dict(w=(18, 30), d=(14, 20), floors=(2, 3))),
    ]
    cum, acc = [], 0.0
    for _, wt, _ in kinds:
        acc += wt
        cum.append(acc)

    out = []
    step = 44.0
    gy = miny
    while gy < maxy and len(buildings) + len(out) < target:
        gx = minx
        while gx < maxx and len(buildings) + len(out) < target:
            cx = gx + rnd.uniform(-11, 11)
            cy = gy + rnd.uniform(-11, 11)
            gx += step
            if not any(inside(pl, cx, cy) for pl in plate_xy):
                continue
            if rnd.random() < 0.18:      # 留出空地 / 内院，别排成兵营
                continue
            r = rnd.random()
            for i, (kname, _, cfg) in enumerate(kinds):
                if r <= cum[i]:
                    break
            w = rnd.uniform(*cfg["w"])
            d = rnd.uniform(*cfg["d"])
            floors = rnd.randint(*cfg["floors"])
            rad = 0.5 * math.hypot(w, d) * 0.52
            if not free(cx, cy, rad):
                continue
            lon, lat = ll(cx, cy)
            shape = {"dorm": "bar", "teaching": "bar", "courtyard": "u", "service": "rect"}[kname]
            cat = {"dorm": "dorm", "teaching": "teaching", "courtyard": "activity", "service": "service"}[kname]
            out.append(dict(
                id="IF%03d" % (len(out) + 1), poi_id="", name="",
                cat=cat,
                kind="context",
                floors=floors, height=round(floors * 3.7 + 1.2, 1),
                src="context", lon=lon, lat=lat, cx=cx, cy=cy,
                w=w, d=d, shape=shape, rot=default_rot(lon, lat) + rnd.choice([-4, 0, 0, 4]),
                local=make_shape(shape, w, d, dict(gap=w * 0.34, dep=d * 0.40)),
                _priority=0, note="街区补全（示意体量）", area=round(w * d),
            ))
            boxes.append((cx, cy, rad))
        gy += step
    return out


def separate(buildings, rounds=7):
    """轻量分离：楼挨太近会把沙盘挤成一坨。优先级低的挪，锚点楼不动。"""
    for _ in range(rounds):
        for i in range(len(buildings)):
            a = buildings[i]
            ra = 0.42 * math.sqrt(a["w"] * a["d"])
            for j in range(i + 1, len(buildings)):
                b = buildings[j]
                rb = 0.42 * math.sqrt(b["w"] * b["d"])
                dx, dy = b["cx"] - a["cx"], b["cy"] - a["cy"]
                dist = math.hypot(dx, dy)
                need = ra + rb * 0.72
                if dist >= need or dist < 1e-6:
                    continue
                push = (need - dist) * 0.55
                ux, uy = dx / dist, dy / dist
                pa = PRIORITY.get(a["src"], 1) * a["w"] * a["d"]
                pb = PRIORITY.get(b["src"], 1) * b["w"] * b["d"]
                total = pa + pb if (pa + pb) else 1.0
                a["cx"] -= ux * push * (pb / total) * 2
                a["cy"] -= uy * push * (pb / total) * 2
                b["cx"] += ux * push * (pa / total) * 2
                b["cy"] += uy * push * (pa / total) * 2


def finish_polys(buildings):
    for b in buildings:
        pts = _rot(b["local"], b["rot"])
        b["poly"] = [ll(b["cx"] + x, b["cy"] + y) for x, y in pts]
        b["cx_lon"], b["cy_lat"] = ll(b["cx"], b["cy"])


# ---------------------------------------------------------------- 底板

def convex_hull(points):
    pts = sorted(set(points))
    if len(pts) <= 2:
        return pts

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower = []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    upper = []
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return lower[:-1] + upper[:-1]


def chaikin(pts, iters=2, keep_closed=True):
    for _ in range(iters):
        out = []
        n = len(pts)
        for i in range(n if keep_closed else n - 1):
            p, q = pts[i], pts[(i + 1) % n]
            out.append((p[0] * 0.75 + q[0] * 0.25, p[1] * 0.75 + q[1] * 0.25))
            out.append((p[0] * 0.25 + q[0] * 0.75, p[1] * 0.25 + q[1] * 0.75))
        pts = out
    return pts


def _seg_dist(px, py, x1, y1, x2, y2):
    dx, dy = x2 - x1, y2 - y1
    L2 = dx * dx + dy * dy
    if L2 < 1e-9:
        return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / L2))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


def build_plates(buildings, cell=22.0, reach=72.0, min_area=26000.0):
    """底板不画成一个大凸包（会留出大片空地），而是沿着楼群"长"出来：
    把平面切成网格 → 离楼 72m 内的格子算校园 → 沿着占用格描边 → 简化 + 圆角。

    这样沙盘的轮廓是跟着楼走的，有几片就画几片（主校区 / 西山 / 北山 / 西部校区）。
    """
    polys = []
    for b in buildings:
        pts = [xy(*p) for p in b["poly"]]
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        polys.append((min(xs), min(ys), max(xs), max(ys), pts))

    minx = min(p[0] for p in polys) - reach - cell * 2
    miny = min(p[1] for p in polys) - reach - cell * 2
    maxx = max(p[2] for p in polys) + reach + cell * 2
    maxy = max(p[3] for p in polys) + reach + cell * 2
    nx = int((maxx - minx) / cell) + 1
    ny = int((maxy - miny) / cell) + 1

    occ = [[False] * nx for _ in range(ny)]
    for gy in range(ny):
        cy = miny + (gy + 0.5) * cell
        for gx in range(nx):
            cx = minx + (gx + 0.5) * cell
            near = False
            for (x1, y1, x2, y2, pts) in polys:
                if cx < x1 - reach or cx > x2 + reach or cy < y1 - reach or cy > y2 + reach:
                    continue
                if inside(pts, cx, cy):
                    near = True
                    break
                for i in range(len(pts)):
                    a = pts[i]; b2 = pts[(i + 1) % len(pts)]
                    if _seg_dist(cx, cy, a[0], a[1], b2[0], b2[1]) <= reach:
                        near = True
                        break
                if near:
                    break
            occ[gy][gx] = near

    # 形态学：先闭运算把挨得近的楼群连成一片，再轻微膨胀留出人行道边距
    def dilate(grid, k):
        for _ in range(k):
            nxt = [row[:] for row in grid]
            for gy in range(ny):
                for gx in range(nx):
                    if grid[gy][gx]:
                        for dy in (-1, 0, 1):
                            for dx in (-1, 0, 1):
                                yy, xx = gy + dy, gx + dx
                                if 0 <= yy < ny and 0 <= xx < nx:
                                    nxt[yy][xx] = True
            grid = nxt
        return grid

    def erode(grid, k):
        for _ in range(k):
            nxt = [row[:] for row in grid]
            for gy in range(ny):
                for gx in range(nx):
                    if not grid[gy][gx]:
                        continue
                    for dy in (-1, 0, 1):
                        for dx in (-1, 0, 1):
                            yy, xx = gy + dy, gx + dx
                            if not (0 <= yy < ny and 0 <= xx < nx) or not grid[yy][xx]:
                                nxt[gy][gx] = False
                                break
                        if not nxt[gy][gx]:
                            break
            grid = nxt
        return grid

    grown = dilate(occ, 3)
    grown = erode(grown, 3)          # 闭运算：把近处的楼群连成一片
    grown = erode(grown, 2)
    grown = dilate(grown, 2)         # 开运算：削掉连出来的细长尾巴
    grown = dilate(grown, 1)         # 再留一点人行道边距

    # 沿占用格描边（顺时针方向的边，保证外轮廓 CCW）
    edges = {}
    for gy in range(ny):
        for gx in range(nx):
            if not grown[gy][gx]:
                continue
            x0, y0 = minx + gx * cell, miny + gy * cell
            x1, y1 = x0 + cell, y0 + cell
            if gy == 0 or not grown[gy - 1][gx]:
                edges.setdefault((x0, y0), []).append((x1, y0))       # 下边向左→右
            if gx == nx - 1 or not grown[gy][gx + 1]:
                edges.setdefault((x1, y0), []).append((x1, y1))
            if gy == ny - 1 or not grown[gy + 1][gx]:
                edges.setdefault((x1, y1), []).append((x0, y1))
            if gx == 0 or not grown[gy][gx - 1]:
                edges.setdefault((x0, y1), []).append((x0, y0))

    loops = []
    while edges:
        start = next(iter(edges))
        loop = [start]
        cur = start
        guard = 0
        while guard < 100000:
            guard += 1
            nxts = edges.get(cur)
            if not nxts:
                break
            nxt = nxts.pop()
            if not nxts:
                del edges[cur]
            loop.append(nxt)
            cur = nxt
            if cur == start:
                break
        if len(loop) > 4:
            loops.append(loop[:-1])

    def rdp(pts, eps):
        if len(pts) < 3:
            return pts
        (x1, y1), (x2, y2) = pts[0], pts[-1]
        dmax, idx = 0.0, 0
        for i in range(1, len(pts) - 1):
            d = _seg_dist(pts[i][0], pts[i][1], x1, y1, x2, y2)
            if d > dmax:
                dmax, idx = d, i
        if dmax > eps:
            left = rdp(pts[:idx + 1], eps)
            right = rdp(pts[idx:], eps)
            return left[:-1] + right
        return [pts[0], pts[-1]]

    out = []
    for loop in loops:
        area = poly_area(loop)
        if abs(area) < min_area:
            continue
        closed = loop + [loop[0]]
        simp = rdp(closed, 12.0)
        if len(simp) > 3:
            simp = chaikin(simp[:-1], 1)
            simp = chaikin(simp, 1)
            simp = rdp(simp + [simp[0]], 3.5)[:-1]
        if poly_area(simp) < 0:
            simp.reverse()
        out.append([ll(x, y) for x, y in simp])
    out.sort(key=lambda p: -len(p))
    return out


def inside(poly_xy, x, y):
    c = False
    n = len(poly_xy)
    for i in range(n):
        x1, y1 = poly_xy[i]
        x2, y2 = poly_xy[(i + 1) % n]
        if ((y1 > y) != (y2 > y)) and (x < (x2 - x1) * (y - y1) / (y2 - y1 + 1e-12) + x1):
            c = not c
    return c


# ---------------------------------------------------------------- 树

def build_trees(buildings, plates, roads):
    rnd = random.Random(20261130)
    plates_xy = [[xy(*p) for p in pl] for pl in plates]
    boxes = []
    for b in buildings:
        xs = [xy(*p)[0] for p in b["poly"]]
        ys = [xy(*p)[1] for p in b["poly"]]
        boxes.append((min(xs) - 4, min(ys) - 4, max(xs) + 4, max(ys) + 4))

    def ok(x, y, min_gap=7.0):
        if not any(inside(pl, x, y) for pl in plates_xy):
            return False
        for (x1, y1, x2, y2) in boxes:
            if x1 <= x <= x2 and y1 <= y <= y2:
                return False
        return True

    trees = []
    for road in roads:
        pts = [xy(*p) for p in road["pts"]]
        for i in range(len(pts) - 1):
            (x1, y1), (x2, y2) = pts[i], pts[i + 1]
            seg = math.hypot(x2 - x1, y2 - y1)
            steps = max(1, int(seg / 12))
            for k in range(steps):
                t = (k + 0.5) / steps
                x, y = x1 + (x2 - x1) * t, y1 + (y2 - y1) * t
                nx, ny = -(y2 - y1) / seg, (x2 - x1) / seg
                for side in (-1, 1):
                    off = (road["w"] / 2 + 6 + rnd.uniform(0, 5)) * side
                    tx, ty = x + nx * off, y + ny * off
                    if rnd.random() < 0.55 and ok(tx, ty):
                        if all((tx - a) ** 2 + (ty - b) ** 2 > 49 for a, b, _ in trees):
                            trees.append((tx, ty, round(rnd.uniform(0.82, 1.22), 2)))
    for g in GREENS:
        gx = [xy(p[0], p[1]) for p in zip(g[0::2], g[1::2])]
        minx = min(p[0] for p in gx); maxx = max(p[0] for p in gx)
        miny = min(p[1] for p in gx); maxy = max(p[1] for p in gx)
        for _ in range(46):
            x = rnd.uniform(minx, maxx)
            y = rnd.uniform(miny, maxy)
            if inside(gx, x, y) and ok(x, y) and all((x - a) ** 2 + (y - b) ** 2 > 60 for a, b, _ in trees):
                trees.append((x, y, round(rnd.uniform(0.8, 1.25), 2)))
    # 楼前屋后补几棵：截图上几乎每栋楼都被树围着
    for b in buildings:
        if b["kind"] != "context" and b["cat"] not in ("dorm", "teaching"):
            continue
        if rnd.random() < 0.35:
            continue
        bpoly = [xy(*p) for p in b["poly"]]
        ang = math.radians(b["rot"])
        along = (math.cos(ang), math.sin(ang))
        across = (-math.sin(ang), math.cos(ang))
        for _ in range(rnd.choice([1, 2])):
            off = b["d"] / 2 + rnd.uniform(5, 10)
            side = rnd.choice([-1, 1])
            t = rnd.uniform(-b["w"] / 2, b["w"] / 2)
            tx = b["cx"] + across[0] * off * side + along[0] * t
            ty = b["cy"] + across[1] * off * side + along[1] * t
            if not any(inside(pl, tx, ty) for pl in plates_xy):
                continue
            if inside(bpoly, tx, ty):
                continue
            if all((tx - a) ** 2 + (ty - bb2) ** 2 > 36 for a, bb2, _ in trees):
                trees.append((tx, ty, round(rnd.uniform(0.75, 1.15), 2)))
    return [[round(ll(x, y)[0], 6), round(ll(x, y)[1], 6), s] for x, y, s in trees]


# ---------------------------------------------------------------- 游线

ROUTES = [
    dict(
        id="newbie", name="新生第一天", color="#b4532f",
        blurb="南门进校 → 图书馆 → 教学楼 → 吃饭 → 体育馆 → 北门。走完你就知道明天该往哪走。",
        stops=[
            dict(poi="DL115", title="南门", text="新生的第一站。南门进校最省事：门口就是凌工路，公交和网约车都停这儿。"),
            dict(poi="DL003", title="伯川图书馆", text="以老校长屈伯川命名，是主校区的主图书馆。开学第一周先来把借阅权限和座位系统摸清，期末能救命。"),
            dict(poi="DL001", title="综合教学一号楼", text="大一的高数、大物多半在这栋。楼很长，教室号按楼层分段，第一次上课提前十分钟。"),
            dict(poi="DL007", title="第一食堂", text="中午这里人最多，11:40 前后差十分钟能差出一条队。二楼窗口比一楼清净。"),
            dict(poi="DL006", title="大学生活动中心", text="社团招新、讲座、排练都在这儿。三楼有自习区，比图书馆好抢座。"),
            dict(poi="DL024", title="刘长春体育馆", text="以短跑名将刘长春命名。羽毛球和篮球要提前预约，晚上七点后的场最难抢。"),
            dict(poi="DL117", title="北门", text="北门出去就是新新园，超市、打印店、小吃都在这一带。夜里回校记得看好门禁时间。"),
        ],
    ),
    dict(
        id="guest", name="访客一小时", color="#2f6b53",
        blurb="给家长和来访老师：主楼、两座图书馆、北门。一条线看完学校的门面。",
        stops=[
            dict(poi="DL115", title="南门", text="访客从南门进最直观：正对主楼轴线，一眼看到学校的主干道。"),
            dict(poi="MAIN", title="主楼", text="学校的中轴地标，很多合影都在这儿拍。楼前广场视野开阔，往北一路能走到教学区。"),
            dict(poi="DL003", title="伯川图书馆", text="主校区的主图书馆之一。外墙是浅色石材，门口的台阶是学生约见面的默认地点。"),
            dict(poi="DL004", title="令希图书馆", text="西部校区的大图书馆，以老校长钱令希命名。如果时间够，值得进去看一眼阅览大厅。"),
            dict(poi="DL117", title="北门", text="北门一带是生活区，出校就是新新园商圈。结束参观前可以在这儿吃口东西。"),
        ],
    ),
    dict(
        id="study", name="自习一日", color="#2f5f8a",
        blurb="北门 → 令希 → 伯川 → 食堂 → 田径场。空调、座位、吃饭、放风，一条龙。",
        stops=[
            dict(poi="DL117", title="北门", text="从北门进，先去西部校区。早上的路最空，骑车八分钟。"),
            dict(poi="DL004", title="令希图书馆", text="早上八点半开门，二层靠窗的位置光线最好。占座要刷卡，别用书压座。"),
            dict(poi="DL003", title="伯川图书馆", text="中午转场到主校区。伯川的研讨间可以预约，小组作业建议直接约一间。"),
            dict(poi="DL009", title="第三食堂", text="下午两点前后人最少。吃完别急着回馆，走廊里站一会儿，效率更高。"),
            dict(poi="DL023", title="田径场", text="傍晚的田径场是放风标配。跑两圈，再看会儿晚霞，回去还能再战两小时。"),
        ],
    ),
]


# ---------------------------------------------------------------- 组装

def main():
    rows = read_rows()
    buildings = build_buildings(rows)
    buildings, poi_only = dedupe(buildings)
    rnd = random.Random(20261130)
    context = add_context(buildings, rnd)
    buildings += context
    separate(buildings)
    finish_polys(buildings)

    # 先用具名楼 + 成排体量算出校园轮廓，再在轮廓内做街区补全，最后重算一次轮廓
    plates = build_plates(buildings)
    filled = infill(buildings, plates, rnd)
    buildings += filled
    separate(buildings)
    finish_polys(buildings)
    plates = build_plates(buildings)
    plate = plates[0] if plates else []
    trees = build_trees(buildings, plates, ROADS)

    # 自检：每栋楼都必须落在某块底板里，否则沙盘上会"悬空"
    plate_xy = [[xy(*p) for p in pl] for pl in plates]
    loose = [b["name"] for b in buildings if b["name"]
             and not any(inside(pl, b["cx"], b["cy"]) for pl in plate_xy)]
    if loose:
        print("!! 有 %d 栋楼在底板外：%s" % (len(loose), "、".join(loose[:6])))

    # 地面设施：停车场、运动场
    parking = []
    for r in rows:
        kind, _ = classify(r)
        if kind == "parking":
            parking.append([round(float(r["lon"]), 6), round(float(r["lat"]), 6)])
    sports = []
    for s in SPORTS:
        scx, scy = xy(s["lon"], s["lat"])
        base = [(-s["w"] / 2, -s["d"] / 2), (s["w"] / 2, -s["d"] / 2),
                (s["w"] / 2, s["d"] / 2), (-s["w"] / 2, s["d"] / 2)]
        sports.append(dict(
            id=s["id"], name=s["name"], kind=s["kind"],
            poly=[ll(scx + x, scy + y) for x, y in _rot(base, s["rot"])],
            center=[s["lon"], s["lat"]], size=[s["w"], s["d"]], rot=s["rot"],
            rim=s.get("rim", ""),
        ))

    gates = []
    for r in rows:
        if r["category"] == "校门":
            gates.append(dict(id=r["poi_id"], name=r["name"], pt=[round(float(r["lon"]), 6), round(float(r["lat"]), 6)]))

    data = dict(
        schema="campus3d/1",
        campus=dict(
            id="dut-linghsui", name="大连理工大学 · 凌水校区",
            short="凌水校区", coord="gcj02", center=[LON0, LAT0],
            note="楼位来自 OSM / 高德公开点位；体量与轮廓为示意，可在编辑器里逐栋校正。",
            built="2026-11-30",
        ),
        plate=plate,
        plates=plates,
        zones=[dict(name=n, pt=[lon, lat]) for n, lon, lat in ZONES],
        buildings=[dict(
            id=b["id"], poi_id=b["poi_id"], name=b["name"], cat=b["cat"], kind=b["kind"],
            floors=b["floors"], height=b["height"], poly=b["poly"],
            src=b["src"], note=b["note"], area=b["area"],
            center=[b["cx_lon"], b["cy_lat"]], size=[b["w"], b["d"]], rot=b["rot"],
        ) for b in buildings],
        ground=dict(
            plate=plate,
            green=[dict(poly=[[round(g[i], 6), round(g[i + 1], 6)] for i in range(0, len(g), 2)], name="") for g in GREENS],
            water=[dict(poly=[[round(w[i], 6), round(w[i + 1], 6)] for i in range(0, len(w), 2)], name="凌水河") for w in WATER],
            lakes=[dict(name=lk["name"],
                        poly=[[round(lk["poly"][i], 6), round(lk["poly"][i + 1], 6)] for i in range(0, len(lk["poly"]), 2)],
                        islands=[[[round(isl[i], 6), round(isl[i + 1], 6)] for i in range(0, len(isl), 2)] for isl in lk["islands"]],
                        bridges=[dict(pts=[[round(b[0], 6), round(b[1], 6)], [round(b[2], 6), round(b[3], 6)]], w=b[4]) for b in lk["bridges"]])
                   for lk in LAKES],
            roads=[dict(name=r["name"], w=r["w"], pts=[[round(p[0], 6), round(p[1], 6)] for p in r["pts"]]) for r in ROADS],
            paths=[dict(w=3.6, pts=[[round(p[0], 6), round(p[1], 6)] for p in pth]) for pth in PATHS],
            sports=sports,
            parking=parking,
        ),
        trees=trees,
        gates=gates,
        pois=poi_only,
        routes=ROUTES,
    )

    out_json = OUT_JSON_DIR / "campus3d.json"
    out_json.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")

    WEB3D.mkdir(parents=True, exist_ok=True)
    js = "/* 自动生成，别手改：tools/build_campus3d.py */\nwindow.CAMPUS3D_DATA = "
    js += json.dumps(data, ensure_ascii=False, separators=(",", ":")) + ";\n"
    (WEB3D / "campus3d-data.js").write_text(js, encoding="utf-8")

    n_large = sum(1 for b in buildings if b["area"] > 300)
    print("楼宇 %d 栋（其中 >300㎡ %d 栋，背景体量 %d）" % (len(buildings), n_large, len(context)))
    print("降级成 POI 点的重复项 %d 条：%s" % (len(poi_only), "、".join(p["name"] for p in poi_only)))
    print("底板顶点 %d / 树 %d 棵 / 道路 %d 条 / 运动场 %d 处 / 游线 %d 条"
          % (len(plate), len(trees), len(ROADS), len(sports), len(ROUTES)))
    print("json %.1f KB / js %.1f KB"
          % (out_json.stat().st_size / 1024, (WEB3D / "campus3d-data.js").stat().st_size / 1024))
    src_count = {}
    for b in buildings:
        src_count[b["src"]] = src_count.get(b["src"], 0) + 1
    print("来源分布", src_count)


if __name__ == "__main__":
    main()
