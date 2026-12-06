# @author: 助手
"""v1.6.11：用一句真实需求倒逼工作方式。

原始提示词（用户真实对话里的那一句）：

    下午大概两点出发，先去雕塑公园逛逛，拍拍照啥的，然后找个地方吃饭，
    可以去万达广场也可以找别的地方，然后去看18：05到20：25的电影，
    最后十一点之前赶回学校，中间可以安排一些其他活动。

这句话里有四个"当时的系统做不到"：
1. **出发时刻**："两点出发"是中文数字，且中间夹了"大概"；
2. **顺序**："先去雕塑公园"要求它是第一站（锚点模式下 must_visit 会被忽略）；
3. **片长**："18:05 到 20:25"是 140 分钟，不是数据里的默认 120；
4. **返程**："十一点之前赶回学校"是一段路，不是"最后一站是学校"。
"""

from __future__ import annotations

import unittest

from api.routes import dispatch
from engine.config import load_scenario
from engine.models import PlanRequest
from service.date_mode import query_overrides
from service.usecases import plan_from_request

PROMPT = ("下午大概两点出发，先去雕塑公园逛逛，拍拍照啥的，然后找个地方吃饭，"
          "可以去万达广场也可以找别的地方，然后去看18：05到20：25的电影，"
          "最后十一点之前赶回学校，中间可以安排一些其他活动。")


def _plan(prompt: str = PROMPT, **body_extra):
    body = {"query": prompt, "scenario": "date", "no_llm": True, "city": "dalian"}
    body.update(body_extra)
    status, payload = dispatch("POST", "/api/date/brief", {}, body)
    assert status == 200 and payload.get("ok"), payload
    return payload["plan"]


class TestPromptParse(unittest.TestCase):
    def setUp(self):
        self.q = query_overrides(PROMPT, city="dalian")

    def test_departure_time(self):
        self.assertEqual(self.q["start_time"], "14:00", "「两点出发」没认出来：%s" % self.q)

    def test_return_deadline(self):
        self.assertEqual(self.q["return_by"], "23:00", "「十一点之前」没认成 23:00：%s" % self.q)
        self.assertTrue(self.q["return_requested"])

    def test_movie_window_and_duration(self):
        self.assertEqual(self.q["movie_time"], "18:05")
        self.assertEqual(self.q["movie_duration"], 140, "片长应按 18:05–20:25 算成 140")

    def test_first_stop_keeps_text_order(self):
        self.assertTrue(self.q["must_visit"], "点名的地点一个都没认出来")
        self.assertIn("雕塑公园", self.q["must_visit"][0],
                      "「先去」的顺序丢了：%s" % self.q["must_visit"])


class TestPromptPlan(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan = _plan()
        cls.items = cls.plan["days"][0]["items"]
        cls.by_name = {i["name"]: i for i in cls.items}

    def test_window_follows_prompt(self):
        req = self.plan["request"]
        self.assertEqual(req["start_time"], "14:00")
        self.assertEqual(req["end_time"], "23:00")
        self.assertEqual(req["return_to"], "学校", "返程终点没设，末尾就不会有回程")

    def test_first_stop_is_sculpture_park(self):
        # 数据里的全名是"大连雕塑公园"，用户只会写"雕塑公园"
        self.assertIn("雕塑公园", self.items[0]["name"],
                      "「先去雕塑公园」没生效：%s" % [i["name"] for i in self.items[:3]])

    def test_movie_starts_and_ends_on_time(self):
        movie = next(i for i in self.items if "影城" in i["name"])
        self.assertEqual(movie["arrive"], "18:05")
        self.assertEqual(movie["stay_min"], 140, "片长没用区间长度")
        self.assertEqual(movie["leave"], "20:25")

    def test_dinner_before_movie(self):
        movie_idx = next(n for n, i in enumerate(self.items) if "影城" in i["name"])
        meals = [(n, i) for n, i in enumerate(self.items)
                 if "餐" in i["category"] or "食堂" in i["category"]]
        self.assertTrue(meals, "「找个地方吃饭」没排：%s" % [i["name"] for i in self.items])
        self.assertLess(meals[0][0], movie_idx, "饭排在电影之后了")

    def test_returns_to_campus_before_2300(self):
        last = self.items[-1]
        self.assertIn("return", last.get("flags") or [], "末尾没有返程段：%s" % last["name"])
        self.assertLessEqual(last["arrive"], "23:00", "回到学校比要求晚：%s" % last["arrive"])
        self.assertEqual(last["stay_min"], 0, "返程不该占停留时间")

    def test_no_time_window_warning(self):
        warns = self.plan.get("warnings") or []
        self.assertFalse([w for w in warns if "TIME_WINDOW" in w],
                         "时间窗还是被撑破了：%s" % warns)


class TestReturnLeg(unittest.TestCase):
    def _base(self, **kw):
        cfg = load_scenario("date")
        from service.date_mode import anchors_from_body

        anchors = anchors_from_body({"movie": {"poi": "DL205", "time": "18:05"}}, city="dalian")
        req = PlanRequest(city="dalian", days=1, start_time="14:00", end_time="23:00",
                          anchors=anchors, top_n=6, **kw)
        return plan_from_request(req, scenario="date", strategy="date"), cfg

    def test_no_return_when_not_asked(self):
        r, _ = self._base()
        self.assertFalse([i for i in r.days[0].items if "return" in (i.flags or [])],
                         "用户没说要回学校，却硬加了一段返程")

    def test_return_late_is_flagged(self):
        """时间给得不够时，返程要标 return_late，而不是假装赶得上。"""
        from service.date_mode import anchors_from_body

        anchors = anchors_from_body({"movie": {"poi": "DL205", "time": "21:30"}}, city="dalian")
        req = PlanRequest(city="dalian", days=1, start_time="19:00", end_time="23:00",
                          anchors=anchors, top_n=6, return_to="西门")
        r = plan_from_request(req, scenario="date", strategy="date")
        backs = [i for i in r.days[0].items if "return" in (i.flags or [])]
        self.assertTrue(backs, "配了 return_to 必须有返程段")
        if backs[0].arrive > "23:00":
            self.assertIn("return_late", backs[0].flags)


if __name__ == "__main__":
    unittest.main()
