# @author: 助手
# @since: 2026-11-22
"""v3.7 生活模式回归：美食 / 伴手礼 / 夜游 / 亲子 / 一人食。

这些模式的价值不在"排出几个点"，而在几条**能被验证的承诺**：

1. 缺数据不糊弄：没有该城市数据包时如实说，绝不借用别的城市（与 date 同口径）；
2. 过滤是真的：忌口/适龄/推车/携带方式/安静度都得真的把候选筛掉；
3. 时间表不撒谎：排队计入停留、锚点按赶路顺延、末班车早于收车；
4. 卡片与行程一致：卡上说几站就是几站，不能卡片 3 站、行程 4 站；
5. 既有模式有增量：约会双人合计、访客临走伴手礼、餐厅排队提示。

全程离线（no_llm / 不联网），可复现。
"""

from __future__ import annotations

import unittest

from api.routes import ROUTES, dispatch
from service import life_common as lc
from service import life_modes


def _items(out: dict) -> list[dict]:
    plan = out.get("plan") or {}
    days = plan.get("days") or []
    return (days[0].get("items") if days else []) or []


def _warnings(out: dict) -> list[str]:
    return ((out.get("plan") or {}).get("warnings")) or []


class TestModeInfo(unittest.TestCase):
    def test_all_modes_registered(self):
        self.assertEqual(sorted(life_modes.all_modes()),
                         sorted(["food", "gift", "night", "family", "solo", "journey"]))
        for m in life_modes.all_modes():
            self.assertIn(("GET", "/api/mode/%s/info" % m),
                          [(x, p) for x, p, _ in ROUTES])
            self.assertIn(("POST", "/api/mode/%s/plan" % m),
                          [(x, p) for x, p, _ in ROUTES])

    def test_dalian_has_all_packets(self):
        for m in life_modes.all_modes():
            info = life_modes.mode_info(m, "dalian")
            self.assertTrue(info["available"], "%s 在大连应当有数据包" % m)
            self.assertTrue(info["fields"], "%s 面板没有可填字段" % m)
            self.assertTrue(info["cities"], "%s 没有可用城市下拉" % m)

    def test_beijing_is_honest_about_missing_packet(self):
        """美食/伴手礼按城市建包：北京没有就如实说，不借大连的店。"""
        for m in ("food", "gift"):
            info = life_modes.mode_info(m, "beijing")
            self.assertFalse(info["available"])
            self.assertIn("暂无", info["reason"])
            self.assertIn("大连", info["reason"])       # 告诉用户哪里有

    def test_missing_packet_returns_400_not_a_fake_plan(self):
        status, body = dispatch("POST", "/api/mode/food/plan", {},
                                {"city": "beijing", "no_llm": True})
        self.assertEqual(status, 400)
        self.assertFalse(body["ok"])
        self.assertIn("暂无", body["error"])


class TestFoodMode(unittest.TestCase):
    def _plan(self, **kw):
        body = {"city": "dalian", "no_llm": True}
        body.update(kw)
        return life_modes.mode_plan("food", body)

    def test_three_meals_have_dishes_and_cards(self):
        out = self._plan(slots=["早餐", "午餐", "晚餐"], daily_budget=250)
        items = _items(out)
        self.assertEqual(len(items), 3, "卡片与行程必须一致：%s" % items)
        self.assertEqual(len(out["cards"]), 1)
        slots = out["plan"]["meta"]["food"]["slots"]
        for s in slots:
            self.assertTrue(s["dishes"], "每顿都得有招牌菜：%s" % s)
            self.assertGreaterEqual(s["price"], 0)

    def test_queue_minutes_are_counted_in_stay(self):
        """排队不是"仅提示"：停留 = 餐段时长 + 排队分钟。"""
        out = self._plan(slots=["午餐"], daily_budget=250)
        slots = out["plan"]["meta"]["food"]["slots"]
        queue = slots[0]["queue_min"]
        if queue <= 0:
            self.skipTest("这次选中的店没有排队数据")
        item = _items(out)[0]
        self.assertGreaterEqual(item["stay_min"], queue,
                                "停留时间没有把排队算进去：%s" % item)

    def test_avoid_is_a_hard_filter(self):
        out = self._plan(slots=["午餐", "晚餐"], avoid=["海鲜"], daily_budget=400)
        guide = lc.guide_of("food", "dalian")
        for it in _items(out):
            avoided = lc.split_list(guide.get(it["poi_id"], {}).get("avoid"))
            self.assertNotIn("海鲜", avoided,
                             "%s 含忌口成分却被排进来了" % it["name"])
        self.assertIn("忌口", " ".join(out["cards"][0]["notes"]))

    def test_budget_is_respected_without_budget_over_warning(self):
        out = self._plan(slots=["早餐", "午餐", "晚餐"], daily_budget=200)
        self.assertFalse([w for w in _warnings(out) if "BUDGET_OVER" in w],
                         _warnings(out))
        total = out["plan"]["meta"]["food"]["total"]
        self.assertLessEqual(total, 200)

    def test_anchors_do_not_report_late_when_meals_are_far_apart(self):
        out = self._plan(slots=["早餐", "午餐", "晚餐", "夜宵"], daily_budget=300)
        self.assertFalse([w for w in _warnings(out) if "ANCHOR_MISS" in w],
                         _warnings(out))


class TestGiftMode(unittest.TestCase):
    def _plan(self, **kw):
        body = {"city": "dalian", "no_llm": True}
        if "for_who" in kw:                 # `for` 是 Python 关键字，测试接口用 for_who
            body["for"] = kw.pop("for_who")
        body.update(kw)
        return life_modes.mode_plan("gift", body)

    def test_plane_carry_excludes_things_that_cannot_fly(self):
        out = self._plan(for_who="通用", carry="plane", daily_budget=400)
        names = [i["item"] for i in out["plan"]["meta"]["gift"]["items"]]
        self.assertNotIn("海鲜水饺(冷冻)", names, "冷冻水饺不能上飞机：%s" % names)
        self.assertNotIn("大连老汽水", names, "液体随身带不上飞机：%s" % names)
        self.assertIn("飞机", " ".join(out["cards"][0]["notes"]))

    def test_items_carry_shelf_life_and_shops(self):
        out = self._plan(for_who="长辈", daily_budget=400)
        items = out["plan"]["meta"]["gift"]["items"]
        self.assertTrue(items)
        for i in items:
            self.assertTrue(i["shop"], "每件商品都要有购买地：%s" % i)
            self.assertTrue(i["shelf_life"], "每件商品都要写保质期：%s" % i)
        # 清单按店分组 → 路线里也应该是这几家店
        stops = [x["name"] for x in _items(out)]
        self.assertTrue(stops, "伴手礼要有买货路线")
        self.assertLessEqual(len(stops), 3, "最多跑三家店：%s" % stops)

    def test_budget_bounds_the_list(self):
        out = self._plan(for_who="同事", daily_budget=100)
        total = out["plan"]["meta"]["gift"]["total"]
        self.assertLessEqual(total, 100)
        self.assertLessEqual(out["plan"]["metrics"]["cost"], 1.0)

    def test_recipient_filter_changes_the_list(self):
        elder = self._plan(for_who="长辈", daily_budget=600)["plan"]["meta"]["gift"]["items"]
        kids = self._plan(for_who="孩子", daily_budget=600)["plan"]["meta"]["gift"]["items"]
        self.assertNotEqual([i["item"] for i in elder], [i["item"] for i in kids],
                            "送长辈与送孩子不该推荐同一张清单")


class TestNightMode(unittest.TestCase):
    def test_retreat_before_last_train(self):
        out = life_modes.mode_plan("night", {"city": "dalian", "no_llm": True})
        meta = out["plan"]["meta"]["night"]
        self.assertTrue(meta["last_trains"], "大连有末班车表，应当读出来")
        last = min(t["last_time"] for t in meta["last_trains"])
        self.assertLess(meta["retreat_time"], last,
                        "最晚撤离 %s 必须早于末班 %s" % (meta["retreat_time"], last))
        self.assertIn("末班", " ".join(out["cards"][0]["notes"]))

    def test_only_night_pois_are_used(self):
        out = life_modes.mode_plan("night", {"city": "dalian", "no_llm": True})
        guide = lc.guide_of("night", "dalian")
        for it in _items(out):
            self.assertIn(it["poi_id"], guide,
                          "%s 不在夜间事实表里（可能白天点位混进来了）" % it["name"])

    def test_night_mode_has_no_closed_store(self):
        """夜里排到 21:30 打烊的商场就是白跑 —— 引擎的 CLOSED 校验必须干净。"""
        out = life_modes.mode_plan("night", {"city": "dalian", "no_llm": True})
        self.assertFalse([w for w in _warnings(out) if "CLOSED" in w], _warnings(out))


class TestFamilyMode(unittest.TestCase):
    def test_age_filter_excludes_too_young_spots(self):
        out = life_modes.mode_plan("family", {"city": "dalian", "age": 1,
                                              "stroller": "no", "no_llm": True})
        guide = lc.guide_of("family", "dalian")
        for it in _items(out):
            lo = lc.as_int(guide.get(it["poi_id"], {}).get("age_min"))
            self.assertGreaterEqual(1, lo, "%s 不适合 1 岁却被排进来" % it["name"])

    def test_stroller_filter_is_hard(self):
        out = life_modes.mode_plan("family", {"city": "dalian", "age": 5,
                                              "stroller": "yes", "no_llm": True})
        guide = lc.guide_of("family", "dalian")
        for it in _items(out):
            flag = str(guide.get(it["poi_id"], {}).get("stroller") or "").lower()
            self.assertEqual(flag, "y", "%s 推车进不去却被排进来" % it["name"])
        self.assertIn("推车", out["cards"][0]["sub"])

    def test_nap_window_is_stated(self):
        out = life_modes.mode_plan("family", {"city": "dalian", "no_llm": True})
        notes = " ".join(out["cards"][0]["notes"])
        self.assertIn("午睡", notes)
        self.assertIn("13:30", notes)


class TestSoloMode(unittest.TestCase):
    def test_quiet_threshold_filters_spots(self):
        out = life_modes.mode_plan("solo", {"city": "dalian", "quiet": 5,
                                            "no_llm": True})
        guide = lc.guide_of("solo", "dalian")
        for it in _items(out):
            q = lc.as_int(guide.get(it["poi_id"], {}).get("quiet"))
            self.assertGreaterEqual(q, 5, "%s 安静度 %s 不够" % (it["name"], q))

    def test_tight_budget_skips_instead_of_overspending(self):
        """预算不够时宁可少一站并说明，也不排进去让用户到店才发现钱不够。"""
        out = life_modes.mode_plan("solo", {"city": "dalian", "quiet": 3,
                                            "daily_budget": 40, "no_llm": True})
        self.assertLessEqual(out["plan"]["days"][0]["total_cost"], 40)
        self.assertIn("预算", " ".join(out["cards"][0]["notes"]))


class TestExistingModesGain(unittest.TestCase):
    def test_date_plan_has_party_total_card(self):
        status, body = dispatch("POST", "/api/date/brief", {}, {
            "query": "看电影吃个饭", "start_time": "13:00", "zone": "西安路",
            "movie": {"poi": "DL205", "time": "14:30"},
            "no_llm": True})
        self.assertEqual(status, 200, body)
        titles = [c["title"] for c in (body.get("cards") or [])]
        self.assertIn("两个人合计", titles, "约会模式该显示两人合计：%s" % titles)

    def test_visit_plan_offers_departure_gift(self):
        status, body = dispatch("POST", "/api/plan", {}, {
            "query": "外校学生来参观，中午食堂吃饭", "scenario": "visit",
            "city": "dalian", "no_llm": True})
        self.assertEqual(status, 200, body)
        titles = [c["title"] for c in (body.get("cards") or [])]
        self.assertIn("临走带点特产", titles, "访客行程末尾该给伴手礼建议：%s" % titles)

    def test_chat_routes_keywords_to_life_modes(self):
        from service.agent import chat

        cases = {
            "想找点大连美食，海鲜为主": "food",
            "带点特产回去给长辈": "gift",
            "晚上想去夜市和看夜景": "night",
            "带孩子玩半天": "family",
            "一个人安静待一下午": "solo",
        }
        for msg, want in cases.items():
            out = chat(msg, use_llm=False)
            got = (out.get("plan") or {}).get("scenario") or out.get("scenario")
            self.assertEqual(got, want, "「%s」应该走 %s，实际 %s" % (msg, want, got))
            self.assertTrue(((out.get("plan") or {}).get("meta") or {}).get("cards"),
                            "「%s」没有出卡片" % msg)


class TestCardShape(unittest.TestCase):
    def test_cards_are_plain_and_renderable(self):
        out = life_modes.mode_plan("food", {"city": "dalian", "no_llm": True})
        for c in out["cards"]:
            self.assertEqual(set(c) >= {"icon", "title", "sub", "lines",
                                        "sections", "notes"}, True)
            for sec in c["sections"]:
                self.assertIn("title", sec)
                for r in sec["rows"]:
                    self.assertIn("k", r)
                    self.assertIn("v", r)

    def test_party_card_skips_single_traveler(self):
        plan = {"days": [{"total_cost": 100.0}]}
        self.assertIsNotNone(lc.party_card(plan, 2))
        self.assertIsNone(lc.party_card(plan, 1), "一个人不该显示「两个人合计」")
        self.assertIsNone(lc.party_card({"days": []}, 2))


if __name__ == "__main__":
    unittest.main()
