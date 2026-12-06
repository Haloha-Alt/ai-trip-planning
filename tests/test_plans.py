# @author: 甲
# @reviewer: 乙
# @since: 2026-12-04
"""三方案并排（/api/plans）的接口测试。

跑法：
    .venv\\Scripts\\python.exe -m unittest tests.test_plans -v
"""

import unittest

from api.routes import ROUTES, dispatch


BASE = {
    "query": "中午食堂吃饭，下午去体育馆打球，晚上喝咖啡",
    "overrides": {"city": "dalian", "top_n": 4},
    "scenario": "daily",
    "strategy": "greedy",
    "no_llm": True,
}


class TestPlans(unittest.TestCase):
    def test_route_registered(self):
        paths = [(m, p) for m, p, _ in ROUTES]
        self.assertIn(("POST", "/api/plans"), paths)

    def test_three_profiles_and_same_request(self):
        status, body = dispatch("POST", "/api/plans", {}, dict(BASE))
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        plans = body["plans"]
        self.assertEqual([p["profile"] for p in plans], ["save", "fast", "comfort"])
        self.assertEqual([p["label"] for p in plans], ["省钱版", "省时版", "舒服版"])
        # 三份结果必须来自同一个请求：除了 profile，其余字段一致
        for p in plans:
            self.assertEqual(p["plan"]["request"]["profile"], p["profile"])
            self.assertEqual(p["plan"]["request"]["city"], "dalian")
            self.assertEqual(p["plan"]["request"]["top_n"], 4)

    def test_each_plan_has_days_map_and_digest(self):
        status, body = dispatch("POST", "/api/plans", {}, dict(BASE))
        self.assertEqual(status, 200)
        for p in body["plans"]:
            self.assertGreaterEqual(len(p["plan"]["days"]), 1)
            self.assertIsInstance(p["map"], list)
            self.assertEqual(len(p["map"]), len(p["plan"]["days"][0]["items"]))
            d = p["digest"]
            for key in ("stations", "cost", "travel_min", "stay_min"):
                self.assertIn(key, d)
            self.assertEqual(len(d["stations"]), len(p["plan"]["days"][0]["items"]))

    def test_structured_request_also_works(self):
        status, body = dispatch("POST", "/api/plans", {}, {
            "request": {"city": "dalian", "top_n": 2, "interests": ["食堂"]},
            "scenario": "daily", "strategy": "greedy", "no_llm": True,
        })
        self.assertEqual(status, 200)
        self.assertEqual(len(body["plans"]), 3)
        self.assertEqual(body["request"]["city"], "dalian")

    def test_scenario_without_presets_is_400_not_500(self):
        status, body = dispatch("POST", "/api/plans", {}, {
            "query": "随便", "scenario": "demo", "no_llm": True,
        })
        self.assertEqual(status, 400)
        self.assertFalse(body["ok"])
        self.assertIn("三种排法", body["error"])

    def test_date_scenario_is_rejected(self):
        """约会模式走锚点，不能当成 daily 排成三份"假约会方案"。"""
        status, body = dispatch("POST", "/api/plans", {}, {
            "query": "看电影然后吃饭", "scenario": "date",
            "strategy": "date", "no_llm": True,
        })
        self.assertEqual(status, 400)
        self.assertIn("专用接口", body["error"])

    def test_life_scenario_is_rejected(self):
        """生活模式走自己的数据包，不能套三档权重。"""
        status, body = dispatch("POST", "/api/plans", {}, {
            "query": "想吃点好的", "scenario": "food", "no_llm": True,
        })
        self.assertEqual(status, 400)
        self.assertIn("专用接口", body["error"])

    def test_visit_is_supported(self):
        status, body = dispatch("POST", "/api/plans", {}, {
            "query": "从西门进，看校史馆和图书馆", "scenario": "visit",
            "overrides": {"city": "dalian", "top_n": 3}, "no_llm": True,
        })
        self.assertEqual(status, 200)
        self.assertEqual(len(body["plans"]), 3)

    def test_profiles_can_be_filtered(self):
        body_in = dict(BASE, profiles=["save", "comfort"])
        status, body = dispatch("POST", "/api/plans", {}, body_in)
        self.assertEqual(status, 200)
        self.assertEqual([p["profile"] for p in body["plans"]], ["save", "comfort"])


if __name__ == "__main__":
    unittest.main()
