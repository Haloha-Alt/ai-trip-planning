# @author: 助手
# @since: 2026-11-23
"""v3.10 全程模式回归：从订票到返程一条链。

这些测试守的是"全程"这件事本身，而不是某个算法：

1. **链路完整**：去程班次 → 抵达锚点 → 每天行程 → 伴手礼采购 → 返程锚点；
2. **多天不重复**：第 1 天去过的地方，第 2 天不再排（`exclude_poi_ids`）；
3. **交通/住宿/特产都不串味**：机场店只配飞机、站前店只配火车；
4. **预算能对上**：卡片上的分项之和 = 人均合计；超预算要有具体金额；
5. **缺数据如实说**：没有全程包的城市返回"暂无"，不借大连的数据；
6. **数据叠加**：景点 + 特产店 + 机场/车站靠 `extra_pois` 进同一张候选表。
"""

from __future__ import annotations

import unittest

from service import journey_mode


def _plan(**kw):
    body = {"city": "dalian", "origin": "北京", "start_date": "2026-12-01",
            "days": 3, "travelers": 2, "daily_budget": 3000,
            "gift_for": "通用", "carry": "plane", "no_llm": True}
    body.update(kw)
    return journey_mode.journey_plan(body)


class TestJourneyInfo(unittest.TestCase):
    def test_dalian_has_packet_and_fields(self):
        info = journey_mode.journey_info("dalian")
        self.assertTrue(info["available"])
        keys = [f["key"] for f in info["fields"]]
        for k in ("origin", "start_date", "days", "travelers",
                  "daily_budget", "transport", "interests", "gift_for", "carry"):
            self.assertIn(k, keys, "全程面板缺字段 %s" % k)
        self.assertIn("北京", info["origins"])

    def test_other_city_is_honest(self):
        info = journey_mode.journey_info("beijing")
        self.assertFalse(info["available"])
        self.assertIn("暂无", info["reason"])


class TestJourneyChain(unittest.TestCase):
    def test_days_and_dates_are_consecutive(self):
        out = _plan(days=4)
        days = out["plan"]["days"]
        self.assertEqual(len(days), 4)
        self.assertEqual([d["day_index"] for d in days], [1, 2, 3, 4])
        self.assertEqual([d["date"] for d in days],
                         ["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04"])
        self.assertEqual(days[0]["theme"], "抵达日")
        self.assertEqual(days[-1]["theme"], "返程日")

    def test_arrival_hub_is_first_and_return_hub_is_last(self):
        out = _plan(days=3)
        j = out["plan"]["meta"]["journey"]
        day1 = out["plan"]["days"][0]["items"]
        last = out["plan"]["days"][-1]["items"]
        self.assertEqual(day1[0]["arrive"], j["outbound"]["arrive"],
                         "第一站必须是抵达时刻：%s" % day1[0])
        self.assertIn(day1[0]["category"], ("机场", "车站"),
                      "第一站应是机场/车站：%s" % day1[0]["name"])
        self.assertIn(last[-1]["category"], ("机场", "车站"),
                      "最后一站应是机场/车站：%s" % last[-1]["name"])
        self.assertEqual(last[-1]["arrive"], j["hub_time"],
                         "返程锚点时刻 = 发车/起飞 - 提前量 - 接驳")

    def test_return_day_has_gift_shopping_before_departure(self):
        out = _plan(days=3)
        j = out["plan"]["meta"]["journey"]
        last = out["plan"]["days"][-1]["items"]
        shop_names = {s["name"] for s in j["gift"]["shops"]}
        if not shop_names:
            self.skipTest("这次没有选到伴手礼")
        bought = [it for it in last if it["name"] in shop_names]
        self.assertTrue(bought, "返程日没有安排买伴手礼：%s" % [i["name"] for i in last])
        for it in bought:
            self.assertLess(it["arrive"], j["hub_time"],
                            "买伴手礼排到了返程之后：%s vs %s" % (it["arrive"], j["hub_time"]))

    def test_attractions_are_not_repeated_across_days(self):
        out = _plan(days=4)
        j = out["plan"]["meta"]["journey"]
        shop_names = {s["name"] for s in j["gift"]["shops"]}
        seen: dict[str, int] = {}
        for d in out["plan"]["days"]:
            for it in d["items"]:
                if it["category"] in ("机场", "车站"):
                    continue                     # 抵达/返程锚点允许跨天出现同一枢纽
                if it["name"] in shop_names:
                    continue                     # 伴手礼采购锚点
                self.assertNotIn(it["poi_id"], seen,
                                 "「%s」在第 %s 天和第 %s 天重复排了"
                                 % (it["name"], seen.get(it["poi_id"]), d["day_index"]))
                seen[it["poi_id"]] = d["day_index"]

    def test_transport_preference_is_respected(self):
        plane = _plan(transport="plane", origin="上海", days=3)
        j = plane["plan"]["meta"]["journey"]
        self.assertIn("飞机", j["outbound"]["mode"])
        self.assertIn("飞机", j["return"]["mode"])
        train = _plan(transport="train", days=3)
        j2 = train["plan"]["meta"]["journey"]
        self.assertEqual(j2["outbound"]["mode"], "高铁")
        self.assertEqual(j2["return"]["mode"], "高铁")

    def test_gift_shops_match_return_hub(self):
        train = _plan(transport="train", days=3, gift_for="长辈")
        shops = [s["name"] for s in train["plan"]["meta"]["journey"]["gift"]["shops"]]
        self.assertFalse([s for s in shops if "机场" in s],
                         "坐高铁却安排了机场特产店：%s" % shops)
        plane = _plan(transport="plane", days=3, gift_for="长辈")
        shops2 = [s["name"] for s in plane["plan"]["meta"]["journey"]["gift"]["shops"]]
        self.assertFalse([s for s in shops2 if "站前" in s],
                         "坐飞机却安排了站前特产店：%s" % shops2)


class TestJourneyBudget(unittest.TestCase):
    def test_breakdown_sums_to_total(self):
        out = _plan(days=3)
        b = out["plan"]["meta"]["journey"]["budget"]
        # 合计 = 交通 + 住宿 + 当地 + 伴手礼/人（允许 0.3 元四舍五入）
        expect = (b["transport_pp"] + b["stay_pp"] + b["local_pp"]
                  + b["souvenir_total"] / 2)
        self.assertAlmostEqual(b["total_pp"], expect, delta=0.5)
        self.assertAlmostEqual(b["total_group"], b["total_pp"] * 2, delta=1.0)

    def test_over_budget_is_explicit(self):
        out = _plan(days=3, origin="上海", transport="plane", daily_budget=900)
        warn = " ".join(out["plan"]["warnings"])
        self.assertIn("BUDGET_OVER", warn)
        self.assertIn("超出预算", warn)
        budget = out["plan"]["meta"]["journey"]["budget"]
        self.assertGreater(budget["over_pp"], 0)

    def test_cards_cover_the_whole_trip(self):
        out = _plan(days=3)
        titles = [c["title"] for c in out["cards"]]
        for need in ("全程总览", "去程", "住哪", "返程伴手礼", "返程", "预算汇总（人均）",
                     "出发前要确认的"):
            self.assertIn(need, titles, "缺卡片：%s（现有 %s）" % (need, titles))
        overview = out["cards"][0]
        text = overview["title"] + overview["sub"] + " ".join(overview["lines"])
        self.assertIn("去程", text)
        self.assertIn("返程", text)


class TestJourneyData(unittest.TestCase):
    def test_extra_pois_are_merged(self):
        from data.loader import load_pois
        from engine.config import load_scenario

        cfg = load_scenario("journey")
        ids = {p.poi_id for p in load_pois(cfg, "dalian")}
        # 景点（pois_date）、特产店（pois_gift）、机场/车站（journey_hubs）三类都在
        self.assertIn("DL201", ids)
        self.assertIn("DLG01", ids)
        self.assertIn("DLJ01", ids)

    def test_excluded_poi_ids_are_not_scheduled(self):
        from engine.models import PlanRequest
        from engine.planner import plan

        base = plan(PlanRequest(city="dalian", top_n=3, start_time="09:00",
                                end_time="18:00", interests=["自习"]))
        first = base.days[0].items[0]
        out = plan(PlanRequest(city="dalian", top_n=3, start_time="09:00",
                               end_time="18:00", interests=["自习"],
                               exclude_poi_ids=[first.poi_id]))
        ids = [it.poi_id for it in out.days[0].items]
        self.assertNotIn(first.poi_id, ids, "exclude_poi_ids 没生效：%s" % ids)

    def test_api_routes_registered(self):
        from api.routes import ROUTES

        paths = [(m, p) for m, p, _ in ROUTES]
        self.assertIn(("GET", "/api/mode/journey/info"), paths)
        self.assertIn(("POST", "/api/mode/journey/plan"), paths)


class TestJourneyApi(unittest.TestCase):
    def test_plan_endpoint(self):
        from api.routes import dispatch

        status, body = dispatch("POST", "/api/mode/journey/plan", {}, {
            "city": "dalian", "origin": "北京", "start_date": "2026-12-01",
            "days": 3, "travelers": 1, "daily_budget": 2500, "no_llm": True})
        self.assertEqual(status, 200, body)
        self.assertEqual(len(body["plan"]["days"]), 3)
        self.assertTrue(body["cards"])

    def test_missing_packet_returns_400(self):
        from api.routes import dispatch

        status, body = dispatch("POST", "/api/mode/journey/plan", {}, {
            "city": "beijing", "origin": "北京", "no_llm": True})
        self.assertEqual(status, 400)
        self.assertIn("暂无", body["error"])

    def test_unknown_origin_explains(self):
        from api.routes import dispatch

        status, body = dispatch("POST", "/api/mode/journey/plan", {},
                                {"city": "dalian", "origin": "广州", "no_llm": True})
        self.assertEqual(status, 400)
        self.assertIn("可选", body["error"])
        self.assertIn("北京", body["error"])


class TestJourneyChat(unittest.TestCase):
    def test_chat_keywords_route_to_journey(self):
        from service.agent import chat

        out = chat("想订机票去大连玩三天", use_llm=False)
        plan = out.get("plan") or {}
        self.assertEqual(plan.get("scenario"), "journey",
                         "「订机票」应该走全程模式：%s" % (plan.get("scenario"),))
        self.assertTrue((plan.get("meta") or {}).get("cards"), "全程模式没出卡片")
        self.assertTrue(out.get("reply"))


if __name__ == "__main__":
    unittest.main()
