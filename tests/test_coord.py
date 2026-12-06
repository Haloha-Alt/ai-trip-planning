# @author: 助手
"""坐标系与「我在这里」定位的回归测试（v1.6.7）。

起因：用户反馈"地图定位不准确"。实测发现两类系统性偏差：

1. **坐标系混用**：浏览器 geolocation 给 WGS-84，POI 表与高德底图是 GCJ-02。
   大连两地相距约 450 m —— 足以在商圈边界选错。
2. **参照点选错**：原先用"同商圈所有 POI 的质心"当商圈位置，会被周边
   零散门店拉偏几百米。

下面用**第三方真实点位**（OSM 抓的 WGS-84）对齐**高德实测 POI**（GCJ-02）来钉死
转换实现的正确性：残差应在 30 米内。若哪天有人把算法写错（比如漏掉椭球项），
这条断言会立刻变红。
"""

from __future__ import annotations

import unittest

from engine.coord import gcj02_to_wgs84, out_of_china, wgs84_to_gcj02
from engine.geo import haversine_km


def _m(lat1, lon1, lat2, lon2):
    return haversine_km(lat1, lon1, lat2, lon2) * 1000.0


class TestCoordTransform(unittest.TestCase):
    def test_amap_residual_under_30m(self):
        """OSM(WGS-84) → GCJ-02 应落在高德实测点 30 米内。

        四组独立样本，坐标分别是 OSM 原始值与高德 POI 导出值。
        """
        samples = [
            # (OSM 名称, WGS-84, 高德 GCJ-02)
            ("大工第七食堂", (38.887844, 121.527205), (38.888683, 121.532191)),
            ("中心食堂", (38.878704, 121.517211), (38.879567, 121.522375)),
            ("大连理工大学体育场", (38.876406, 121.525279), (38.877412, 121.530311)),
            ("七七足球场", (38.884208, 121.524274), (38.885063, 121.529332)),
        ]
        for name, wgs, gcj_expect in samples:
            g = wgs84_to_gcj02(*wgs)
            d = _m(g[0], g[1], gcj_expect[0], gcj_expect[1])
            self.assertLess(d, 30.0, "%s 转换后偏了 %.0f 米" % (name, d))

    def test_offset_is_about_450m_in_dalian(self):
        """量级自检：大连的 GCJ-02 偏移就是 400~500 米，不能被写成 0。"""
        wgs = (38.8775, 121.5220)
        g = wgs84_to_gcj02(*wgs)
        d = _m(wgs[0], wgs[1], g[0], g[1])
        self.assertTrue(350 < d < 600, "偏移量 %.0f 米不在预期区间" % d)
        self.assertGreater(g[1], wgs[1])       # 向东偏
        self.assertGreater(g[0], wgs[0])       # 向北偏

    def test_round_trip(self):
        """GCJ → WGS → GCJ 往返误差 < 1 米。"""
        for lat, lon in [(38.8843, 121.5272), (39.9093, 116.3974), (22.5431, 114.0579)]:
            w = gcj02_to_wgs84(lat, lon)
            g = wgs84_to_gcj02(*w)
            self.assertLess(_m(lat, lon, g[0], g[1]), 1.0)

    def test_outside_china_untouched(self):
        self.assertTrue(out_of_china(35.6812, 139.7671))       # 东京
        self.assertEqual(wgs84_to_gcj02(35.6812, 139.7671), (35.6812, 139.7671))
        self.assertFalse(out_of_china(38.88, 121.53))


class TestLocate(unittest.TestCase):
    """「我在这里」：坐标系口径 + 商圈锚点 + 离谱距离不硬推。"""

    def test_coord_system_matters(self):
        """同一处地点：声明 wgs84 与直接给等价 gcj02 必须落到同一个商圈、同样距离。"""
        from service.date_mode import locate

        wgs = (38.8780, 121.5830)                  # 星海广场一带（WGS-84）
        gcj = wgs84_to_gcj02(*wgs)

        a = locate(*wgs, city="dalian", coord="wgs84")
        b = locate(gcj[0], gcj[1], city="dalian", coord="gcj02")
        self.assertEqual(a["zone"], b["zone"])
        self.assertAlmostEqual(a["distance_km"], b["distance_km"], places=2)

    def test_default_is_wgs84(self):
        """不传 coord 时按浏览器口径处理（默认 wgs84），距离应与显式声明一致。"""
        from service.date_mode import locate

        p = (38.8780, 121.5830)
        self.assertEqual(locate(*p, city="dalian")["distance_km"],
                         locate(*p, city="dalian", coord="wgs84")["distance_km"])

    def test_far_point_is_flagged_not_pushed(self):
        """在北京点「我在这里」：要标 far 并给提示，而不是硬说"最近商圈 500 km"。"""
        from service.date_mode import locate

        r = locate(39.9093, 116.3974, city="dalian", coord="wgs84")
        self.assertTrue(r["far"])
        self.assertIn("定位", r["hint"])

    def test_near_point_not_flagged(self):
        from service.date_mode import locate

        r = locate(38.8780, 121.5830, city="dalian")
        self.assertFalse(r["far"])
        self.assertIsNotNone(r["center"])

    def test_bad_coord_name(self):
        from service.date_mode import locate

        with self.assertRaises(ValueError):
            locate(38.88, 121.53, coord="bd09")

    def test_bad_lat_lon_range(self):
        from service.date_mode import locate

        with self.assertRaises(ValueError):
            locate(999.0, 121.53)


class TestVerifiedFlag(unittest.TestCase):
    """坐标可信度要一路透到前端：契约带 source/source_date，DTO 再派生出 verified。

    这条链断过一次：DTO 加字段 → 会话里存的就是 DTO 口径 → 多轮调整
    `PlanResponse.from_dict` 收到不认识的键直接 500。所以两边都要钉住。
    """

    def test_verify_rule(self):
        from service.dto import _verified

        self.assertTrue(_verified("osm", "2026-11-08"))
        self.assertTrue(_verified("amap", "2026-11-03"))
        self.assertFalse(_verified("seed", "2026-11-08"))   # 手填的，有日期也不算
        self.assertFalse(_verified("seed", ""))
        self.assertFalse(_verified("", ""))
        self.assertFalse(_verified("osm", ""))              # 没写核对日期就不算

    def test_map_points_carry_flag(self):
        """to_map_points 必须带上 verified，否则前端没法把两类点画成不一样。"""
        from engine.models import DayPlan, ItineraryItem, PlanRequest, PlanResponse
        from service.dto import to_map_points

        def mk(seq, src, d):
            return ItineraryItem(seq=seq, poi_id="P%d" % seq, name="站%d" % seq,
                                 lat=38.88, lon=121.53, arrive="09:0%d" % seq,
                                 source=src, source_date=d)

        resp = PlanResponse(request=PlanRequest(),
                            days=[DayPlan(day_index=1,
                                          items=[mk(1, "osm", "2026-11-08"),
                                                 mk(2, "seed", "")])])
        pts = to_map_points(resp)
        self.assertEqual([p["verified"] for p in pts], [True, False])
        self.assertEqual([p["source"] for p in pts], ["osm", "seed"])


if __name__ == "__main__":
    unittest.main()
