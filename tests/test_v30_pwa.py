# @author: 甲
# @since: 2026-11-07
"""v3.0 / D1+D2：PWA 静态资源能被标准库兜底服务器正确送出去。

浏览器对这几个文件很挑：.webmanifest 不是 application/manifest+json 就不认，
sw.js 没有 JS MIME / Service-Worker-Allowed 就注册不上。
"""

from __future__ import annotations

import asyncio
import json
import unittest
from pathlib import Path

from api.asgi_min import build_min_app

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"


def _get(path: str) -> tuple[int, dict[str, str], bytes]:
    """把一次 GET 喂给 ASGI 兜底应用，返回 (status, headers, body)。"""
    sent = {"status": 0, "headers": [], "body": b""}

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(msg):
        if msg["type"] == "http.response.start":
            sent["status"] = msg["status"]
            sent["headers"] = [(k.decode(), v.decode()) for k, v in msg.get("headers", [])]
        elif msg["type"] == "http.response.body":
            sent["body"] += msg.get("body", b"")

    scope = {"type": "http", "method": "GET", "path": path,
             "query_string": b"", "headers": []}
    asyncio.run(build_min_app()(scope, receive, send))
    return sent["status"], dict(sent["headers"]), sent["body"]


class TestPwaAssets(unittest.TestCase):
    def test_manifest_is_valid_and_served(self):
        status, headers, body = _get("/manifest.webmanifest")
        self.assertEqual(status, 200)
        self.assertIn("application/manifest+json", headers.get("content-type", ""))
        m = json.loads(body.decode("utf-8"))
        self.assertEqual(m["display"], "standalone")
        self.assertEqual(m["start_url"], "/")
        self.assertEqual(len(m["icons"]), 2)

    def test_sw_js_headers(self):
        status, headers, body = _get("/sw.js")
        self.assertEqual(status, 200)
        self.assertIn("javascript", headers.get("content-type", ""))
        self.assertEqual(headers.get("service-worker-allowed"), "/")
        self.assertIn("no-cache", headers.get("cache-control", ""))
        self.assertIn(b"addEventListener('fetch'", body)

    def test_icons_are_real_pngs(self):
        for name in ("icon-192.png", "icon-512.png"):
            with self.subTest(name=name):
                data = (WEB / name).read_bytes()
                self.assertTrue(data.startswith(b"\x89PNG\r\n\x1a\n"))
                self.assertGreater(len(data), 100)

    def test_index_keeps_pwa_hooks(self):
        html = (WEB / "index.html").read_text(encoding="utf-8")
        self.assertIn('rel="manifest"', html)
        self.assertIn('id="offlineBar"', html)
        self.assertIn("@media (max-width:480px)", html)

    def test_path_traversal_still_blocked(self):
        """加了静态资源不能把目录穿越放开来。"""
        status, _, body = _get("/../engine/models.py")
        self.assertEqual(status, 200)
        self.assertIn(b"<!DOCTYPE html>", body)


if __name__ == "__main__":
    unittest.main()
