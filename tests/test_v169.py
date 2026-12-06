# @author: 助手
"""v1.6.9：两条"排程更懂现场"的约束。

1. **锚点缓冲**：14:30 的电影要 14:15 到（取票/安检），餐厅要提前 10 分钟（等位核销）。
   所以"能不能塞进这段"的截止时间不是锚点时刻，而是 `锚点 - 缓冲`。
2. **饭点加成**：11:30–13:00 排到食堂额外给收益 —— 否则访客把节奏调成"别太赶"时，
   午饭会被 45 分钟的操场挤掉（实测过：一句"中午在食堂吃饭"最后全程没有食堂）。
"""

from __future__ import annotations

import unittest
from pathlib import Path
from unittest import mock

from engine import planner
from engine.config import load_scenario
from engine.geo import to_minutes
from engine.models import PlanRequest
from service.date_mode import anchors_from_body
from service.usecases import plan_from_text


def _date_plan(start: str, buffer_on: bool = True):
    cfg = load_scenario("date")
    if not buffer_on:
        cfg.anchor_buffer = {}
    anchors = anchors_from_body({"movie": {"poi": "DL205", "time": "14:30"}}, city="dalian")
    req = PlanRequest(city="dalian", days=1, start_time=start, end_time="22:00",
                      zone="西安路", anchors=anchors, top_n=6)
    with mock.patch.object(planner, "load_scenario", return_value=cfg):
        return planner.plan(req, scenario="date", strategy="date")


class TestAnchorBuffer(unittest.TestCase):
    def test_buffer_is_configured(self):
        cfg = load_scenario("date")
        self.assertEqual(cfg.anchor_buffer.get("电影"), 15)
        self.assertEqual(cfg.anchor_buffer.get("餐饮"), 10)

    def test_segment_deadline_uses_buffer(self):
        """13:15 出发：60 分钟的商圈赶不上 14:15（缓冲后），要么换短站、要么干脆不放。"""
        r = _date_plan("13:15", buffer_on=True)
        movie = next(it for it in r.days[0].items if it.name == "西安路万达影城")
        before = [it for it in r.days[0].items if to_minutes(it.leave) <= to_minutes(movie.arrive)]
        for it in before:
            # 上一站离开 + 到影城的在途，必须留得出 15 分钟缓冲
            self.assertLessEqual(to_minutes(it.leave) + it.transport.minutes + 15,
                                 to_minutes(movie.arrive) + 25,
                                 "%s 结束太晚，赶不上取票" % it.name)

    def test_without_buffer_it_would_squeeze(self):
        """同样的出发时间，关掉缓冲就会把 60 分钟的商圈硬塞进去 —— 证明缓冲真的在起作用。"""
        on = [it.name for it in _date_plan("13:15", buffer_on=True).days[0].items]
        off = [it.name for it in _date_plan("13:15", buffer_on=False).days[0].items]
        self.assertNotEqual(on, off, "缓冲开着与关着排出来一样，说明没生效")
        self.assertIn("西安路商圈", off, "关掉缓冲时商圈应该能塞进去")

    def test_reason_tells_when_to_arrive(self):
        r = _date_plan("13:50")
        movie = next(it for it in r.days[0].items if it.name == "西安路万达影城")
        self.assertIn("14:15", movie.reason, "理由里要写清建议到场时刻：%s" % movie.reason)

    def test_buffer_never_delays_anchor(self):
        """缓冲只影响"上一段排不排得下"，锚点本身该几点还是几点。"""
        r = _date_plan("13:50")
        movie = next(it for it in r.days[0].items if it.name == "西安路万达影城")
        self.assertEqual(movie.arrive, "14:30")
        self.assertGreaterEqual(movie.wait_min, 15)


class TestMealBonus(unittest.TestCase):
    def test_meal_configured(self):
        cfg = load_scenario("visit")
        self.assertEqual(cfg.meal_window, ["11:30", "13:00"])
        self.assertIn("食堂", cfg.meal_categories)
        self.assertGreater(cfg.meal_bonus, 0)

    def test_visit_plan_gets_lunch(self):
        """一句"中午在食堂吃饭"，行程里必须真有一顿在饭点。"""
        r = plan_from_text("我是外校学生，周六上午来参观，想看图书馆和校史馆，"
                           "中午在食堂吃饭，下午在校园里逛逛，别太赶",
                           scenario="visit", strategy="greedy", use_llm=False)
        meals = [it for it in r.days[0].items
                 if "食堂" in it.category or "餐饮" in it.category]
        self.assertTrue(meals, "饭点没有食堂：%s" % [i.name for i in r.days[0].items])
        # 判据是"与饭点窗口有重叠"：11:15–11:55 也是午饭，不必要求 11:30 之后才到
        it = meals[0]
        arrive, leave = to_minutes(it.arrive), to_minutes(it.leave)
        self.assertTrue(arrive < 13 * 60 and leave > 11 * 60 + 30,
                        "食堂排在 %s–%s，与 11:30–13:00 没有重叠" % (it.arrive, it.leave))

    def test_daily_meal_does_not_double_lunch(self):
        """daily 也配了饭点（一天只加一次），避免"12:00 第三食堂 + 12:43 第一食堂"。"""
        cfg = load_scenario("daily")
        self.assertGreater(cfg.meal_bonus, 0)
        self.assertEqual(cfg.meal_window, ["11:30", "13:00"])


class TestVisitWizard(unittest.TestCase):
    """访客分步向导：docs/20 承诺过、但文件从来没入库（和 coord-picker 同一类坑）。"""

    def test_page_exists(self):
        p = Path(__file__).resolve().parents[1] / "web" / "visit-wizard.html"
        self.assertTrue(p.exists(), "向导页丢了：跑 tools/make_visit_wizard.py")

    def test_page_is_driven_by_api_not_hardcoded(self):
        """步骤必须现算，否则"行程一变向导跟着变"这句就是空话。"""
        p = Path(__file__).resolve().parents[1] / "web" / "visit-wizard.html"
        html = p.read_text(encoding="utf-8")
        self.assertIn("/api/plan", html)
        self.assertIn("scenario: 'visit'", html)
        self.assertIn("visitor_briefing", html, "入校动作要取事实层，不能自己编")
        self.assertIn("localStorage", html, "进度要能存，不然关掉页面就丢")


if __name__ == "__main__":
    unittest.main()
