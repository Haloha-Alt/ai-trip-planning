# @author: 甲
# @since: 2026-11-07
"""v3.0 / B3：第二座城市不再是"只有景点、零路网"的摆设。

验收口径（docs/07 B3）：POI ≥30、矩阵边 ≥80、选北京时
meta.data.matrix_edges > 0；并且**不许借用大连的矩阵**。
"""

from __future__ import annotations

import unittest

from data.cities import city_info, resolve_city
from data.loader import load_matrix, load_pois
from engine.config import load_scenario
from engine.models import PlanRequest
from engine.planner import plan


class TestBeijingDataPack(unittest.TestCase):
    def setUp(self):
        self.cfg = load_scenario("daily")

    def test_poi_count_and_daily_life_coverage(self):
        pois = load_pois(self.cfg, "beijing")
        self.assertGreaterEqual(len(pois), 30)
        names = "".join(p.name or "" for p in pois)
        cats = {p.category or "" for p in pois}
        # 不再全是景点：要有交通/自习/购物/图书馆这类日常点位
        for word in ("地铁站", "图书馆", "超市"):
            self.assertIn(word, names)
        self.assertIn("教学楼", cats)
        self.assertTrue(all(p.city == "beijing" for p in pois))

    def test_real_matrix_edges(self):
        edges = load_matrix(self.cfg, "beijing")
        self.assertGreaterEqual(len(edges), 80)
        self.assertTrue(all(e.mode == "walk" for e in edges))
        self.assertTrue(all(e.minutes > 0 for e in edges))
        # 2026-11-10 起北京有第二套点位（约会包 BJD*），与 daily 共用一个矩阵
        # 文件——边的归属口径扩成"属于北京自己的任一点位集"。
        date_cfg = load_scenario("date")
        ids = ({p.poi_id for p in load_pois(self.cfg, "beijing")}
               | {p.poi_id for p in load_pois(date_cfg, "beijing")})
        self.assertTrue(all(e.from_id in ids and e.to_id in ids for e in edges))

    def test_no_cross_city_borrow(self):
        """北京用自己的边，大连的 DL* 边一条都不能混进来。"""
        edges = load_matrix(self.cfg, "beijing")
        self.assertFalse(any(e.from_id.startswith("DL") or e.to_id.startswith("DL")
                             for e in edges))

    def test_meta_reports_real_source(self):
        resp = plan(PlanRequest(city="beijing", top_n=4, daily_budget=300),
                    scenario="daily", strategy="greedy")
        data = resp.meta.get("data") or {}
        self.assertGreater(data.get("matrix_edges", 0), 0)
        self.assertEqual(data.get("matrix_source"), "amap")
        placed = [(it.poi_id, it.name) for d in resp.days for it in d.items]
        self.assertTrue(placed)
        self.assertTrue(all(str(pid).startswith("BJ") for pid, _ in placed))

    def test_alias_still_resolves(self):
        self.assertEqual(resolve_city("北京市"), "beijing")
        self.assertEqual(resolve_city("我想去北京逛一天"), "beijing")
        self.assertEqual(city_info("bj").matrix_source, "amap")

    def test_dalian_unchanged(self):
        """补北京不能动大连的黄金数据与 145 条实测边。"""
        dalian = load_matrix(self.cfg, "dalian")
        self.assertGreaterEqual(len(dalian), 100)
        self.assertTrue(all(not e.from_id.startswith("BJ") for e in dalian))


if __name__ == "__main__":
    unittest.main()
