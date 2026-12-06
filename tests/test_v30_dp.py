# @author: 甲
# @since: 2026-11-07
"""v3.0 / B4：Held-Karp 精确解的可证明性测试。

核心口径：**≤8 站时 DP 的目标值与穷举全排列的最优值逐位一致**。
这是 2-opt 说不出来的那句话（它只保证局部不能更好）。
超过 cap 自动退回 2-opt 并在 meta 里如实标注，不冒充精确解。
"""

from __future__ import annotations

import itertools
import unittest
from unittest import mock

from engine.config import load_scenario
from engine.models import POI, PlanRequest
from engine.planner import plan
from engine import strategies as S


def _pois(n: int) -> list[POI]:
    """坐标刻意取无对称性的散点，避免"多条路径同分"掩盖顺序错误。"""
    latlon = [
        (38.8711, 121.5302), (38.8763, 121.5417), (38.8827, 121.5231),
        (38.8654, 121.5489), (38.8901, 121.5364), (38.8582, 121.5173),
        (38.8934, 121.5522), (38.8698, 121.5098), (38.8972, 121.5288),
        (38.8531, 121.5441),
    ]
    out = []
    for i in range(n):
        la, lo = latlon[i % len(latlon)]
        out.append(POI(poi_id="T%02d" % i, name="测试点%d" % i,
                       category="测试", lat=la, lon=lo, stay_min=30))
    return out


def _brute_min(nodes: list[POI], req: PlanRequest, cfg,
               start: POI | None) -> tuple[float, tuple[str, ...]]:
    best: tuple[float, tuple[str, ...]] | None = None
    for perm in itertools.permutations(nodes):
        c = S._path_cost(list(perm), req, cfg, start)
        key = (round(c, 9), tuple(p.poi_id for p in perm))
        if best is None or key < best:
            best = key
    return best  # type: ignore[return-value]


class TestHeldKarp(unittest.TestCase):
    def setUp(self):
        self.cfg = load_scenario("daily")
        self.req = PlanRequest()

    def test_matches_bruteforce_2_to_8_stops(self):
        """n=2..8 全部与穷举最优值一致（覆盖 DP 的每一档状态数）。"""
        origin = POI(poi_id="ORG", name="起点", category="测试",
                     lat=38.8600, lon=121.5200)
        for n in range(2, 9):
            with self.subTest(n=n):
                nodes = _pois(n)
                order, cost = S._held_karp(nodes, self.req, self.cfg, start=origin)
                brute_cost, brute_order = _brute_min(nodes, self.req, self.cfg, origin)
                self.assertAlmostEqual(cost, brute_cost, places=6)
                self.assertAlmostEqual(
                    S._path_cost(order, self.req, self.cfg, origin),
                    brute_cost, places=6)
                # v1.6.10：交通方式按距离自适应后，若干对点之间出现**等值**路径
                # （同一段距离走公交 + 等车时间恰好相同），最优解不再唯一。
                # 此时只要求"代价最优 + 覆盖同一组点"，不强求排列逐位一致。
                self.assertEqual(set(p.poi_id for p in order),
                                 set(p.poi_id for p in nodes))

    def test_no_origin_and_single_stop(self):
        self.assertEqual(S._held_karp([], self.req, self.cfg)[1], 0.0)
        one = _pois(1)
        order, cost = S._held_karp(one, self.req, self.cfg)
        self.assertEqual([p.poi_id for p in order], ["T00"])
        self.assertEqual(cost, 0.0)          # 首段按 0 计，与 two_opt 同口径

    def test_deterministic_across_shuffles(self):
        """输入顺序被打乱，结果仍逐位一致（v1.0 demo 对不上的坑）。"""
        nodes = _pois(7)
        ref = [p.poi_id for p in S._held_karp(nodes, self.req, self.cfg)[0]]
        for shift in (1, 3, 5):
            shuffled = nodes[shift:] + nodes[:shift]
            got = [p.poi_id for p in S._held_karp(shuffled, self.req, self.cfg)[0]]
            self.assertEqual(got, ref)


class TestDpStrategy(unittest.TestCase):
    def setUp(self):
        self.req = PlanRequest(days=1, start_time="09:00", end_time="18:00",
                               daily_budget=100, top_n=5,
                               raw_query="去图书馆自习，中午食堂吃饭")

    def test_registered_and_runs(self):
        self.assertIn("dp", S.available())
        resp = plan(self.req, scenario="daily", strategy="dp")
        self.assertIsNotNone(resp.days)
        self.assertEqual(resp.strategy, "dp")
        self.assertTrue(resp.days[0].items)

    def test_meta_reports_exactness(self):
        resp = plan(self.req, scenario="daily", strategy="dp")
        dp = resp.meta.get("dp") or {}
        self.assertEqual(dp.get("cap"), S.DP_EXACT_CAP)
        self.assertTrue(dp.get("exact_days", 0) >= 1)
        self.assertEqual(dp.get("fallback_days"), 0)

    def test_not_worse_than_greedy_and_two_opt(self):
        """同一候选集下，DP 的总在途不应高于两个启发式（可证明上界）。"""
        costs = {}
        for name in ("greedy", "two_opt", "dp"):
            r = plan(self.req, scenario="daily", strategy=name)
            costs[name] = sum(d.total_travel_min for d in r.days)
        self.assertLessEqual(costs["dp"], costs["greedy"] + 1e-6)
        self.assertLessEqual(costs["dp"], costs["two_opt"] + 1e-6)

    def test_deterministic(self):
        a = plan(self.req, scenario="daily", strategy="dp")
        b = plan(self.req, scenario="daily", strategy="dp")
        seq = lambda r: [(it.poi_id, it.arrive, it.leave) for d in r.days for it in d.items]
        self.assertEqual(seq(a), seq(b))

    def test_cap_fallback_is_honest(self):
        """把 cap 压到 2 时，4 站行程必须标 fallback，不能假装精确。"""
        with mock.patch.object(S, "DP_EXACT_CAP", 2):
            resp = plan(self.req, scenario="daily", strategy="dp")
        self.assertTrue(resp.meta["dp"]["fallback_days"] >= 1)
        self.assertEqual(resp.meta["dp"]["exact_days"], 0)

    def test_empty_request_never_crashes(self):
        resp = plan(PlanRequest(), scenario="daily", strategy="dp")
        self.assertIsNotNone(resp.days)
        self.assertIn("dp", resp.meta)


if __name__ == "__main__":
    unittest.main()
