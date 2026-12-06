# @author: 柯西
"""C9 高校全员上线 + 约会模式直辖市试点的数据回归测试（2026-11-10）。

背景：v3.0 之后注册表里只有大工/清华/哈工大三所高校、约会模式只有大连一个
数据包，网页上"换一所学校 / 换一座城市约会"是空的。本测试锁住这次扩展的
两条底线：

1. C9 九所必须全部 kind=campus 且点位表能加载（≥10 点），坐标物理合理；
2. 北京/上海/天津/重庆四城必须有**自己的**约会数据包（zone/tips 非空、
   类别覆盖吃喝逛看），且沪/津/渝有基础 pois.csv——否则 daily 模式会
   静默回退到大连默认数据（registry 的 fallback 语义），那是隐性借数据。

设计原则照旧：测试只依赖"物理上说得通"，不依赖具体业务数值。
"""

from __future__ import annotations

import csv
import unittest
from pathlib import Path

from data.cities import city_info, list_campuses, list_cities, resolve_city
from data.loader import load_pois
from engine.config import load_scenario

ROOT = Path(__file__).resolve().parents[1]

# C9 联盟九校：清华/北大/复旦/上交/浙大/南大/中科大/哈工大/西交大。
# 大连理工是本项目的默认校区，**不是 C9 成员**；高校下拉共 10 个条目
# （C9 九校 + dalian），所以两个集合要分开写，别再把 dalian 混进 C9。
C9 = ("tsinghua", "pku", "fudan", "sjtu", "zju",
      "nju", "ustc", "hit", "xjtu")
CAMPUS_ALL = C9 + ("dalian",)
DATE_CITIES = ("beijing", "shanghai", "tianjin", "chongqing")
BASIC_NEW_CITIES = ("shanghai", "tianjin", "chongqing")

DATE_CATEGORIES_NEEDED = {"餐饮", "咖啡", "电影"}


def _read_csv(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


class TestC9CampusPackages(unittest.TestCase):
    """C9 九所全部可跑：kind=campus + 点位表非空 + 别名能解析。"""

    def test_all_nine_registered_as_campus(self):
        for key in C9:
            info = city_info(key)
            self.assertIsNotNone(info, "%s 未在注册表登记" % key)
            self.assertEqual(info.kind, "campus", "%s 应为 kind=campus" % key)

    def test_campus_dropdown_lists_all_nine(self):
        for key in C9:
            self.assertIn(key, list_campuses())

    def test_each_campus_pois_loadable(self):
        for key in C9:
            pois = load_pois(load_scenario("visit"), key)
            self.assertGreaterEqual(
                len(pois), 10, "%s 点位表不足 10 个（%d）" % (key, len(pois)))

    def test_manual_packages_have_gate_and_visit_worthy_pois(self):
        """7 所手工包每校至少 1 个校门 + 类型够多，否则访客行程起点都没法排。

        （tsinghua/hit 是高德抓取的存量包，点位口径不同，不在此约束。）
        """
        for key in ("pku", "fudan", "sjtu", "zju", "nju", "ustc", "xjtu"):
            pois = load_pois(load_scenario("visit"), key)
            cats = {p.category for p in pois}
            self.assertTrue(any("校门" in c for c in cats),
                            "%s 缺校门点位，visit 无法从入口出发" % key)
            self.assertTrue(len(cats) >= 3, "%s 点位类型过少" % key)

    def test_seed_source_is_explicit(self):
        """手工精选包必须如实标 seed（前端画虚线圈），不许冒充已核实来源。"""
        for key in ("pku", "fudan", "sjtu", "zju", "nju", "ustc", "xjtu"):
            rows = _read_csv(ROOT / "data" / "campuses" / key / "pois.csv")
            self.assertTrue(rows, "%s pois.csv 为空" % key)
            for r in rows:
                self.assertEqual(r["source"], "seed",
                                 "%s/%s 来源应为 seed" % (key, r["poi_id"]))


class TestMunicipalDatePackages(unittest.TestCase):
    """约会模式直辖市试点：四城各有多少算多少，但必须有且不能借别人的。"""

    def test_four_municipalities_registered(self):
        for key in DATE_CITIES:
            info = city_info(key)
            self.assertIsNotNone(info, "%s 未在注册表登记" % key)
            self.assertNotEqual(info.kind, "campus",
                                "%s 是城市不是高校" % key)

    def test_each_municipality_has_own_date_package(self):
        for key in DATE_CITIES:
            pois = load_pois(load_scenario("date"), key)
            self.assertGreaterEqual(
                len(pois), 12, "%s 约会点位不足 12 个（%d）" % (key, len(pois)))

    def test_date_categories_cover_core_roles(self):
        """约会行程要能吃、能喝、能看场电影——缺一类就排不出像样的一天。"""
        for key in DATE_CITIES:
            pois = load_pois(load_scenario("date"), key)
            cats = {p.category for p in pois}
            missing = DATE_CATEGORIES_NEEDED - cats
            self.assertFalse(
                missing, "%s 约会包缺类别：%s" % (key, "、".join(sorted(missing))))

    def test_date_rows_have_zone_and_tips(self):
        for key in DATE_CITIES:
            rows = _read_csv(ROOT / "data" / "cities" / key / "pois_date.csv")
            for r in rows:
                self.assertTrue((r.get("zone") or "").strip(),
                                "%s/%s 缺 zone" % (key, r["poi_id"]))
                self.assertTrue((r.get("tips") or "").strip(),
                                "%s/%s 缺 tips" % (key, r["poi_id"]))

    def test_new_municipalities_have_basic_pois(self):
        """沪/津/渝必须有基础 pois.csv，否则 daily 会静默回退到大连默认数据。"""
        for key in BASIC_NEW_CITIES:
            pois = load_pois(load_scenario("daily"), key)
            self.assertGreaterEqual(
                len(pois), 8, "%s 基础点位不足（%d），daily 会回退" % (key, len(pois)))

    def test_alias_resolution(self):
        cases = {
            "北京大学": "pku", "北大": "pku",
            "复旦": "fudan", "上海交通大学": "sjtu",
            "浙大": "zju", "中科大": "ustc",
            "上海市": "shanghai", "天津市": "tianjin", "重庆市": "chongqing",
        }
        for text, want in cases.items():
            self.assertEqual(resolve_city(text), want,
                             "'%s' 应解析到 %s" % (text, want))

    def test_all_registered_cities_parse(self):
        """注册表里出现的每个 key 都能被 resolve_city 原样命中。"""
        for key in list_cities():
            self.assertEqual(resolve_city(key), key)


class TestChatCityResolution(unittest.TestCase):
    """对话式入口：正文点名的城市/高校要盖过默认城市（docs/29）。"""

    def test_message_city_wins_over_default(self):
        from service.agent import chat

        out = chat("我想去北京大学逛一天，从东门进去", use_llm=False)
        self.assertEqual((out.get("slots") or {}).get("city"), "pku")

    def test_message_city_persists_across_turns(self):
        from service.agent import chat

        r1 = chat("我想去清华大学逛半天", use_llm=False)
        r2 = chat("上午九点出发", session_id=r1.get("session_id", ""),
                  use_llm=False)
        slots = r2.get("slots") or {}
        self.assertEqual(slots.get("city"), "tsinghua")


class TestV32DataCompleteness(unittest.TestCase):
    """v3.2 收口：C9 口径、存量校区实测矩阵、普通城市 visit 不借数据、导览事实层。"""

    def test_dropdown_is_c9_plus_dalian(self):
        keys = set(list_campuses())
        self.assertTrue(set(C9).issubset(keys), "C9 九校必须全部可选")
        self.assertEqual(keys, set(CAMPUS_ALL),
                         "高校下拉应恰好是 C9 九校 + 大连理工（共 10 个）")

    def test_legacy_campuses_have_real_matrix(self):
        """hit / tsinghua 曾只有矩阵路径没有文件，matrix_edges=0 全靠直线估算。"""
        from data.loader import load_matrix
        for key in ("hit", "tsinghua"):
            edges = load_matrix(load_scenario("visit"), key)
            self.assertGreater(len(edges), 0,
                               "%s 缺实测矩阵，路网会退回直线估算" % key)

    def test_city_visit_never_borrows_dalian_campus_pois(self):
        """普通城市 + 访客场景必须读自己的 pois.csv（v3.2 隐性借数据修复）。"""
        from data.loader import _poi_file_for
        for key in DATE_CITIES:
            rel = _poi_file_for(key, load_scenario("visit"))
            self.assertIn(key, Path(rel).parts,
                          "%s / visit 解析到 %s，回退到别人的点位表了" % (key, rel))

    def test_every_destination_has_guide(self):
        """截图根因：没建 visitor_guide.json 时页面只显示『未配置该校的入校须知』。"""
        from llm.guide import load_guide
        for key in list_cities():
            self.assertTrue(load_guide(key),
                            "%s 缺导览须知，用户会看到『未配置』" % key)
