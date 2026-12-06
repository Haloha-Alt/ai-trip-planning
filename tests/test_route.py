# @author: 助手
# @since: 2026-11-30
"""v4.8 真实耗时校准：只给差异、不改时刻表；没 Key / 没网如实说不可用。

单测全部 mock 掉高德，不联网；网络行为由人工/集成验证。
"""

import unittest
from unittest import mock

from api.routes import dispatch
from service import route


def _plan():
    return {"city": "dalian", "scenario": "daily", "days": [{
        "day_index": 1, "total_travel_min": 22, "items": [
            {"seq": 1, "name": "A", "lat": 38.88, "lon": 121.52,
             "transport": {"mode": "start", "minutes": 0}},
            {"seq": 2, "name": "B", "lat": 38.881, "lon": 121.521,
             "transport": {"mode": "walk", "minutes": 10}},
            {"seq": 3, "name": "C", "lat": 38.882, "lon": 121.522,
             "transport": {"mode": "walk", "minutes": 12}},
        ]}]}


class TestCalibrate(unittest.TestCase):
    def test_unavailable_without_key(self):
        with mock.patch.object(route.amap, "available", return_value=False):
            out = route.calibrate(_plan())
        self.assertFalse(out["available"])
        self.assertEqual(out["legs"], [])
        self.assertIn("MAP_API_KEY", out["reason"])

    def test_legs_and_totals(self):
        fake = {"minutes": 15.0, "distance_km": 1.2, "source": "amap", "cached": False}
        with mock.patch.object(route.amap, "available", return_value=True), \
             mock.patch.object(route.amap, "route", return_value=fake) as m:
            out = route.calibrate(_plan())
        self.assertTrue(out["available"])
        self.assertEqual(len(out["legs"]), 2)
        self.assertEqual(m.call_count, 2)
        self.assertEqual(out["totals"]["estimated"], 22.0)
        self.assertEqual(out["totals"]["real"], 30.0)
        self.assertEqual(out["totals"]["diff"], 8.0)
        self.assertEqual(out["legs"][0]["real"], 15.0)

    def test_missing_coords_are_skipped(self):
        p = _plan()
        del p["days"][0]["items"][2]["lat"]
        with mock.patch.object(route.amap, "available", return_value=True), \
             mock.patch.object(route.amap, "route", return_value={"minutes": 1}):
            out = route.calibrate(p)
        self.assertEqual(out["skipped"], 1)

    def test_no_route_is_counted_not_faked(self):
        with mock.patch.object(route.amap, "available", return_value=True), \
             mock.patch.object(route.amap, "route", return_value=None):
            out = route.calibrate(_plan())
        self.assertEqual(out["legs"], [])
        self.assertEqual(out["no_route"], 2)

    def test_unknown_mode_falls_back_to_walk(self):
        with mock.patch.object(route.amap, "available", return_value=False):
            out = route.calibrate(_plan(), mode="teleport")
        self.assertEqual(out["mode"], "walk")


class TestRuntimeEdges(unittest.TestCase):
    def test_override_only_inside_context(self):
        from data import loader
        from engine.models import TravelEdge

        e = TravelEdge(from_id="A", to_id="B", mode="walk", minutes=66, distance_km=2)
        with loader.runtime_edges([e]):
            got = loader.get_matrix_edge("A", "B", None, "", "walk")
            self.assertIsNotNone(got)
            self.assertEqual(got.minutes, 66)
        self.assertIsNone(loader.get_matrix_edge("A", "B", None, "", "walk"),
                          "退出 with 后实测边必须清空")

    def test_edges_from_skips_missing_ids(self):
        calib = {"legs": [
            {"from_id": "A", "to_id": "B", "real": 12.5, "distance_km": 1.0},
            {"from_id": "", "to_id": "C", "real": 9, "distance_km": 1.0},
        ]}
        edges = route.edges_from(calib, "walk")
        self.assertEqual(len(edges), 1)
        self.assertEqual(edges[0].minutes, 12.5)


class TestRouteReplan(unittest.TestCase):
    def test_replan_applies_real_minutes(self):
        from engine.models import PlanRequest
        from engine.planner import plan as do_plan
        from service.dto import to_api_dict

        resp = do_plan(PlanRequest(city="dalian", start_time="09:00", end_time="17:00",
                                   top_n=2, date="2026-12-15"),
                       scenario="daily", strategy="greedy")
        plan_dict = to_api_dict(resp)
        items = [it for d in plan_dict["days"] for it in d["items"]]
        self.assertGreaterEqual(len(items), 2)
        calib = {"available": True, "mode": "walk", "legs": [{
            "from_id": items[0]["poi_id"], "to_id": items[1]["poi_id"],
            "real": 77.0, "estimated": 5.0, "distance_km": 2.0}]}
        status, body = dispatch("POST", "/api/route/replan", {},
                                {"plan": plan_dict, "mode": "walk",
                                 "calibration": calib})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"], body)
        self.assertEqual(body["replan"]["edges"], 1)
        self.assertGreaterEqual(body["replan"]["after_minutes"], 77.0)

    def test_replan_requires_request(self):
        status, body = dispatch("POST", "/api/route/replan", {}, {"plan": {"days": []}})
        self.assertEqual(status, 400)


class TestRouteApi(unittest.TestCase):
    def test_requires_plan(self):
        status, body = dispatch("POST", "/api/route", {}, {})
        self.assertEqual(status, 400)
        self.assertFalse(body["ok"])

    def test_returns_calibration(self):
        fake = {"minutes": 8.0, "distance_km": 0.6, "source": "amap", "cached": True}
        with mock.patch.object(route.amap, "available", return_value=True), \
             mock.patch.object(route.amap, "route", return_value=fake):
            status, body = dispatch("POST", "/api/route", {}, {"plan": _plan()})
        self.assertEqual(status, 200)
        self.assertTrue(body["available"])
        self.assertEqual(body["totals"]["real"], 16.0)


if __name__ == "__main__":
    unittest.main()
