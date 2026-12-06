# @author: 甲
# @since: 2026-11-07
"""v3.0 / A5：解说个性化的三种口吻 + 三档长度。

最重要的一条：**默认（neutral + normal）必须与 1.0 逐字一致** ——
个性化是加分项，不能把既有解说文案改坏。
"""

from __future__ import annotations

import unittest

from api.routes import dispatch
from engine.config import load_scenario
from engine.models import PlanRequest
from engine.planner import plan
from llm.narrate import apply_style, narrate, rule_narrative

BASE = {
    "summary": "1 天 3 站，总花费 12 元，满意度 0.80、可行性 1.00，总分 0.8100。",
    "days": [{"day": 1, "theme": "图书馆 · 食堂",
              "note": "09:00 出发，12:00 收尾，共 3 站，停留 200 分钟。"}],
    "items": {"DL003": "建议停留 120 分钟，免费。"},
}


class TestApplyStyle(unittest.TestCase):
    def test_default_is_identical(self):
        self.assertIs(apply_style(BASE), BASE)
        self.assertIs(apply_style(BASE, "neutral", "normal"), BASE)

    def test_unknown_values_fall_back(self):
        self.assertIs(apply_style(BASE, "火星口吻", "超长"), BASE)

    def test_three_tones(self):
        golden = {
            "neutral": ("", ""),
            "freshman": ("同学", "玩得开心"),
            "parent": ("您好", "供您参考"),
        }
        for tone, (pre, suf) in golden.items():
            with self.subTest(tone=tone):
                out = apply_style(BASE, tone, "normal")
                summary = out["summary"]
                if tone == "neutral":
                    self.assertEqual(summary, BASE["summary"])
                else:
                    self.assertIn(pre, summary)
                    self.assertIn(suf, summary)
                    self.assertIn(BASE["summary"], summary)
                    self.assertEqual(out["style"]["tone"], tone)

    def test_length_short_and_detailed(self):
        short = apply_style(BASE, "neutral", "short")["summary"]
        detailed = apply_style(BASE, "neutral", "detailed")["summary"]
        self.assertLess(len(short), len(BASE["summary"]))
        self.assertGreater(len(detailed), len(BASE["summary"]))
        self.assertIn("09:00 出发", detailed)

    def test_day_note_prefix(self):
        out = apply_style(BASE, "parent", "normal")
        self.assertTrue(out["days"][0]["note"].startswith("当日安排："))
        # 不能把 items 弄丢（tips 还要靠它）
        self.assertEqual(out["items"], BASE["items"])


class TestNarrativeIntegration(unittest.TestCase):
    def setUp(self):
        self.resp = plan(PlanRequest(days=1, top_n=3,
                                     raw_query="上午去图书馆自习，中午食堂吃饭"),
                         scenario="daily", strategy="stub")

    def test_default_scenario_config_is_neutral(self):
        cfg = load_scenario("daily")
        self.assertEqual(cfg.narrative.get("tone"), "neutral")
        self.assertEqual(cfg.narrative.get("length"), "normal")

    def test_narrate_writes_style_to_meta(self):
        r = narrate(self.resp, use_llm=False, tone="freshman", length="short")
        self.assertEqual(r.meta["narrative"]["style"],
                         {"tone": "freshman", "length": "short"})
        self.assertIn("同学", r.meta["narrative"]["summary"])

    def test_default_narrate_has_no_style_key(self):
        r = narrate(self.resp, use_llm=False)
        self.assertNotIn("style", r.meta["narrative"])
        self.assertEqual(r.meta["narrative"]["summary"],
                         rule_narrative(r)["summary"])

    def test_api_tone_override(self):
        body = {"query": "去图书馆自习，中午食堂吃饭", "scenario": "daily",
                "strategy": "stub", "no_llm": True, "narrate": True,
                "tone": "parent", "length": "detailed"}
        st, p = dispatch("POST", "/api/plan", {}, body)
        self.assertEqual(st, 200)
        n = p["plan"]["meta"]["narrative"]
        self.assertIn("您好", n["summary"])
        self.assertEqual(n["style"]["tone"], "parent")
        self.assertEqual(n["style"]["length"], "detailed")

    def test_api_default_unchanged(self):
        body = {"query": "去图书馆自习，中午食堂吃饭", "scenario": "daily",
                "strategy": "stub", "no_llm": True, "narrate": True}
        _, p = dispatch("POST", "/api/plan", {}, body)
        n = p["plan"]["meta"]["narrative"]
        self.assertNotIn("您好", n["summary"])
        self.assertNotIn("同学", n["summary"])
        self.assertNotIn("style", n)

    def test_detailed_plus_narrate_keeps_style(self):
        """enhance_plan 走 deepcopy 并行，风格标记不能在那条路上丢。"""
        body = {"query": "去图书馆自习", "scenario": "daily", "strategy": "stub",
                "no_llm": True, "narrate": True, "detailed": True,
                "tone": "freshman"}
        st, p = dispatch("POST", "/api/plan", {}, body)
        self.assertEqual(st, 200)
        self.assertIn("同学", p["plan"]["meta"]["narrative"]["summary"])


if __name__ == "__main__":
    unittest.main()
