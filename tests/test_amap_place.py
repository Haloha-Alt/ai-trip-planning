# @author: 助手
"""POI 检索的"离线安全"测试（v1.6.7）。

这两个函数只用于**核对坐标**，不参与排程。它们的契约很短，但很重要：

1. 没有 Key 时不发请求、返回空表（不能因为"想核对个坐标"就把主流程拖死）；
2. 接口报错（含本项目实测的 `10002 SERVICE_NOT_AVAILABLE`）也只返回空表，不抛异常；
3. 绝不在运行期被调用 —— 规划链路里不该出现网络检索。
"""

from __future__ import annotations

import os
import unittest
from unittest import mock

from data import amap


class TestSearchGraceful(unittest.TestCase):
    def test_no_key_returns_empty_without_network(self):
        with mock.patch.dict(os.environ, {"MAP_API_KEY": ""}):
            self.assertFalse(amap.available())
            with mock.patch.object(amap, "_request") as req:
                self.assertEqual(amap.search_text("星海广场", city="大连"), [])
                self.assertEqual(amap.search_around(38.88, 121.53, "食堂"), [])
                req.assert_not_called()

    def test_api_error_returns_empty(self):
        """高德报错（含 10002）时返回空表，不抛异常。"""
        payload = {"status": "0", "info": "SERVICE_NOT_AVAILABLE", "infocode": "10002"}
        with mock.patch.dict(os.environ, {"MAP_API_KEY": "x" * 32}):
            with mock.patch.object(amap, "_request", return_value=payload):
                self.assertEqual(amap.search_text("星海广场"), [])
                self.assertEqual(amap.search_around(38.88, 121.53, "食堂"), [])

    def test_parse_location_and_skip_broken(self):
        """`location` 是 "经度,纬度"；缺字段或写坏的行直接跳过，不要猜。"""
        payload = {"status": "1", "pois": [
            {"name": "星海广场", "location": "121.583014,38.881223",
             "type": "风景名胜", "address": "沙河口区"},
            {"name": "坏行", "location": ""},
            {"name": "半坏", "location": "abc,def"},
        ]}
        with mock.patch.dict(os.environ, {"MAP_API_KEY": "x" * 32}):
            with mock.patch.object(amap, "_request", return_value=payload):
                hits = amap.search_text("星海广场")
        self.assertEqual(len(hits), 1)
        self.assertAlmostEqual(hits[0]["lat"], 38.881223, places=6)
        self.assertAlmostEqual(hits[0]["lon"], 121.583014, places=6)


if __name__ == "__main__":
    unittest.main()
