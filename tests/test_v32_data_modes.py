# @author: 助手
"""v3.2 回归：数据齐全度 / 更多模式元数据 / 导览接口 / 大模型合规补齐。

四条底线：
1. 每个目的地在其适用场景下都读**自己**的数据（`tools.audit_data` 无硬缺口）；
2. 7 个业务模式都有配置、数据位置与界面参数，demo/template 不进前端下拉；
3. 导览须知不依赖行程即可查询，且缺失时如实报空；
4. 大模型只能出「候选建议」，不能把输出伪装成已核实事实。
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _unwrap(out):
    """dispatch 的返回在部分版本里带 data 包装。"""
    return (out.get("data") or out) if isinstance(out, dict) else out


class TestScenarioMeta(unittest.TestCase):
    def test_options_exposes_business_modes_only(self):
        from service.usecases import options

        o = options()
        meta = o["scenario_meta"]
        self.assertEqual(meta.get("version"), "v3.2")
        business = meta["business"]
        # v3.7：业务模式从 7 个扩到 12 个（新增美食/伴手礼/夜游/亲子/独处）。
        # 断言"数量与元数据一致"而不是写死数字 —— 以后每加一个模式都得同时补元数据，
        # 这条测试才是真的在守"下拉里的模式都有配置与说明"。
        self.assertEqual(len(business), len(meta["modes"]))
        self.assertGreaterEqual(len(business), 7)
        for s in ("food", "gift", "night", "family", "solo"):
            self.assertIn(s, business)
        for s in business:
            self.assertIn(s, o["scenarios"], "%s 没在后端场景表里" % s)
            self.assertIn(s, meta["modes"], "%s 缺展示层元数据" % s)
        self.assertNotIn("demo", business)
        self.assertNotIn("template", business)
        # 前端过滤不动后端契约：CLI / 老测试仍能看到原始场景表
        self.assertIn("demo", o["scenarios"])

    def test_every_business_mode_has_config_and_data_location(self):
        meta = json.loads((ROOT / "data" / "scenario_meta.json").read_text(encoding="utf-8"))
        for s in meta["business"]:
            m = meta["modes"][s]
            for k in ("name", "desc", "config", "poi", "matrix", "default_strategy"):
                self.assertTrue(m.get(k), "%s 缺 %s" % (s, k))
            self.assertTrue((ROOT / m["config"]).exists(),
                            "%s 配置文件不存在：%s" % (s, m["config"]))

    def test_date_cities_only_lists_cities_with_own_package(self):
        from service.usecases import options

        for c in options()["date_cities"]:
            self.assertTrue(
                (ROOT / "data" / "cities" / c["key"] / "pois_date.csv").exists(),
                "%s 被列进约会下拉却没有自己的约会包" % c["key"])

    def test_apply_overrides_accepts_extra_mode_fields(self):
        from engine.models import PlanRequest
        from service.usecases import apply_overrides

        r = apply_overrides(PlanRequest(), {
            "deadline": "08:00",
            "waypoints": "菜鸟驿站，一教,图书馆",
            "interests": "室内",
            "daily_budget": 20,
        })
        self.assertEqual(r.deadline, "08:00")
        self.assertEqual(r.waypoints, ["菜鸟驿站", "一教", "图书馆"])
        self.assertEqual(r.interests, ["室内"])
        self.assertEqual(r.daily_budget, 20.0)


class TestGuideApi(unittest.TestCase):
    def test_guide_route_registered(self):
        from api.routes import ROUTES

        self.assertIn(("GET", "/api/guide"), [(m, p) for m, p, _ in ROUTES])

    def test_guide_query_returns_real_facts(self):
        from api.routes import dispatch

        code, out = dispatch("GET", "/api/guide", {"city": "pku"}, None)
        self.assertEqual(code, 200)
        g = _unwrap(out).get("guide") or {}
        self.assertTrue(g.get("entry"), "缺入校方式")
        self.assertTrue(g.get("spots"), "缺逐点导览")
        self.assertTrue(g.get("sources"), "事实必须带来源")

    def test_guide_query_is_honest_when_missing(self):
        from api.routes import dispatch

        code, out = dispatch("GET", "/api/guide", {"city": "no_such_city"}, None)
        self.assertEqual(code, 200)
        body = _unwrap(out)
        self.assertFalse(body.get("guide"))
        self.assertTrue(body.get("available"))


class TestAllModesRunnable(unittest.TestCase):
    """用户要的「其他模式」不能只有按钮，7 个业务模式都要真排得出行程。"""

    def test_every_business_scenario_produces_stops(self):
        from service.usecases import plan_from_text

        for s in ("daily", "visit", "date", "commute", "errand",
                  "rainy", "tight-budget", "food", "gift", "night",
                  "family", "solo", "journey"):
            city = "shanghai" if s == "date" else "dalian"
            r = plan_from_text("随便逛逛", scenario=s,
                               overrides={"city": city}, use_llm=False)
            n = sum(len(d.items) for d in r.days)
            self.assertGreater(n, 0, "%s 模式排不出任何站（界面等于摆设）" % s)

    def test_date_itinerary_is_not_all_outdoor(self):
        """v3.2 前上海约会默认样例 6 站全户外，连一顿饭都没有。"""
        from service.usecases import plan_from_text

        r = plan_from_text("想看场电影，顺便吃个饭", scenario="date",
                           overrides={"city": "shanghai"}, use_llm=False)
        cats = [(it.category or "") for d in r.days for it in d.items]
        self.assertGreaterEqual(len(set(cats)), 3,
                                "约会行程类别太单一：%s" % cats)
        self.assertIn("餐饮", cats, "约会行程连一顿饭都没排上：%s" % cats)


class TestAuditData(unittest.TestCase):
    def test_no_hard_gaps(self):
        """目的地 × 业务场景全量体检：不许有空 POI / 隐性借数据 / 缺导览卡。"""
        from tools.audit_data import run

        self.assertEqual(run()["hard_gaps"], [])


class TestLlmEnrich(unittest.TestCase):
    def test_offline_fallback_is_honest(self):
        from tools.llm_enrich_pois import build_suggestions

        r = build_suggestions("shanghai", "date", client=None, use_cache=False)
        self.assertFalse(r["model_active"], "没 Key 不能谎称调了模型")
        self.assertEqual(r["source"], "llm")
        self.assertFalse(r["verified"])
        self.assertTrue(r["review_required"])
        self.assertTrue(r["source_date"])
        self.assertEqual(r["suggestions"], [])

    def test_model_cannot_smuggle_facts_or_fake_pois(self):
        from tools.llm_enrich_pois import _clean_items

        raw = [
            {"poi_id": "SH001", "tip": "适合傍晚散步"},
            {"poi_id": "SH001", "tip": "很好", "lat": 31.2, "lon": 121.5},
            {"poi_id": "SH001", "tip": "很好", "open_time": "09:00-18:00"},
            {"poi_id": "FAKE", "tip": "编出来的点位"},
            "not a dict",
        ]
        items, dropped = _clean_items(raw, {"SH001"})
        self.assertEqual(items, [{"poi_id": "SH001", "tip": "适合傍晚散步"}])
        self.assertEqual(dropped, 4)

    def test_suggestion_file_never_touches_pois_csv(self):
        from tools.llm_enrich_pois import suggestion_path

        p = suggestion_path("beijing", "date")
        self.assertEqual(p.name, "llm_suggestions.json")
        self.assertIn("beijing", p.parts)
