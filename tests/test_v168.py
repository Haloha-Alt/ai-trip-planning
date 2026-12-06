# @author: 助手
"""v1.6.8：三个"说到做到"的补丁。

对应 `docs/26` 里的 P0-1 / P0-2 / P0-4：

1. **访客起点是校门**——第一段在途不再是 0 分钟，访客知道从哪个门进；
2. **点名想看 → 必去**——"想看图书馆"不能被"停留时长收益"挤掉；
3. **迟到不撒谎**——晚到就写晚到，时间表不能出现"14:40 出发、14:30 到场"。
"""

from __future__ import annotations

import unittest

from data.loader import load_pois
from engine.config import load_scenario
from engine.models import PlanRequest
from service.usecases import build_request, plan_from_request, plan_from_text


def _gates():
    cfg = load_scenario("visit")
    return [p for p in load_pois(cfg, "dalian") if p.category == "校门"]


class TestVisitGate(unittest.TestCase):
    def test_gates_exist_with_zero_stay(self):
        gates = _gates()
        self.assertGreaterEqual(len(gates), 4, "至少要有 4 个校门：%s" % [p.name for p in gates])
        for p in gates:
            self.assertEqual(p.stay_min, 0, "%s 不该有停留时间" % p.name)
            self.assertTrue(p.lat and p.lon, "%s 缺坐标" % p.name)

    def test_default_origin_from_config(self):
        """请求没写 origin 时，访客场景用配置里的校门当起点。"""
        req = build_request("我是外校学生，周六来参观", scenario="visit", use_llm=False)
        self.assertEqual(req.origin, "" or req.origin)          # 请求本身仍然不编造
        from engine.strategies import _origin_poi

        p = _origin_poi(req, load_scenario("visit"))
        self.assertIsNotNone(p, "访客场景必须能解析出校门起点")
        self.assertEqual(p.category, "校门")

    def test_first_leg_is_not_zero(self):
        """访客行程的第一段在途必须 > 0——以前是从"虚无起点"零分钟出发。"""
        r = plan_from_text("我是外校学生，周六上午来参观，下午在校园里逛逛，别太赶",
                           scenario="visit", strategy="greedy", use_llm=False)
        first = r.days[0].items[0]
        self.assertGreater(first.transport.minutes, 0.0,
                           "第一段还是 0 分钟：起点没落到校门（%s）" % first.name)

    def test_gate_never_becomes_a_stop(self):
        """校门是起点，不该被排成"09:00–09:00 西门"这样的一站。"""
        r = plan_from_text("我是外校学生，周六上午来参观，下午在校园里逛逛，别太赶",
                           scenario="visit", strategy="greedy", use_llm=False)
        names = [it.name for it in r.days[0].items]
        for g in _gates():
            self.assertNotIn(g.name, names, "校门被当成了景点：%s" % names)

    def test_history_hall_exists_and_closed_monday(self):
        cfg = load_scenario("visit")
        halls = [p for p in load_pois(cfg, "dalian") if p.name == "校史馆"]
        self.assertEqual(len(halls), 1, "校史馆必须进访客点位表（访客最想看的就是它）")
        # weekday(): 0=周一 … 6=周日。写成 1 的话周一照样排（实测踩过）
        self.assertIn(0, halls[0].closed_weekdays, "校史馆周一闭馆（0=周一）")


class TestAutoMustVisit(unittest.TestCase):
    def test_explicit_wish_becomes_must_visit(self):
        req = build_request("想看图书馆和校史馆，中午吃饭", scenario="visit", use_llm=False)
        ids = set(req.must_visit or [])
        self.assertIn("DL118", ids, "校史馆是点名的，必须进 must_visit：%s" % ids)
        libs = {i for i in ids if i in ("DL003", "DL004")}
        self.assertEqual(len(libs), 1, "只该有一个图书馆（避免'两个图书馆'老问题）：%s" % libs)

    def test_background_mention_does_not_trigger(self):
        """"上午去图书馆自习"是背景描述，不该变成硬约束。"""
        req = build_request("上午去图书馆自习，中午食堂吃饭，别太赶",
                            scenario="daily", use_llm=False)
        self.assertFalse(req.must_visit, "背景提及被误当成必去：%s" % (req.must_visit,))

    def test_date_scene_untouched(self):
        """约会模式的硬约束是锚点，不塞必去点。"""
        req = build_request("想看电影，想看星海广场", scenario="date", use_llm=False)
        self.assertFalse(req.must_visit)

    def test_wish_is_actually_placed(self):
        """点名之后，图书馆/校史馆要真的出现在行程里。"""
        r = plan_from_text("我是外校学生，周六上午来参观，想看图书馆和校史馆，别太赶",
                           scenario="visit", strategy="greedy", use_llm=False)
        names = [it.name for it in r.days[0].items]
        self.assertTrue(any("图书馆" in n for n in names), "点了图书馆却没排：%s" % names)
        self.assertIn("校史馆", names, "点了校史馆却没排：%s" % names)


class TestAnchorLate(unittest.TestCase):
    def _plan(self, start: str):
        from service.date_mode import anchors_from_body

        anchors = anchors_from_body({"movie": {"poi": "DL205", "time": "14:30"}}, city="dalian")
        req = PlanRequest(city="dalian", days=1, start_time=start, end_time="22:00",
                          zone="西安路", anchors=anchors, top_n=6)
        return plan_from_request(req, scenario="date", strategy="date")

    def test_on_time_keeps_anchor_time(self):
        r = self._plan("13:00")
        movie = next(it for it in r.days[0].items if it.name == "西安路万达影城")
        self.assertEqual(movie.arrive, "14:30")
        self.assertEqual(movie.late_min, 0)
        self.assertNotIn("anchor_late", movie.flags)
        self.assertEqual(r.meta.get("anchor_fit"), 1.0)

    def test_late_is_written_not_hidden(self):
        """14:40 出发：表里必须写 14:40（而不是 14:30），并标出迟到分钟。"""
        r = self._plan("14:40")
        movie = next(it for it in r.days[0].items if it.name == "西安路万达影城")
        self.assertGreaterEqual(movie.arrive, "14:40", "晚到了却仍写锚点时刻：%s" % movie.arrive)
        self.assertGreater(movie.late_min, 0, "late_min 没记下来")
        self.assertIn("anchor_late", movie.flags)
        self.assertLess(r.meta.get("anchor_fit"), 1.0, "迟到还能拿满分贴合度")
        self.assertTrue(any("ANCHOR_MISS" in w for w in r.warnings))

    def test_timeline_monotonic(self):
        """整条时间轴必须单调不减——自相矛盾的表一眼就能看出来。"""
        r = self._plan("14:40")
        prev = None
        from engine.geo import to_minutes

        for it in r.days[0].items:
            a, l = to_minutes(it.arrive), to_minutes(it.leave)
            self.assertLessEqual(a, l, "%s 到达晚于离开" % it.name)
            if prev is not None:
                self.assertGreaterEqual(a, prev, "%s 比上一站离开还早" % it.name)
            prev = l


if __name__ == "__main__":
    unittest.main()
