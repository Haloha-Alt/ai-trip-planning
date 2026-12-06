# @author: 助手
# @since: 2026-11-22
"""v3.9 验收修正：把课程要求里"写了但没做到"的四件事钉住。

对照 `docs/需求说明书.md`：
1. 任务书第 1 条：输入要收集**日期 / 人数 / 出发地 / 预算口径**，且预算要按口径折算；
2. 任务书第 4 条：要支持**晚到**调整，并在调整后**重新检查全部约束**；
3. 挑战项：要区分**硬性限制与偏好**（提示里能看出来）；
4. 命令行与网页两个入口要能拿到同样的输入项。

这些测试全部离线、可复现。
"""

from __future__ import annotations

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class TestLateAdjustment(unittest.TestCase):
    def _plan(self):
        from engine.models import PlanRequest
        from engine.planner import plan

        return plan(PlanRequest(city="dalian", top_n=3, start_time="08:00",
                                end_time="18:00", interests=["自习"]))

    def test_shift_start_moves_whole_day(self):
        from engine.adjust import shift_start

        base = self._plan()
        self.assertTrue(base.days[0].items, "前提：原行程非空")
        out = shift_start(base, 60)
        self.assertEqual(out.request.start_time, "09:00")
        self.assertEqual(out.meta["late"]["minutes"], 60)
        self.assertEqual(out.meta["late"]["from"], "08:00")
        self.assertTrue(any("[调整]" in w for w in out.warnings))
        self.assertEqual(len(out.days[0].items), len(base.days[0].items))
        # 每一站都整体后移 60 分钟（没有锚点时这是"晚到"的直接表现）
        for a, b in zip(base.days[0].items, out.days[0].items):
            from engine.geo import to_minutes

            self.assertEqual(to_minutes(b.arrive) - to_minutes(a.arrive), 60,
                             "%s 没有后移 60 分钟" % a.name)

    def test_early_is_negative_and_works(self):
        from engine.adjust import shift_start

        base = self._plan()
        out = shift_start(base, -30)
        self.assertEqual(out.request.start_time, "07:30")
        self.assertEqual(out.meta["late"]["minutes"], -30)

    def test_anchors_do_not_move_when_late(self):
        """电影开场是外部硬时刻：晚到只能"迟到"，不能把电影往后挪。"""
        from engine.adjust import shift_start
        from service.usecases import build_request, plan_from_request

        req = build_request("下午一点出发，看电影", scenario="date",
                            overrides={"city": "dalian", "start_time": "13:00",
                                       "zone": "西安路",
                                       "anchors": [{"poi": "DL205", "time": "14:30"}]},
                            use_llm=False)
        base = plan_from_request(req, scenario="date", strategy="date")
        out = shift_start(base, 120)          # 13:00 → 15:00，电影 14:30 一定迟到
        movie = [it for it in out.days[0].items if it.poi_id == "DL205"]
        self.assertTrue(movie, "重排后锚点还在行程里：%s"
                        % [i.name for i in out.days[0].items])
        self.assertEqual(out.request.anchors[0]["time"], "14:30",
                         "锚点时刻本身不能被改：%s" % out.request.anchors)
        from engine.geo import to_minutes

        self.assertGreater(to_minutes(movie[0].arrive), to_minutes("14:30"),
                           "迟到时 arrive 应是**实际到达**，不能假装 14:30 到了")
        self.assertGreater(movie[0].late_min, 0,
                           "晚到却没标迟到：%s" % movie[0].late_min)
        self.assertTrue(any("ANCHOR_MISS" in w or "晚" in w for w in out.warnings),
                        out.warnings)

    def test_rule_parser_units(self):
        from llm.adjust import parse_shift

        cases = {
            "我晚到半小时": 30,
            "推迟一刻钟": 15,
            "晚到20分钟": 20,
            "我晚到两个小时": 120,
            "提前 30 分钟": -30,
            "早到一刻钟": -15,
            "我晚到": None,
            "删掉第2站": None,
        }
        for text, want in cases.items():
            self.assertEqual(parse_shift(text), want, text)

    def test_adjust_route_accepts_natural_language_late(self):
        from api.routes import dispatch

        status, body = dispatch("POST", "/api/adjust", {}, {
            "query": "上午去图书馆自习，中午食堂吃饭",
            "scenario": "daily", "city": "dalian",
            "instruction": "我晚到半小时", "no_llm": True})
        self.assertEqual(status, 200, body)
        plan = body["plan"]
        from engine.geo import to_hhmm, to_minutes

        before = body["before"]["request"]["start_time"]
        want = to_hhmm(to_minutes(before) + 30)
        self.assertEqual(plan["request"]["start_time"], want,
                         "没按晚到 30 分钟重排：%s → %s"
                         % (before, plan["request"]["start_time"]))
        self.assertIn("late", plan["meta"], "meta 里没有晚到留痕")
        self.assertTrue(any("调整" in w for w in plan["warnings"]), plan["warnings"])


class TestBudgetBasis(unittest.TestCase):
    def test_group_budget_is_normalized_to_per_person(self):
        from engine.models import PlanRequest
        from engine.planner import plan

        out = plan(PlanRequest(city="dalian", top_n=4, start_time="09:00",
                               end_time="18:00", daily_budget=400,
                               travelers=4, budget_basis="group"))
        b = out.meta.get("budget") or {}
        self.assertEqual(b.get("input"), 400.0)
        self.assertEqual(b.get("basis"), "group")
        self.assertEqual(b.get("per_person"), 100.0)
        self.assertEqual(out.request.daily_budget, 100.0,
                         "引擎内部必须按人均比较")

    def test_same_budget_same_result_in_both_bases(self):
        """总额 400 / 4 人 与 人均 100 必须是**同一份行程**（口径折算正确）。"""
        from engine.models import PlanRequest
        from engine.planner import plan

        group = plan(PlanRequest(city="dalian", top_n=4, start_time="09:00",
                                 end_time="18:00", daily_budget=400,
                                 travelers=4, budget_basis="group"))
        person = plan(PlanRequest(city="dalian", top_n=4, start_time="09:00",
                                  end_time="18:00", daily_budget=100,
                                  travelers=4, budget_basis="per_person"))
        self.assertEqual([i.poi_id for i in group.days[0].items],
                         [i.poi_id for i in person.days[0].items])

    def test_single_person_group_budget_is_unchanged(self):
        from engine.models import PlanRequest
        from engine.planner import plan

        out = plan(PlanRequest(city="dalian", daily_budget=100,
                               travelers=1, budget_basis="group"))
        self.assertNotIn("budget", out.meta, "一个人时总额=人均，不该多写一节")


class TestInputsAcrossEntries(unittest.TestCase):
    def test_cli_collects_required_fields(self):
        from main import build_parser, make_request

        args = build_parser().parse_args([
            "--city", "dalian", "--date", "2026-11-24", "--travelers", "2",
            "--origin", "西门", "--budget", "300", "--budget-basis", "group",
            "--late", "30", "--start", "08:00",
        ])
        req = make_request(args)
        self.assertEqual(req.date, "2026-11-24")
        self.assertEqual(req.travelers, 2)
        self.assertEqual(req.origin, "西门")
        self.assertEqual(req.daily_budget, 300)
        self.assertEqual(req.budget_basis, "group")
        self.assertEqual(req.start_time, "08:30", "晚到 30 分钟没有后移出发时刻")

    def test_web_form_has_required_inputs(self):
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        for el in ("tripDate", "travelers", "origin", "budgetBasis"):
            self.assertIn('id="%s"' % el, html, "网页表单缺 %s" % el)
        for key in ("ov.date", "ov.travelers", "ov.origin", "ov.budget_basis"):
            self.assertIn(key, html, "collect() 没有把 %s 发上去" % key)

    def test_warnings_distinguish_hard_and_soft(self):
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        self.assertIn("[硬约束]", html)
        self.assertIn("[提示]", html)
        self.assertIn("TIME_WINDOW", html)


if __name__ == "__main__":
    unittest.main()
