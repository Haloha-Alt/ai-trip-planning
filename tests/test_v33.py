# @author: 助手
"""v3.3 的两处对话解析修复（都是实测出来的，不是"顺手重构"）。

1. **专有解析优先，通用解析不许顶掉它**
   "下午大概两点出发…18:05 到 20:25 的电影…十一点前回学校" 这句话，
   约会分支已经从 `query_overrides` 拿到 14:00，通用解析器却把句子里第一个
   时刻（18:05 的电影）当出发时间写回去 → 一下午全丢、必去点报 MUST_VISIT_MISS。
2. **同一场电影的"开场/散场"不能算两个锚点**
   模型看到「18:05 到 20:25」会把两个时刻都输出成"电影时间"，
   合并后同一家影院排两遍 → DUPLICATE、总价从 158 涨到 197。
"""

from __future__ import annotations

import unittest

from service import agent

GOLDEN = ("下午大概两点出发，先去雕塑公园逛逛，拍拍照，然后找个地方吃饭，"
          "去看 18:05 到 20:25 的电影，最后十一点之前赶回学校")


class TestAnchorMerge(unittest.TestCase):
    def test_end_time_is_not_a_second_anchor(self):
        base = [{"poi": "西安路万达影城", "time": "18:05", "duration_min": 140}]
        new = [{"poi": "西安路万达影城", "time": "20:25", "label": "电影开场"}]
        out = agent._merge_anchors(base, new)
        self.assertEqual(len(out), 1, "20:25 是散场时刻（18:05+140′），不该再成一个锚点")
        self.assertEqual(out[0]["time"], "18:05")

    def test_same_poi_same_time_dedupes(self):
        base = [{"poi": "西安路万达影城", "time": "18:05"}]
        new = [{"poi": "西安路万达影城", "time": "18:05"}]
        self.assertEqual(len(agent._merge_anchors(base, new)), 1)

    def test_other_poi_or_other_time_kept(self):
        base = [{"poi": "西安路万达影城", "time": "18:05", "duration_min": 140}]
        new = [{"poi": "CGV影城", "time": "20:25"},
               {"poi": "西安路万达影城", "time": "21:30"}]
        self.assertEqual(len(agent._merge_anchors(base, new)), 3, "不同点位/不同场次都要保留")

    def test_merge_uses_anchor_rule(self):
        out = agent._merge({"anchors": [{"poi": "西安路万达影城", "time": "18:05", "duration_min": 140}]},
                           {"anchors": [{"poi": "西安路万达影城", "time": "20:25"}]})
        self.assertEqual(len(out["anchors"]), 1)


class TestNormalizeAnchors(unittest.TestCase):
    """顺序无关的去重：模型可能先给散场、后给开场。"""

    def test_reversed_order_still_dedupes(self):
        anchors = [{"poi": "西安路万达影城", "time": "20:25"},
                   {"poi": "西安路万达影城", "time": "18:05", "duration_min": 140}]
        out = agent._normalize_anchor_list(anchors)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["time"], "18:05", "要保留开场那条，片长才不丢")

    def test_two_real_showtimes_kept(self):
        anchors = [{"poi": "西安路万达影城", "time": "18:05", "duration_min": 120},
                   {"poi": "西安路万达影城", "time": "21:30", "duration_min": 120}]
        self.assertEqual(len(agent._normalize_anchor_list(anchors)), 2, "真的两场电影要保留")

    def test_different_poi_kept(self):
        anchors = [{"poi": "西安路万达影城", "time": "18:05", "duration_min": 140},
                   {"poi": "CGV影城", "time": "20:25"}]
        self.assertEqual(len(agent._normalize_anchor_list(anchors)), 2)

    def test_same_label_no_duration_keeps_earliest(self):
        """开场 + 散场两条都没有片长时，也只留开场。"""
        anchors = [{"poi": "西安路万达影城", "time": "20:25", "label": "电影开场"},
                   {"poi": "西安路万达影城", "time": "18:05", "label": "电影开场"}]
        out = agent._normalize_anchor_list(anchors)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["time"], "18:05")


class TestModelMovieKeys(unittest.TestCase):
    """模型把「18:05 到 20:25」拆成两个键时，散场那个不该变成锚点。"""

    def test_end_key_ignored(self):
        raw = {"movie_time": "18:05", "movie_end": "20:25", "电影结束时间": "20:25"}
        out = agent._normalize_raw(raw, city="dalian", scenario="date")
        self.assertEqual(len(out.get("anchors") or []), 1)
        self.assertEqual(out["anchors"][0]["time"], "18:05")

    def test_two_showtimes_collapse_to_earliest(self):
        raw = {"movie_time": "18:05", "film_time": "21:30"}
        out = agent._normalize_raw(raw, city="dalian", scenario="date")
        self.assertEqual(len(out.get("anchors") or []), 1, "同一家影院的相邻时刻只留最早一场")


class TestStartTimePriority(unittest.TestCase):
    def test_overrides_start_time_survives_generic_parse(self):
        out = agent._rule_turn(GOLDEN, {}, city="dalian", scenario="date")
        self.assertEqual(out["slots"].get("start_time"), "14:00",
                         "「下午大概两点出发」必须是 14:00，不能被 18:05 的电影顶掉")
        self.assertEqual(out["slots"].get("end_time"), "23:00")

    def test_end_to_end_keeps_must_visit(self):
        res = agent.chat(GOLDEN, city="dalian", scenario="", use_llm=False)
        plan = res.get("plan") or {}
        self.assertTrue(plan, "这句话信息够，必须直接给行程")
        req = plan.get("request") or {}
        self.assertEqual(req.get("start_time"), "14:00")
        names = [it["name"] for d in plan.get("days") or [] for it in d.get("items") or []]
        self.assertIn("大连雕塑公园", names, "点名要去的地方必须排进去")
        self.assertFalse(any("MUST_VISIT_MISS" in w for w in plan.get("warnings") or []),
                         "排进去了就不该再报警")
        anchors = [it["name"] for d in plan.get("days") or [] for it in d.get("items") or []
                   if "影城" in it["name"]]
        self.assertEqual(len(anchors), 1, "同一场电影只能出现一次")


if __name__ == "__main__":
    unittest.main()
