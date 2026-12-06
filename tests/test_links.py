# @author: 助手
# @since: 2026-11-23
"""v4.5 可点链接：官方预约入口 + 三平台搜索直达。

验收口径（对应需求「某些功能要能给链接」）：
1. 社交链接是**确定性**的搜索直达：关键词 = 地点 + 城市/校名，URL 已编码；
2. 官方入口只来自 visitor_guide.json 里人工核实过的 url，没有就不给；
3. 网页 / 对话 / 导出（Markdown · HTML · ICS）拿的是同一份链接；
4. 问「怎么预约入校」时对话直接给渠道与网址，不排行程、不编入口。

跑法：python -m unittest tests.test_links -v
"""

import unittest

from api.routes import dispatch
from engine.models import PlanRequest
from engine.planner import plan
from service import links
from service.dto import to_api_dict
from service.exporters import to_html_single, to_ics, to_markdown


def _visit_plan():
    return plan(PlanRequest(city="dalian", start_time="09:00", end_time="17:00",
                            top_n=3, date="2026-11-23"),
                scenario="visit", strategy="greedy")


class TestLinkBuilding(unittest.TestCase):
    def test_keyword_has_place_and_no_duplicate(self):
        self.assertEqual(links.keyword("伯川图书馆", "大连理工大学"),
                         "大连理工大学 伯川图书馆")
        # 地名里已经含城市名时不再重复
        self.assertEqual(links.keyword("大连理工大学校史馆", "大连理工大学"),
                         "大连理工大学校史馆")
        self.assertEqual(links.keyword("  ", "大连"), "")

    def test_media_links_are_three_encoded_urls(self):
        ms = links.media_links("星海广场", "大连")
        self.assertEqual([m["kind"] for m in ms],
                         ["bilibili", "douyin", "xiaohongshu"])
        self.assertTrue(ms[0]["url"].startswith("https://search.bilibili.com/all?keyword="))
        self.assertTrue(ms[1]["url"].startswith("https://www.douyin.com/search/"))
        self.assertTrue(ms[2]["url"].startswith("https://www.xiaohongshu.com/search_result?keyword="))
        for m in ms:
            self.assertNotIn(" ", m["url"], "关键词必须编码，不能留裸空格")
            self.assertIn("%E5%A4%A7%E8%BF%9E", m["url"], "中文按 UTF-8 百分号编码")

    def test_empty_name_gives_no_links(self):
        self.assertEqual(links.media_links("", "大连"), [])

    def test_detail_only_when_http(self):
        self.assertEqual(links.detail_links(""), [])
        self.assertEqual(links.detail_links("javascript:alert(1)"), [])
        self.assertEqual(links.detail_links("https://example.edu.cn/p")[0]["kind"], "detail")

    def test_return_station_is_skipped(self):
        class _It:
            name = "返回学校"
            url = ""
            flags = ["return"]

        self.assertEqual(links.item_links(_It(), "大连"), [])

    def test_city_place_strips_campus_suffix(self):
        self.assertEqual(links.city_place("dalian"), "大连理工大学")
        self.assertEqual(links.city_place("fudan"), "复旦大学")
        self.assertEqual(links.city_place(""), "")


class TestDtoLinks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.resp = _visit_plan()
        cls.api = to_api_dict(cls.resp)

    def test_every_item_has_three_media_links(self):
        items = [it for d in self.api["days"] for it in (d["items"] or [])]
        self.assertTrue(items)
        for it in items:
            kinds = [x["kind"] for x in it["links"]]
            self.assertIn("bilibili", kinds)
            self.assertIn("douyin", kinds)
            self.assertIn("xiaohongshu", kinds)

    def test_entry_links_point_at_verified_system(self):
        entry = self.api["links"]["entry"]
        self.assertTrue(entry, "大连访客事实层应给出官方入口")
        self.assertTrue(any(e["url"].startswith("https://vehall.dlut.edu.cn")
                            for e in entry), entry)
        self.assertEqual(self.api["links"]["guide"], "/guide.html?city=dalian")


class TestExportsCarryLinks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.resp = _visit_plan()
        cls.md = to_markdown(cls.resp)
        cls.html = to_html_single(cls.resp)
        cls.ics = to_ics(cls.resp)

    def test_markdown_has_media_and_entry_section(self):
        self.assertIn("[B站](https://search.bilibili.com", self.md)
        self.assertIn("[小红书](https://www.xiaohongshu.com", self.md)
        self.assertIn("## 官方入口（校外预约 / 入校）", self.md)
        self.assertIn("[打开入口](https://vehall.dlut.edu.cn", self.md)

    def test_html_links_are_anchors(self):
        self.assertIn('<a href="https://search.bilibili.com', self.html)
        self.assertIn('<a href="https://vehall.dlut.edu.cn', self.html)
        self.assertIn('rel="noopener noreferrer"', self.html)

    def test_ics_description_contains_links(self):
        self.assertIn("链接：B站 https://search.bilibili.com", self.ics)


class TestGuideApiLinks(unittest.TestCase):
    def test_guide_channels_and_spots_have_links(self):
        status, body = dispatch("GET", "/api/guide", {"city": "dalian"}, None)
        self.assertEqual(status, 200)
        guide = body["guide"]
        urls = [c.get("url", "") for c in guide["entry"]["channels"]]
        self.assertTrue(any(u.startswith("https://vehall.dlut.edu.cn") for u in urls), urls)
        self.assertTrue(guide.get("spots"))
        for s in guide["spots"]:
            self.assertEqual(len(s["links"]), 3, "每个点位给三个平台链接")
        self.assertTrue(body["links"]["entry"])


class TestLinksApi(unittest.TestCase):
    """「其他功能」页的数据源：/api/links（点位直达，不生成行程）。"""

    def test_spots_carry_three_platform_links(self):
        status, body = dispatch("GET", "/api/links", {"city": "dalian", "limit": "6"}, None)
        self.assertEqual(status, 200)
        self.assertEqual(len(body["spots"]), 6)
        self.assertEqual(body["place"], "大连理工大学")
        for s in body["spots"]:
            self.assertEqual([x["kind"] for x in s["links"]],
                             ["bilibili", "douyin", "xiaohongshu"], s)
            self.assertIn("%E5%A4%A7%E8%BF%9E", s["links"][0]["url"])

    def test_skip_office_categories_and_dedupe(self):
        _status, body = dispatch("GET", "/api/links", {"city": "dalian", "limit": "12"}, None)
        cats = {s["category"] for s in body["spots"]}
        self.assertFalse(cats & {"教学楼", "快递", "打印", "宿舍", "医疗"}, cats)
        names = [s["name"] for s in body["spots"]]
        self.assertEqual(len(names), len(set(names)), "同一点位不许出现两次")

    def test_unknown_city_is_400_not_silent_fallback(self):
        status, body = dispatch("GET", "/api/links", {"city": "no_such_city"}, None)
        self.assertEqual(status, 400)
        self.assertFalse(body["ok"])

    def test_limit_is_clamped(self):
        _s, body = dispatch("GET", "/api/links", {"city": "dalian", "limit": "999"}, None)
        self.assertLessEqual(len(body["spots"]), 30)
        _s, body = dispatch("GET", "/api/links", {"city": "dalian", "limit": "bad"}, None)
        self.assertGreater(len(body["spots"]), 0)


class TestChatEntryHelp(unittest.TestCase):
    def test_entry_question_returns_channels_and_links(self):
        from service.agent import chat

        out = chat("校外怎么预约入校", use_llm=False)
        self.assertIn("i大工", out["reply"])
        self.assertIn("vehall.dlut.edu.cn", out["reply"])
        self.assertTrue(out.get("links", {}).get("entry"))

    def test_photo_question_is_not_hijacked(self):
        from service.agent import _is_entry_question

        self.assertTrue(_is_entry_question("怎么预约入校"))
        self.assertTrue(_is_entry_question("校外预约"))
        self.assertFalse(_is_entry_question("帮我排个明天下午的行程"))


if __name__ == "__main__":
    unittest.main()
