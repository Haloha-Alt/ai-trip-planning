# @author: 甲
# @since: 2026-11-07
"""v3.0 / D2：生成 PWA 图标（纯标准库手写 PNG，不引入 Pillow 之类的依赖）。

跑法：`python -m tools.gen_pwa_icons`
产物：web/icon-192.png、web/icon-512.png —— 蓝底 + 白色定位针，
和页面主色 --accent 一致。生成一次即可，文件直接进版本库。
"""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "web"

BLUE = (37, 99, 235)        # --accent
WHITE = (255, 255, 255)


def _inside_round_rect(u: float, v: float, r: float) -> bool:
    """归一化坐标下的圆角矩形（含边界）。"""
    if u < r and v < r:
        return (u - r) ** 2 + (v - r) ** 2 <= r * r
    if u > 1 - r and v < r:
        return (u - (1 - r)) ** 2 + (v - r) ** 2 <= r * r
    if u < r and v > 1 - r:
        return (u - r) ** 2 + (v - (1 - r)) ** 2 <= r * r
    if u > 1 - r and v > 1 - r:
        return (u - (1 - r)) ** 2 + (v - (1 - r)) ** 2 <= r * r
    return True


def _pixel(u: float, v: float) -> tuple[int, int, int, int]:
    if not _inside_round_rect(u, v, 0.22):
        return (0, 0, 0, 0)

    # 定位针：上半是圆，下半是尖三角，中间挖一个蓝点
    head_r = 0.215
    in_head = (u - 0.5) ** 2 + (v - 0.42) ** 2 <= head_r ** 2
    in_tail = (0.42 <= v <= 0.80
               and abs(u - 0.5) <= 0.19 * (0.80 - v) / 0.38)
    if in_head or in_tail:
        if (u - 0.5) ** 2 + (v - 0.42) ** 2 <= 0.085 ** 2:
            return (*BLUE, 255)
        return (*WHITE, 255)
    return (*BLUE, 255)


def _chunk(tag: bytes, data: bytes) -> bytes:
    return (struct.pack(">I", len(data)) + tag + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))


def write_png(size: int, path: Path) -> None:
    raw = bytearray()
    for y in range(size):
        raw.append(0)                       # filter type 0 (None)
        v = (y + 0.5) / size
        for x in range(size):
            u = (x + 0.5) / size
            raw.extend(_pixel(u, v))

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    png = (b"\x89PNG\r\n\x1a\n"
           + _chunk(b"IHDR", ihdr)
           + _chunk(b"IDAT", zlib.compress(bytes(raw), 9))
           + _chunk(b"IEND", b""))
    path.write_bytes(png)
    print("已生成 %s（%d×%d，%d 字节）" % (path.name, size, size, len(png)))


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    for n in (192, 512):
        write_png(n, OUT / ("icon-%d.png" % n))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
