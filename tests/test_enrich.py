# @author: 助手
# @since: 2026-11-30
"""v4.7 二段式加载：/api/enrich 只补 meta，不动首屏已经排好的行程。

为什么值得单测
--------------
用户反馈"点生成后十几秒没反应"。修法是把"排路线"和"模型解说"拆成两次：
首屏 1.5 秒出规则骨架，再单独补解说/详细行程。这个端点必须满足三条：
1. 只接受 `/api/plan` 返回的 `plan.request`，不重新解析（否则又慢又可能排得不一样）；
2. 只回 meta 子集，绝不回 plan —— 站点与时刻必须与首屏那份一致；
3. 没开模型时也要能补出规则版详细行程（离线/没 Key 时页面不空）。

跑法：python -m unittest tests.test_enrich -v
"""

import unittest

from api.routes import dispatch


def _base_plan_body(**over):
    body = {
        "query": "上午图书馆自习，中午食堂吃饭",
        "scenario": "daily",
        "strategy": "greedy",
        "narrate": False,
        "detailed": False,
        "overrides": {"city": "dalian", "top_n": 3},
    }
    body.update(over)
    return body


class TestEnrich(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        status, body = dispatch("POST", "/api/plan", {}, _base_plan_body())
        assert status == 200 and body["ok"], body
        cls.request = body["plan"]["request"]

    def _enrich(self, **over):
        payload = {"request": self.request, "scenario": "daily",
                   "strategy": "greedy", "narrate": True, "detailed": True}
        payload.update(over)
        return dispatch("POST", "/api/enrich", {}, payload)

    def test_requires_request(self):
        status, body = dispatch("POST", "/api/enrich", {}, {"narrate": True})
        self.assertEqual(status, 400)
        self.assertFalse(body["ok"])

    def test_returns_meta_only_not_plan(self):
        status, body = self._enrich(no_llm=True)
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertNotIn("plan", body, "增强接口不许再回一份行程")
        self.assertIn("meta", body)
        self.assertIn("detailed_itinerary", body["meta"],
                      "规则版也要有详细行程（没 Key / 断网时页面不能空）")

    def test_detail_steps_carry_place_and_time(self):
        _status, body = self._enrich(no_llm=True)
        detail = body["meta"]["detailed_itinerary"]
        self.assertTrue(detail.get("steps"), "详细行程应有逐站步骤")
        for s in detail["steps"]:
            self.assertTrue(s.get("name"), s)
            self.assertTrue(s.get("arrive"), s)
            self.assertTrue(s.get("what_to_see") or s.get("how_to_walk"), s)

    def test_flags_off_returns_empty_meta(self):
        status, body = self._enrich(no_llm=True, narrate=False, detailed=False)
        self.assertEqual(status, 200)
        self.assertEqual(body["meta"], {})


if __name__ == "__main__":
    unittest.main()
