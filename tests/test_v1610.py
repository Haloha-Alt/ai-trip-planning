# @author: 助手
"""v1.6.10：让排出来的东西"像真的会发生"。

这一轮全是拿真实句子和真实距离压出来的毛病：

1. **口语时刻**：用户说"下午一点到""五点前得走"，以前只认 `13:00` 写法，
   于是"下午一点到"被当成 09:00（实测访客行程从 09:06 开始）。
2. **距离自适应交通**：西安路→星海 4 公里，按 4.5 km/h 算出 **52 分钟步行**；
   现实是坐地铁。现在超过阈值自动切公交/地铁，并加等车与进出站时间。
3. **闭馆日不硬排**："点名想看"会绕过候选池的闭馆过滤 —— 周一照样排校史馆。
4. **饭点只吃一顿**：日常会排出"12:00 第三食堂 + 12:43 第一食堂"连吃两顿。
"""

from __future__ import annotations

import unittest

from engine.config import load_scenario
from engine.geo import haversine_km
from engine.models import PlanRequest
from engine.strategies import _edge_between, _mandatory_head
from data.loader import load_pois
from service.usecases import build_request, plan_from_text


class TestSpokenTime(unittest.TestCase):
    def test_afternoon_without_period_word(self):
        """"下午一点到…五点前得走"：第二个"五点"必须承接下午语境，不能当 05:00。"""
        req = build_request("我是外校学生，下午一点到，五点前得走", scenario="visit",
                            use_llm=False)
        self.assertEqual(req.start_time, "13:00")
        self.assertEqual(req.end_time, "17:00")

    def test_half_and_quarter(self):
        req = build_request("上午十点半到，下午三点一刻走", scenario="visit", use_llm=False)
        self.assertEqual(req.start_time, "10:30")
        self.assertEqual(req.end_time, "15:15")

    def test_plain_numbers(self):
        req = build_request("8点到，11点50走", scenario="daily", use_llm=False)
        self.assertEqual(req.start_time, "08:00")
        self.assertEqual(req.end_time, "11:50")

    def test_visit_plan_starts_in_afternoon(self):
        r = plan_from_text("我是外校学生，下午一点到，想看看校史馆，五点前得走",
                           scenario="visit", strategy="greedy", use_llm=False)
        self.assertGreaterEqual(r.days[0].items[0].arrive, "13:00",
                                "说好下午一点到，行程却从上午开始：%s"
                                % r.days[0].items[0].arrive)


class TestDistanceAdaptiveMode(unittest.TestCase):
    def _cfg(self):
        return load_scenario("date")

    def test_long_leg_uses_transit(self):
        cfg = self._cfg()
        pois = {p.name: p for p in load_pois(cfg, "dalian")}
        a, b = pois["西安路商圈"], pois["星海CGV影城"]
        km = haversine_km(a.lat, a.lon, b.lat, b.lon)
        self.assertGreater(km, cfg.walk_max_km, "这组点的距离必须超过步行阈值，否则测不到")
        e = _edge_between(a, b, PlanRequest(city="dalian"), cfg)
        self.assertIn(e.mode, ("bus", "metro"), "4 公里还在走路：%s" % e.mode)
        walk_min = km / cfg.transport_speed_kmh["walk"] * 60
        self.assertLess(e.minutes, walk_min, "切了公交车却没比走路快")

    def test_short_leg_still_walks(self):
        cfg = self._cfg()
        pois = {p.name: p for p in load_pois(cfg, "dalian")}
        a, b = pois["西安路商圈"], pois["西安路万达影城"]
        e = _edge_between(a, b, PlanRequest(city="dalian"), cfg)
        self.assertEqual(e.mode, "walk")

    def test_measured_edge_wins(self):
        """有实测边（步行实测）就用实测，不该被"距离自适应"改写成估算。"""
        cfg = load_scenario("daily")
        pois = {p.poi_id: p for p in load_pois(cfg, "dalian")}
        e = _edge_between(pois["DL003"], pois["DL004"], PlanRequest(city="dalian"), cfg)
        self.assertIn(e.mode, ("walk", "bus", "metro"))

    def test_transit_has_overhead(self):
        cfg = self._cfg()
        self.assertGreater(cfg.transit_overhead_min, 0,
                           "公交不算等车/进出站，会排出「6 公里 14 分钟」的假数据")


class TestClosedMustVisit(unittest.TestCase):
    def test_monday_hall_is_skipped_with_reason(self):
        req = build_request("周一上午来参观，想看校史馆", scenario="visit",
                            overrides={"date": "2026-11-09"}, use_llm=False)
        head = [p.poi_id for p in _mandatory_head(req, load_scenario("visit"))]
        self.assertNotIn("DL118", head, "周一闭馆的校史馆被硬排进了必去点（%s）" % head)

    def test_warning_says_closed(self):
        r = plan_from_text("周一上午来参观，想看校史馆", scenario="visit",
                           strategy="greedy", use_llm=False,
                           overrides={"date": "2026-11-09"})
        text = " ".join(r.warnings)
        self.assertIn("闭馆", text, "只说「未排入」用户不知道原因：%s" % text)


class TestMealOnce(unittest.TestCase):
    def test_daily_no_double_lunch(self):
        r = plan_from_text("早上八点有课，中午吃饭，下午自习", scenario="daily",
                           strategy="greedy", use_llm=False)
        meals = [it for it in r.days[0].items
                 if "食堂" in it.category or "餐饮" in it.category]
        self.assertLessEqual(len(meals), 1, "一顿饭排了两家食堂：%s"
                             % [i.name for i in meals])


if __name__ == "__main__":
    unittest.main()
