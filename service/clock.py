# @author: 助手
# @since: 2026-12-04
"""标准时间校准：给"放票倒计时"一个可信的基准。

为什么需要它
------------
《群报数竞速提交工具》那篇总结里最值钱的一条经验是：
**看起来晚了 4 秒，其实是本机时钟快了 4.6 秒**。
任何"到点抢"的功能，第一步都不是点得快，而是**知道现在几点**。

所以这里只做一件小事：向 NTP 取样，算出本机/服务器时钟相对标准时间的偏差，
缓存 5 分钟；拿不到就如实退回服务器时钟，绝不假装校准成功。

边界：只读时间，不碰任何报名/票务平台，不绕过任何校验。
"""

from __future__ import annotations

import socket
import struct
import threading
import time
from datetime import datetime
from typing import Any

# NTP 报文：LI/VN/Mode = 0x1b（客户端），后 47 字节 0
NTP_PACKET = b"\x1b" + 47 * b"\x00"
NTP_DELTA = 2208988800          # 1900-01-01 到 1970-01-01 的秒数
HOSTS = ("ntp.aliyun.com", "cn.pool.ntp.org", "time.windows.com")

_CACHE: dict[str, Any] = {"at": 0.0, "data": None}
_LOCK = threading.Lock()
TTL = 300.0


def _query(host: str, timeout: float = 0.8) -> dict[str, Any]:
    """一次 NTP 取样：offset = 服务器时间 − 本机时间（秒）。"""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(timeout)
    try:
        t0 = time.time()
        s.sendto(NTP_PACKET, (host, 123))
        data, _ = s.recvfrom(48)
        t3 = time.time()
    finally:
        s.close()
    if len(data) < 48:
        raise OSError("NTP 应答太短")
    parts = struct.unpack("!12I", data)
    seconds = parts[10] - NTP_DELTA
    fraction = parts[11] / 2 ** 32
    server = seconds + fraction
    # 简化版 NTP 偏移：假设往返对称，用 (t0+t3)/2 作为本机取时中点
    return {"host": host, "offset_s": server - (t0 + t3) / 2.0,
            "rtt_ms": round((t3 - t0) * 1000.0, 1)}


def sync(force: bool = False, ttl: float = TTL) -> dict[str, Any]:
    """多源取样，取 RTT 最小的那个；全失败则明确报告"未校准"。"""
    with _LOCK:
        now = time.time()
        if not force and _CACHE["data"] and (now - _CACHE["at"]) < ttl:
            return dict(_CACHE["data"])

        samples: list[dict[str, Any]] = []
        errors: list[str] = []
        for host in HOSTS:
            try:
                samples.append(_query(host))
            except Exception as e:              # noqa: BLE001 - 单个时间源失败不影响其他
                errors.append("%s:%s(%s)" % (host, type(e).__name__, e))

        if samples:
            best = min(samples, key=lambda x: x["rtt_ms"])
            data = {
                "synced": True,
                "offset_s": round(best["offset_s"], 3),
                "source": "ntp:" + best["host"],
                "rtt_ms": best["rtt_ms"],
                "samples": len(samples),
                "checked_at": datetime.now().isoformat(timespec="seconds"),
            }
        else:
            data = {
                "synced": False,
                "offset_s": 0.0,
                "source": "server-clock",
                "rtt_ms": None,
                "samples": 0,
                "error": "；".join(errors) or "没有可用的时间源",
                "checked_at": datetime.now().isoformat(timespec="seconds"),
            }
        _CACHE["at"] = now
        _CACHE["data"] = data
        return dict(data)


def now_epoch() -> float:
    """校准后的当前时间（epoch 秒）。未校准时就返回服务器时钟。"""
    info = sync()
    return time.time() + float(info.get("offset_s") or 0.0)


def now_iso() -> str:
    return datetime.fromtimestamp(now_epoch()).isoformat(timespec="seconds")
