# @author: 助手
# @since: 2026-11-30
"""v4.8 行前一页纸：只搬运事实、不发明；预约提醒日期要算对。

验收口径：
1. 访客行程里，入校渠道带 url 与"最晚办理日"（日期 − 提前量）；
2. 行程没写日期时不编日期，写"出发前确认"；
3. 天气没抓到要如实说"未获取"，不能假装知道；
4. Markdown 能直接打印/发微信；ICS 每条预约一个全天事件；
5. 接口只认 plan，缺了就 400。

跑法：python -m unittest tests.test_brief -v
"""

import unittest

from api.routes import dispatch
from engine.models import PlanRequest
from engine.planner import plan
from service import brief
from service.dto import to_api_dict


def _visit_plan(date: str = "2026-12-15"):
    resp = plan(PlanRequest(city="dalian", date=date, start_time="09:00",
                            end_time="17:00", top_n=3),
                scenario="visit", strategy="greedy")
    return to_api_dict(resp)


class TestBrief(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan = _visit_plan()
        cls.brief = brief.build_brief(cls.plan, city="dalian")

    def test_entry_booking_has_url_and_due_date(self):
        bookings = [b for b in self.brief["bookings"] if b["kind"] == "entry"]
        self.assertTrue(bookings)
        self.assertTrue(any(b["url"].startswith("https://vehall.dlut.edu.cn")
                            for b in bookings), bookings)
        for b in bookings:
            self.assertEqual(b["due"], "2026-12-13", "2 天提前量应算成 12-13")

    def test_packing_and_sections(self):
        self.assertTrue(any("身份证" in x for x in self.brief["packing"]))
        titles = [s["title"] for s in self.brief["sections"]]
        for t in ("出发与到达", "必须提前办的事", "天气与穿衣", "交通与末班",
                  "预算", "紧急与注意"):
            self.assertIn(t, titles)

    def test_weather_absent_is_honest(self):
        w = self.brief["weather"]
        self.assertFalse(w["known"])
        self.assertIn("未获取", w["text"])

    def test_markdown_is_printable(self):
        md = brief.to_markdown(self.brief)
        for k in ("# 行前一页纸", "## 出门带这些", "## 必须提前办的事",
                  "身份证", "最晚 2026-12-13 前办", "完整须知"):
            self.assertIn(k, md)

    def test_ics_has_one_event_per_booking(self):
        ics = brief.to_ics(self.brief)
        self.assertIn("BEGIN:VCALENDAR", ics)
        expected = len(self.brief["bookings"]) + (1 if self.brief.get("leave_by") else 0)
        self.assertEqual(ics.count("BEGIN:VEVENT"), expected)
        self.assertIn("DTSTART:20261213T090000", ics, "09:00 定时事件才会在早上提醒")
        self.assertEqual(ics.count("BEGIN:VALARM"), expected)

    def test_leave_by_is_calculated_and_in_calendar(self):
        self.assertTrue(self.brief.get("leave_by"), "访客行程应能算出最晚出门时间")
        self.assertIn("出发：", brief.to_ics(self.brief))
        # 第一站到达 − 出发段 − 10 分钟缓冲
        first = self.plan["days"][0]["items"][0]
        arrive = brief._m(first["arrive"])
        travel = int(round(float(first["transport"].get("minutes") or 0)))
        self.assertEqual(self.brief["leave_by"], brief._hhmm(arrive - travel - 10))

    def test_ics_open_at_adds_alarm_event(self):
        ics = brief.to_ics({"day": "2026-12-15", "place": "大连理工大学",
                            "open_at": "2026-12-08T20:00", "bookings": []})
        self.assertEqual(ics.count("BEGIN:VEVENT"), 1)
        self.assertIn("DTSTART:20261208T200000", ics)
        self.assertIn("TRIGGER:-PT10M", ics)
        self.assertIn("放票：大连理工大学", ics)


class TestBriefHonesty(unittest.TestCase):
    def test_no_date_does_not_invent_due(self):
        p = _visit_plan(date="")          # 不传日期
        b = brief.build_brief(p, city="dalian")
        for x in b["bookings"]:
            self.assertEqual(x["due"], "", "没有行程日期时不许编一个期限")
            self.assertFalse(x["urgent"])
        self.assertIn("出发前确认", brief.to_markdown(b))

    def test_past_due_becomes_today_and_urgent(self):
        p = _visit_plan(date="2020-01-01")
        b = brief.build_brief(p, city="dalian")
        entries = [x for x in b["bookings"] if x["kind"] == "entry"]
        self.assertTrue(entries)
        self.assertTrue(entries[0]["urgent"])
        self.assertIn("今天就要办", brief.to_markdown(b))

    def test_anchor_becomes_booking_item(self):
        synthetic = {
            "scenario": "date", "city": "dalian", "generated_at": "2026-12-01T10:00:00",
            "request": {"date": "2026-12-15", "anchors": [
                {"poi": "万达影城", "time": "18:05", "duration_min": 140,
                 "label": "电影 18:05-20:25"}]},
            "days": [{"day_index": 1, "date": "2026-12-15", "total_cost": 0,
                      "items": [{"seq": 1, "name": "星海广场", "arrive": "14:00",
                                 "leave": "15:00", "stay_min": 60, "cost": 0}]}],
        }
        b = brief.build_brief(synthetic, city="dalian", scenario="date")
        anchors = [x for x in b["bookings"] if x["kind"] == "anchor"]
        self.assertTrue(anchors)
        self.assertIn("电影", anchors[0]["title"])


class TestJourneyBrief(unittest.TestCase):
    """全程模式不该出现"校外人员入校"，要出现订票/订房。"""

    @classmethod
    def setUpClass(cls):
        status, body = dispatch("POST", "/api/mode/journey/plan", {}, {
            "city": "dalian", "origin": "北京", "days": 3,
            "travelers": 2, "daily_budget": 3000, "no_llm": True})
        assert status == 200 and body.get("ok"), body
        cls.plan = body["plan"]
        cls.brief = brief.build_brief(cls.plan)

    def test_bookings_are_tickets_and_hotel(self):
        titles = [b["title"] for b in self.brief["bookings"]]
        self.assertTrue(any("订票" in t for t in titles), titles)
        self.assertTrue(any("订房" in t for t in titles), titles)
        self.assertFalse(any("入校" in t for t in titles), "全程行程不该有入校预约")

    def test_id_card_for_travel(self):
        self.assertTrue(any("身份证" in x for x in self.brief["packing"]))

    def test_budget_uses_journey_total(self):
        rows = {r["k"]: r["v"] for s in self.brief["sections"] if s["title"] == "预算"
                for r in s["rows"]}
        self.assertIn("全程人均", rows)


class TestChecklist(unittest.TestCase):
    """独立预约清单：不用先生成行程，只要目的地 + 日期。"""

    def test_checklist_with_date(self):
        status, body = dispatch("GET", "/api/checklist",
                                {"city": "dalian", "date": "2026-12-15"}, None)
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(len(body["bookings"]), 2)
        self.assertTrue(all(b["due"] == "2026-12-13" for b in body["bookings"]))
        self.assertEqual(body["ics"].count("BEGIN:VEVENT"), 2)

    def test_checklist_accepts_open_at(self):
        status, body = dispatch("GET", "/api/checklist",
                                {"city": "dalian", "date": "2026-12-15",
                                 "open": "2026-12-08T20:00"}, None)
        self.assertEqual(status, 200)
        self.assertEqual(body["open_at"], "2026-12-08T20:00")
        self.assertFalse(body["open_auto"])
        self.assertEqual(body["ics"].count("BEGIN:VEVENT"), 3, "2 条预约 + 1 条放票")
        self.assertIn("DTSTART:20261208T200000", body["ics"])

    def test_checklist_auto_open_from_official_rule(self):
        """故宫：参观日前 7 天 20:00 放票（官方须知，已写进 beijing 事实层）。"""
        status, body = dispatch("GET", "/api/checklist",
                                {"city": "beijing", "date": "2026-12-15"}, None)
        self.assertEqual(status, 200)
        self.assertTrue(body["open_auto"])
        self.assertEqual(body["open_at"], "2026-12-08T20:00")
        self.assertIn("dpm.org.cn", body["open_source"])
        self.assertTrue(any("故宫" in b["title"] for b in body["bookings"]))
        self.assertIn("DTSTART:20261208T200000", body["ics"])
        self.assertEqual(body["ics"].count("BEGIN:VEVENT"), 1,
                         "官方放票规则由故宫这条事件覆盖，不再重复一条 09:00")

    def test_user_open_overrides_official(self):
        status, body = dispatch("GET", "/api/checklist",
                                {"city": "beijing", "date": "2026-12-15",
                                 "open": "2026-12-10T09:30"}, None)
        self.assertEqual(status, 200)
        self.assertFalse(body["open_auto"])
        self.assertEqual(body["open_at"], "2026-12-10T09:30")

    def test_checklist_ics_endpoint_is_raw_calendar(self):
        status, body = dispatch("GET", "/api/checklist.ics",
                                {"city": "beijing", "date": "2026-12-15"}, None)
        self.assertEqual(status, 200)
        self.assertIn("text/calendar", body["_content_type"])
        self.assertTrue(body["_raw"].startswith("BEGIN:VCALENDAR"))
        self.assertIn("故宫", body["_raw"])

    def test_checklist_ignores_bad_open_at(self):
        status, body = dispatch("GET", "/api/checklist",
                                {"city": "dalian", "date": "2026-12-15",
                                 "open": "25:99"}, None)
        self.assertEqual(status, 200)
        self.assertEqual(body["open_at"], "")

    def test_checklist_without_date_is_honest(self):
        status, body = dispatch("GET", "/api/checklist", {"city": "dalian"}, None)
        self.assertEqual(status, 200)
        for b in body["bookings"]:
            self.assertEqual(b["due"], "")

    def test_checklist_requires_city(self):
        status, body = dispatch("GET", "/api/checklist", {}, None)
        self.assertEqual(status, 400)


class TestBriefApi(unittest.TestCase):
    def test_requires_plan(self):
        status, body = dispatch("POST", "/api/brief", {}, {})
        self.assertEqual(status, 400)
        self.assertFalse(body["ok"])

    def test_returns_markdown_and_ics(self):
        status, body = dispatch("POST", "/api/brief", {},
                                {"plan": _visit_plan(), "city": "dalian"})
        self.assertEqual(status, 200)
        self.assertIn("brief", body)
        self.assertIn("行前一页纸", body["markdown"])
        self.assertIn("BEGIN:VCALENDAR", body["ics"])


if __name__ == "__main__":
    unittest.main()
