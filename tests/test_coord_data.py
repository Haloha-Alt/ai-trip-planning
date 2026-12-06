# @author: 助手
"""坐标数据本身的回归测试（v1.6.7）。

背景：地图"定位不准"修完之后，最怕的是下一轮改数据又把它弄回去。
下面这几条都不依赖具体业务数值，只依赖"物理上说得通"：

1. 经纬度不许写反 —— 中国境内纬度 3.86~53.55、经度 73.66~135.05，
   一旦把 121 填进纬度列，立刻越界（这就是最常见的抄错方式）。
2. 每个点必须在自己城市中心 60 km 内 —— 抄到别的城市、抄成隔壁城市的点都会被抓到。
3. 不同 POI 不许共用同一个坐标 —— 复制粘贴整行忘改坐标的典型症状。
4. 锚点表里写错 poi_id 会静默失效，所以逐个对回 pois.csv。
"""

from __future__ import annotations

import csv
import unittest
from pathlib import Path

from data.cities import city_info, list_cities
from data.loader import load_pois
from engine.config import load_scenario
from engine.geo import haversine_km

ROOT = Path(__file__).resolve().parents[1]
CHINA = (3.86, 73.66, 53.55, 135.05)      # lat_min, lon_min, lat_max, lon_max
MAX_KM_FROM_CENTER = 60.0


def _dalian_pois() -> list[dict]:
    p = ROOT / "data" / "cities" / "dalian" / "pois.csv"
    with p.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


class TestCoordinateSanity(unittest.TestCase):
    def test_all_cities_within_china_and_near_center(self):
        for key in list_cities():
            info = city_info(key)
            if not info:
                continue
            try:
                pois = load_pois(load_scenario("daily"), key)
            except Exception:            # noqa: BLE001 - 没数据的城市包跳过
                continue
            for p in pois:
                if not (p.lat or p.lon):
                    continue
                self.assertTrue(CHINA[0] <= p.lat <= CHINA[2],
                                "%s/%s 纬度 %.5f 不在中国境内（经纬度写反了？）"
                                % (key, p.poi_id, p.lat))
                self.assertTrue(CHINA[1] <= p.lon <= CHINA[3],
                                "%s/%s 经度 %.5f 不在中国境内" % (key, p.poi_id, p.lon))
                d = haversine_km(p.lat, p.lon, info.lat, info.lon)
                self.assertLess(d, MAX_KM_FROM_CENTER,
                                "%s/%s（%s）离城市中心 %.0f km，多半抄到别处了"
                                % (key, p.poi_id, p.name, d))

    def test_no_duplicate_coordinates(self):
        """同一份数据里两个不同的点坐标完全相同 —— 典型的复制粘贴没改坐标。"""
        seen: dict[tuple, str] = {}
        for r in _dalian_pois():
            k = (round(float(r["lat"]), 6), round(float(r["lon"]), 6))
            if k in seen:
                self.fail("坐标重复：%s 与 %s 都在 %.6f,%.6f"
                          % (seen[k], r["poi_id"], k[0], k[1]))
            seen[k] = r["poi_id"]

    def test_source_date_is_iso_when_present(self):
        """source_date 只在核对过时才写，写了就必须是 YYYY-MM-DD。"""
        import datetime

        for r in _dalian_pois():
            d = (r.get("source_date") or "").strip()
            if not d:
                continue
            datetime.date.fromisoformat(d)          # 格式错会直接抛异常

    def test_seed_points_are_marked_unverified(self):
        """seed 点必须被 DTO 判成"未核实"——否则前端会把近似值画成实心点。"""
        from service.dto import _verified

        for r in _dalian_pois():
            if r.get("source") == "seed":
                self.assertFalse(_verified(r["source"], r.get("source_date") or ""),
                                 "%s 是手填坐标，不该被当成已核实" % r["poi_id"])


class TestAnchors(unittest.TestCase):
    def test_anchor_ids_exist_in_pois(self):
        path = ROOT / "data" / "cities" / "dalian" / "coord_anchors.csv"
        self.assertTrue(path.exists(), "锚点表丢了？tools/fix_seed_coords.py 依赖它")
        ids = {r["poi_id"] for r in _dalian_pois()}
        # 约会模式有独立点位表（DL2xx），锚点表两者共用
        date_csv = ROOT / "data" / "cities" / "dalian" / "pois_date.csv"
        if date_csv.exists():
            with date_csv.open(encoding="utf-8-sig", newline="") as f:
                ids |= {r["poi_id"] for r in csv.DictReader(f)}
        with path.open(encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                self.assertIn(r["poi_id"], ids,
                              "锚点里的 %s 在 pois.csv 里不存在（写错 id 会静默失效）"
                              % r["poi_id"])
                # 锚点必须是 WGS-84，且落在校区附近，别把 GCJ-02 填进来
                lat, lon = float(r["lat_wgs84"]), float(r["lon_wgs84"])
                self.assertTrue(38.80 < lat < 38.95, "锚点 %s 纬度不像大连" % r["poi_id"])
                self.assertTrue(121.45 < lon < 121.62, "锚点 %s 经度不像大连" % r["poi_id"])

    def test_anchors_have_provenance(self):
        """每个锚点都要写清来源与日期，否则等于"我说的"。"""
        path = ROOT / "data" / "cities" / "dalian" / "coord_anchors.csv"
        with path.open(encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                self.assertIn(r["source"], ("osm", "amap", "survey"))
                self.assertRegex(r["source_date"], r"^\d{4}-\d{2}-\d{2}$")


class TestPickerPage(unittest.TestCase):
    """点选工具页面必须存在，且在数据变了之后被重新生成。

    docs/16 写着"打开 design/coord-picker.html"，但那个文件其实从来没进仓库 ——
    结果是剩下那批点一直没人修。所以这里把"页面存在 + 内嵌清单是最新的"钉成红线。
    """

    def _seed_count(self) -> int:
        n = 0
        for fname in ("pois.csv", "pois_date.csv"):
            p = ROOT / "data" / "cities" / "dalian" / fname
            if not p.exists():
                continue
            with p.open(encoding="utf-8-sig", newline="") as f:
                n += sum(1 for r in csv.DictReader(f) if (r.get("source") or "") == "seed")
        return n

    def test_page_exists(self):
        self.assertTrue((ROOT / "web" / "coord-picker.html").exists(),
                        "点选页面丢了：跑 tools/make_coord_picker.py 生成")

    def test_page_is_up_to_date(self):
        import re
        from json import loads

        html = (ROOT / "web" / "coord-picker.html").read_text(encoding="utf-8")
        m = re.search(r"const POINTS = (\[.*?\]);", html, re.S)
        self.assertIsNotNone(m, "页面结构变了，取不到内嵌点位")
        embedded = loads(m.group(1))
        self.assertEqual(len(embedded), self._seed_count(),
                         "待核实点数与页面内嵌清单不一致：跑 tools/make_coord_picker.py 重新生成")


if __name__ == "__main__":
    unittest.main()
