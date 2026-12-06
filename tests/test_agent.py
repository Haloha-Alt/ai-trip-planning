# @author: 助手
"""对话式入口（/api/chat）的测试。

重点不是"模型回得好不好看"，而是三条底线：

1. **模型只能改槽位，改不了数字**：它说 18:00、行程就得是 18:00；
   它编一个不存在的地点，必须被丢掉并留痕（`warnings`）。
2. **没有模型也能用**：未配置 Key 时走规则解析，中文时刻/必去点/返程都认。
3. **会话能续**：第一轮说"两点出发"，第二轮补"六点半看电影"，要合并成一份行程。
"""

from __future__ import annotations

import unittest

from api.routes import dispatch
from service import agent


class FakeClient:
    """假模型：固定吐一份 JSON，用来验证"模型胡说也污染不了行程"。"""

    enabled = True

    def __init__(self, payload):
        self.payload = payload

    def json_chat(self, system, user, **kwargs):
        return self.payload

    def chat(self, system, user, **kwargs):
        return ""


class TestSanitize(unittest.TestCase):
    def test_drops_bad_time_and_fake_poi(self):
        warn: list[str] = []
        out = agent._sanitize(
            {"start_time": "25:99", "end_time": "23:00",
             "must_visit": ["雕塑公园", "火星基地"],
             "anchors": [{"poi": "不存在的影院", "time": "18:05"},
                         {"poi": "西安路万达影城", "time": "18:05", "duration_min": 140}]},
            city="dalian", scenario="date", warn=warn)
        self.assertNotIn("start_time", out, "25:99 不是合法时刻")
        self.assertEqual(out["end_time"], "23:00")
        self.assertEqual(out["must_visit"], ["大连雕塑公园"],
                         "短名要归一成点位表里的全名，编造的地点要被丢掉")
        self.assertEqual(len(out["anchors"]), 1, "不存在的影院不该进锚点")
        self.assertEqual(out["anchors"][0]["duration_min"], 140)
        self.assertTrue(any("25:99" in w for w in warn), warn)
        self.assertTrue(any("火星基地" in w for w in warn), warn)

    def test_whitelist_only(self):
        warn: list[str] = []
        out = agent._sanitize({"days": 99, "pace": "暴走", "seed": 1,
                               "travelers": 3, "daily_budget": "两百"},
                              city="dalian", scenario="daily", warn=warn)
        self.assertEqual(out["days"], 7, "天数要被夹到合法区间")
        self.assertEqual(out["travelers"], 3)
        self.assertNotIn("pace", out)
        self.assertNotIn("daily_budget", out)
        self.assertNotIn("seed", out, "白名单之外的键一律不进引擎")


class TestRulePath(unittest.TestCase):
    def test_chat_without_llm_still_plans(self):
        out = agent.chat("下午大概两点出发，先去雕塑公园，六点半看电影，十一点之前赶回学校",
                         scenario="date", use_llm=False)
        self.assertIn("plan", out, "没有模型也必须排出行程：%s" % out.get("reply"))
        slots = out["slots"]
        self.assertEqual(slots["start_time"], "14:00")
        self.assertEqual(slots["end_time"], "23:00")
        self.assertTrue(slots.get("must_visit"), "点名的地点没记住")
        items = out["plan"]["days"][0]["items"]
        self.assertIn("雕塑公园", items[0]["name"])
        self.assertIn("return", items[-1].get("flags") or [], "没说返程就少了一段回学校")

    def test_merge_across_turns(self):
        sid = ""
        a = agent.chat("下午两点出发", scenario="daily", use_llm=False)
        sid = a["session_id"]
        b = agent.chat("六点半要看电影，十一点前回学校", session_id=sid,
                       scenario="date", use_llm=False)
        self.assertEqual(b["session_id"], sid)
        slots = b["slots"]
        self.assertEqual(slots["start_time"], "14:00", "第一轮的时间丢了")
        self.assertTrue(slots.get("anchors"), "第二轮的场次没进来")
        self.assertEqual(b["plan"]["request"]["start_time"], "14:00")

    def test_empty_message_asks(self):
        out = agent.chat("", scenario="daily", use_llm=False)
        self.assertNotIn("plan", out)
        self.assertTrue(out["reply"])


class TestModelPath(unittest.TestCase):
    def test_model_cannot_invent_places(self):
        fake = FakeClient({
            "reply": "好的，下午两点出发，晚上看 18:05 的电影。",
            "slots": {"start_time": "14:00", "end_time": "23:00",
                      "anchors": [{"poi": "外星影院", "time": "18:05"}],
                      "must_visit": ["火星基地"]},
            "ask": "", "ready": True,
        })
        out = agent.chat("下午两点出发，看电影", scenario="date", use_llm=False,
                         model=None) if False else None
        # 直接走"模型轮 + 校验"这段逻辑
        warn: list[str] = []
        clean = agent._sanitize(fake.payload["slots"], "dalian", "date", warn)
        self.assertNotIn("anchors", clean)
        self.assertNotIn("must_visit", clean)
        self.assertTrue(warn)

    def test_ask_when_not_ready(self):
        """模型说"信息不够"时只追问，不排行程 —— 不许拿半截信息瞎排。"""
        payload = {"reply": "还差一个时间。", "slots": {}, "ask": "大概几点出发？",
                   "ready": False}
        import service.agent as A

        orig = A._llm_turn
        A._llm_turn = lambda *a, **k: payload
        try:
            out = A.chat("我想出去玩", scenario="daily", use_llm=True)
        finally:
            A._llm_turn = orig
        self.assertNotIn("plan", out)
        self.assertIn("几点", out["ask"] or out["reply"])


class TestRoute(unittest.TestCase):
    def test_post_chat(self):
        status, payload = dispatch("POST", "/api/chat", {},
                                   {"message": "下午两点出发，六点半看电影，十一点前回学校",
                                    "scenario": "date", "no_llm": True})
        self.assertEqual(status, 200, payload)
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["session_id"])
        self.assertIn("plan", payload)
        self.assertTrue(payload["plan"]["days"][0]["items"])

    def test_missing_message(self):
        status, payload = dispatch("POST", "/api/chat", {}, {})
        self.assertEqual(status, 400)
        self.assertFalse(payload["ok"])



class TestRevision(unittest.TestCase):
    """改主意（v1.6.13）：「电影改八点」「删掉第2站」要就地重排并标出差异。"""

    PROMPT = "下午两点出发，先去雕塑公园，六点半看电影，十一点前回学校"

    def setUp(self):
        # 会话落盘改到临时根目录：只读工作区/沙箱里也能复现"改主意"
        from service import session as S
        from tests._io import TMP as _TMP
        self._old_dir = S.SESSION_DIR
        self._old_prune = S._prune_locked
        S.SESSION_DIR = _TMP
        S._prune_locked = lambda now: None

    def tearDown(self):
        from service import session as S
        S.SESSION_DIR = self._old_dir
        S._prune_locked = self._old_prune

    def _first(self):
        return agent.chat(self.PROMPT, scenario="date", use_llm=False)

    def test_time_revision_keeps_anchor(self):
        a = self._first()
        items0 = a["plan"]["days"][0]["items"]
        cinema0 = [i for i in items0 if "影城" in i["name"] or "CGV" in i["name"]]
        self.assertTrue(cinema0, "第一版里应该有影院：%s" % [i["name"] for i in items0])
        b = agent.chat("电影改八点", session_id=a["session_id"],
                       scenario="date", use_llm=False)
        items = b["plan"]["days"][0]["items"]
        cinemas = [i for i in items if i["poi_id"] == cinema0[0]["poi_id"]]
        self.assertEqual(len(cinemas), 1, "锚点被排了两次：%s" % [i["name"] for i in items])
        self.assertEqual(cinemas[0]["arrive"], "20:00",
                         "「改八点」应落在 20:00（原场次 18:30），而不是 08:00")
        self.assertTrue(b["diff"], "改完要给差异")

    def test_drop_station_keeps_single_return(self):
        a = self._first()
        b = agent.chat("删掉第2站", session_id=a["session_id"],
                       scenario="date", use_llm=False)
        items = b["plan"]["days"][0]["items"]
        returns = [i for i in items if "return" in (i.get("flags") or [])]
        self.assertEqual(len(returns), 1, "返程段重复了：%s" % [i["name"] for i in items])
        self.assertFalse([w for w in b["warnings"] if "DUPLICATE" in w], b["warnings"])
        self.assertTrue(any(d["kind"] == "removed" for d in b["diff"]),
                        "删站要在差异里体现：%s" % b["diff"])

    def test_revision_without_plan_does_not_crash(self):
        out = agent.chat("电影改八点", scenario="date", use_llm=False)
        self.assertNotIn("plan", out, "没有上一版行程时不该硬排一份新的")
        self.assertTrue(out["reply"])

    def test_end_time_revision(self):
        a = self._first()
        b = agent.chat("回学校改十点半", session_id=a["session_id"],
                       scenario="date", use_llm=False)
        self.assertEqual(b["slots"]["end_time"], "22:30")
        tail = b["plan"]["days"][0]["items"][-1]
        self.assertLessEqual(tail["arrive"], "22:30")


class TestCityGuard(unittest.TestCase):
    """v3.5：提了不支持的目的地要如实说，不能拿默认城市硬排。

    实测踩过（2026-11-15 截图）：用户说"去秦皇岛看景点"，秦皇岛不在
    注册表里 → resolve_city 返回 None → 静默拿默认城市 dalian 排了
    一版校园行程。宁可如实说"排不了"，也不要拿错城市的行程糊弄。
    """

    def test_unsupported_city_gets_honest_reply(self):
        out = agent.chat("我先去秦皇岛的一些景点看看，再给我安排一些行程",
                         use_llm=False)
        self.assertNotIn("plan", out, "不支持的城市不该硬排行程")
        self.assertIn("秦皇岛", out["reply"])
        self.assertIn("大连", out["reply"], "要列出支持的目的地")

    def test_unsupported_city_via_model_slot(self):
        """规则正则没抓到（句式不含"去XX"）时，模型给的 city 槽位也要兜住。"""
        import service.agent as A

        orig = A._llm_turn
        A._llm_turn = lambda *a, **k: {"reply": "好的", "slots": {"city": "秦皇岛"},
                                       "ask": "", "ready": True}
        try:
            out = A.chat("秦皇岛有什么好玩的？帮我排一下", scenario="daily",
                         use_llm=True)
        finally:
            A._llm_turn = orig
        self.assertNotIn("plan", out)
        self.assertIn("秦皇岛", out["reply"])

    def test_poi_name_is_not_a_city(self):
        """当前城市的点位（星海广场）不能被当成"不支持的城市"拦下。"""
        out = agent.chat("下午两点出发，去星海广场看看，安排一下行程",
                         scenario="daily", use_llm=False)
        self.assertIn("plan", out, "点位名不该被拦：%s" % out.get("reply"))

    def test_supported_city_not_blocked(self):
        out = agent.chat("我去上海玩，下午两点出发", scenario="daily",
                         use_llm=False)
        self.assertIn("plan", out)
        self.assertEqual(out["plan"].get("city"), "shanghai",
                         "支持的城市要正常切换过去")

    def test_sanitize_city_normalized(self):
        warn: list[str] = []
        out = agent._sanitize({"city": "大连"}, "dalian", "daily", warn)
        self.assertEqual(out["city"], "dalian", "中文城市名要归一成 key")
        out2 = agent._sanitize({"city": "秦皇岛"}, "dalian", "daily", warn)
        self.assertNotIn("city", out2, "认不出的城市不能进槽位")
        self.assertEqual(out2.get("_unknown_city"), "秦皇岛")
        self.assertTrue(any("秦皇岛" in w for w in warn))


class FakeFreeClient:
    """自由探索用假模型：chat() 返回固定灵感文本（v3.6）。"""

    enabled = True

    def __init__(self, text="蒙德是游戏里的地区，可以去看看取景地灵感……"):
        self.text = text
        self.calls: list[tuple[str, str]] = []

    def chat(self, system, user, **kwargs):
        self.calls.append((system, user))
        return self.text


class TestFreeMode(unittest.TestCase):
    """v3.6 自由探索：引擎不支持的目的地由大模型出灵感建议，必须如实标注。"""

    def setUp(self):
        import service.agent as A
        import service.free_mode as FM

        self._A = A
        self._FM = FM
        self._orig_geo = FM.amap_geocode
        self._orig_wl = FM.weather_line
        self._orig_lc = A.llm_client
        # 默认补丁：地图查不到（蒙德这类虚构地名），不联网
        FM.amap_geocode = lambda addr: None
        FM.weather_line = lambda lat, lon: ""

    def tearDown(self):
        self._FM.amap_geocode = self._orig_geo
        self._FM.weather_line = self._orig_wl
        self._A.llm_client = self._orig_lc

    def test_free_mode_gives_inspiration(self):
        """开关开着 + 模型可用 → 灵感建议 + 未经核实标注，不给 plan。"""
        fake = FakeFreeClient()
        self._A.llm_client = lambda model=None: fake
        out = self._A.chat("去蒙德看看有什么好玩的", scenario="daily",
                           use_llm=True, free_mode=True)
        self.assertTrue(out.get("free"))
        self.assertIn("未经核实", out["reply"])
        self.assertNotIn("plan", out, "自由模式绝不输出引擎行程")
        self.assertTrue(any("蒙德" in w for w in out["warnings"]))
        # 提示词里要如实告诉模型"地图查不到这个地名"
        self.assertTrue(fake.calls, "灵感模型该被调用")
        self.assertIn("查不到", fake.calls[0][1])

    def test_free_mode_without_llm_falls_back(self):
        """no_llm / 模型不可用 → 退回 v3.5 的如实拒绝，不硬排。"""
        out = self._A.chat("去蒙德看看有什么好玩的", scenario="daily",
                           use_llm=False, free_mode=True)
        self.assertNotIn("plan", out)
        self.assertIn("排不了", out["reply"])
        self.assertIn("蒙德", out["reply"])

    def test_free_mode_off_keeps_honest_reply(self):
        """开关没开时，就算模型可用也不走灵感建议。"""
        fake = FakeFreeClient()
        self._A.llm_client = lambda model=None: fake
        out = self._A.chat("去蒙德看看有什么好玩的", scenario="daily",
                           use_llm=True)
        self.assertNotIn("plan", out)
        self.assertIn("排不了", out["reply"])
        self.assertEqual(fake.calls, [], "开关没开时不该调灵感模型")

    def test_free_mode_via_model_slot(self):
        """规则正则漏掉、模型从槽位听出来的目的地，自由模式同样兜住。"""
        A = self._A
        fake = FakeFreeClient("秦皇岛有山海关、北戴河……")
        A.llm_client = lambda model=None: fake
        orig = A._llm_turn
        A._llm_turn = lambda *a, **k: {"reply": "好的", "slots": {"city": "秦皇岛"},
                                       "ask": "", "ready": True}
        try:
            out = A.chat("秦皇岛有什么好玩的？帮我排一下", scenario="daily",
                         use_llm=True, free_mode=True)
        finally:
            A._llm_turn = orig
        self.assertTrue(out.get("free"))
        self.assertIn("未经核实", out["reply"])
        self.assertIn("秦皇岛", out["reply"])

    def test_free_mode_with_geo_facts(self):
        """真实地名检索得到坐标时，事实锚点（地点+天气）要进提示词。"""
        FM = self._FM
        FM.amap_geocode = lambda addr: {"name": "河北省秦皇岛市海港区",
                                        "province": "河北省", "city": "秦皇岛市",
                                        "lat": 39.94, "lon": 119.60}
        FM.weather_line = lambda lat, lon: "明天天气晴，最高 12°C"
        fake = FakeFreeClient("山海关……北戴河……")
        A = self._A
        A.llm_client = lambda model=None: fake
        out = A.chat("去秦皇岛看看有什么好玩的", scenario="daily",
                     use_llm=True, free_mode=True)
        self.assertTrue(out.get("free"))
        joined = "".join(u for _, u in fake.calls)
        self.assertIn("河北省", joined)
        self.assertIn("明天天气晴", joined)
        self.assertNotIn("查不到", joined)
        self.assertTrue(any("未经核实" in w for w in out["warnings"]))

    def test_free_mode_does_not_hijack_supported_city(self):
        """支持的城市（上海）在自由模式下仍走引擎精确排程，不被劫持。"""
        out = self._A.chat("我去上海玩，下午两点出发", scenario="daily",
                           use_llm=False, free_mode=True)
        self.assertIn("plan", out)
        self.assertEqual(out["plan"].get("city"), "shanghai")


if __name__ == "__main__":
    unittest.main()
