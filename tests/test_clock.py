# @author: 助手
# @since: 2026-12-04
"""v4.10 标准时间校准：取 RTT 最小的样本；全失败如实报告未校准。

不联网：NTP 查询全部 mock 掉。
"""

import unittest
from unittest import mock

from api.routes import dispatch
from service import clock


class TestClock(unittest.TestCase):
    def setUp(self):
        clock._CACHE.update(at=0.0, data=None)

    def test_picks_lowest_rtt(self):
        def fake(host, timeout=0.8):
            if host == "ntp.aliyun.com":
                return {"host": host, "offset_s": 0.30, "rtt_ms": 40.0}
            return {"host": host, "offset_s": 9.00, "rtt_ms": 900.0}

        with mock.patch.object(clock, "_query", side_effect=fake):
            out = clock.sync(force=True)
        self.assertTrue(out["synced"])
        self.assertEqual(out["source"], "ntp:ntp.aliyun.com")
        self.assertEqual(out["offset_s"], 0.3)
        self.assertEqual(out["samples"], 3)

    def test_all_sources_fail_is_honest(self):
        with mock.patch.object(clock, "_query", side_effect=OSError("blocked")):
            out = clock.sync(force=True)
        self.assertFalse(out["synced"])
        self.assertEqual(out["source"], "server-clock")
        self.assertIn("blocked", out["error"])

    def test_cached_within_ttl(self):
        with mock.patch.object(clock, "_query", return_value={
                "host": "ntp.aliyun.com", "offset_s": 0.1, "rtt_ms": 20.0}) as q:
            clock.sync(force=True)
            clock.sync()
        self.assertEqual(q.call_count, 3, "第二次应命中缓存，不再取样")

    def test_api_returns_offset_and_iso(self):
        info = {"synced": True, "offset_s": 1.25, "source": "ntp:test",
                "rtt_ms": 12.0, "checked_at": "2026-12-04T19:00:00"}
        with mock.patch.object(clock, "sync", return_value=info), \
             mock.patch.object(clock, "now_epoch", return_value=1764800000.5):
            status, body = dispatch("GET", "/api/time", {}, None)
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(body["offset_ms"], 1250)
        self.assertTrue(body["synced"])
        self.assertIn("epoch_ms", body)


if __name__ == "__main__":
    unittest.main()
