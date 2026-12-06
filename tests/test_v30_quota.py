# @author: 甲
# @since: 2026-11-07
"""v3.0 / C4：配额默认关闭、开启后 429、看板脱敏。"""

from __future__ import annotations

import os
import unittest
from contextlib import contextmanager

from api.routes import ROUTES, dispatch
from service import quota
from tests._io import RUN as TMP_RUN, TMP

BODY = {"query": "去图书馆自习", "scenario": "daily",
        "strategy": "stub", "no_llm": True}


@contextmanager
def _env(name: str, value: str | None):
    """只动一个环境变量。

    不用 mock.patch.dict：本机 os.environ 里有个 >32KB 的变量，
    patch.dict 退出时 in_dict.update(original) 会抛 ValueError。
    """
    old = os.environ.get(name)
    if value is None:
        os.environ.pop(name, None)
    else:
        os.environ[name] = value
    try:
        yield
    finally:
        if old is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = old


class TestQuota(unittest.TestCase):
    def setUp(self):
        # 配额状态不写项目 .cache/quota/：换成临时根目录下的唯一文件
        self._old_path_for = quota._path_for
        quota._path_for = lambda day: TMP / ("dsh_quota_%s_%s.json" % (TMP_RUN, day))
        quota.reset_for_tests()

    def tearDown(self):
        quota.reset_for_tests()
        quota._path_for = self._old_path_for

    def test_disabled_by_default(self):
        """不设 DAILY_QUOTA 时，dispatch 的行为与 2.0 逐字一致。"""
        with _env("DAILY_QUOTA", None):
            self.assertFalse(quota.enabled())
            st, p = dispatch("POST", "/api/plan", {}, BODY)
            self.assertEqual(st, 200)
            self.assertTrue(p.get("ok"))
            self.assertEqual(quota.usage_report()["today_calls"], 0)

    def test_registered_usage_endpoint(self):
        self.assertIn(("GET", "/api/usage"), [(m, p) for m, p, _ in ROUTES])
        st, p = dispatch("GET", "/api/usage", {}, {})
        self.assertEqual(st, 200)
        self.assertIn("per_day", p)
        self.assertIn("per_user", p)
        self.assertEqual(len(p["per_day"]), 7)

    def test_limit_returns_429(self):
        with _env("DAILY_QUOTA", "2"), _env("ACCESS_CODE", ""):
            a = dispatch("POST", "/api/plan", {"user": "alice"}, BODY)
            b = dispatch("POST", "/api/plan", {"user": "alice"}, BODY)
            c = dispatch("POST", "/api/plan", {"user": "alice"}, BODY)
            self.assertEqual(a[0], 200)
            self.assertEqual(b[0], 200)
            self.assertEqual(c[0], 429)
            self.assertTrue(c[1].get("quota_exceeded"))
            self.assertIn("上限", c[1]["error"])
            self.assertEqual(c[1]["quota"], {"limit": 2, "used": 2,
                                             "date": quota.usage_report()["today"]})
            rep = quota.usage_report()
            self.assertEqual(rep["today_calls"], 2)

    def test_users_are_independent(self):
        with _env("DAILY_QUOTA", "1"):
            self.assertEqual(dispatch("POST", "/api/plan", {"user": "a"}, BODY)[0], 200)
            self.assertEqual(dispatch("POST", "/api/plan", {"user": "a"}, BODY)[0], 429)
            self.assertEqual(dispatch("POST", "/api/plan", {"user": "b"}, BODY)[0], 200)

    def test_read_and_export_paths_not_counted(self):
        with _env("DAILY_QUOTA", "1"):
            self.assertEqual(dispatch("POST", "/api/plan", {"user": "x"}, BODY)[0], 200)
            # 已经用满配额，但读接口与导出仍可用
            self.assertEqual(dispatch("GET", "/api/health", {"user": "x"}, {})[0], 200)
            self.assertEqual(dispatch("GET", "/api/usage", {"user": "x"}, {})[0], 200)
            self.assertEqual(dispatch("POST", "/api/export", {"user": "x"}, {})[0] != 429, True)

    def test_invite_code_never_leaks(self):
        """看板只给短哈希，邀请码原文不能出现在响应里。"""
        with _env("DAILY_QUOTA", "5"):
            dispatch("POST", "/api/plan", {"code": "SECRET-INVITE-9527"}, BODY)
            st, rep = dispatch("GET", "/api/usage", {}, {})
            raw = repr(rep)
            self.assertNotIn("SECRET-INVITE-9527", raw)
            self.assertTrue(any(k.startswith("u-") for k in rep["per_user"]))


if __name__ == "__main__":
    unittest.main()
