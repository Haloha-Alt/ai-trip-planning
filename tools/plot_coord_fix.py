# @author: 助手
# @since: 2026-11-08
"""把坐标校正画成一张 SVG：灰圈=改前，实心=改后，细线=位移。

用途
----
1. 视觉复核：一张图上就能看出"这些点到底挪没挪对方向"；
2. 答辩/文档配图：比表格更直观，且完全离线生成（不依赖任何绘图库）。

用法
----
    .venv\\Scripts\\python.exe tools\\plot_coord_fix.py --city dalian
    # 默认对比 pois.csv 与 pois.csv.bak，输出 docs/坐标校正对比.svg
"""

from __future__ import annotations

import argparse
import csv
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
W, H, PAD = 900, 620, 60


def _read(path: Path) -> dict[str, dict]:
    if not path.exists():
        return {}
    with path.open(encoding="utf-8-sig", newline="") as f:
        return {r["poi_id"]: r for r in csv.DictReader(f)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="坐标校正前后对比图")
    ap.add_argument("--city", default="dalian")
    ap.add_argument("--files", default="pois.csv,pois_date.csv",
                    help="要比对哪些 POI 表（各自找同名 .bak 作为改前）")
    ap.add_argument("--out", default="")
    args = ap.parse_args(argv)

    base = ROOT / "data" / "cities" / args.city
    moved = []
    for fname in [x.strip() for x in args.files.split(",") if x.strip()]:
        now_p, old_p = base / fname, base / (fname + ".bak")
        if not now_p.exists() or not old_p.exists():
            continue
        now, old = _read(now_p), _read(old_p)
        for pid, cur in now.items():
            o = old.get(pid)
            if not o:
                continue
            a = (float(o["lat"]), float(o["lon"]))
            b = (float(cur["lat"]), float(cur["lon"]))
            if abs(a[0] - b[0]) < 1e-6 and abs(a[1] - b[1]) < 1e-6:
                continue
            moved.append((pid, cur["name"], a, b))
    if not moved:
        print("没有发生过位移的点（先留一份 .bak 才比得出来）")
        return 0

    lats = [v[0] for _, _, a, b in moved for v in (a, b)]
    lons = [v[1] for _, _, a, b in moved for v in (a, b)]
    min_lat, max_lat = min(lats), max(lats)
    min_lon, max_lon = min(lons), max(lons)
    kx = math.cos((min_lat + max_lat) / 2 * math.pi / 180)
    span_x = max((max_lon - min_lon) * kx, 1e-6)
    span_y = max(max_lat - min_lat, 1e-6)
    scale = min((W - 2 * PAD) / span_x, (H - 2 * PAD - 40) / span_y)
    off_x = (W - span_x * scale) / 2
    off_y = (H - 40 - span_y * scale) / 2 + 20

    def X(lon):
        return off_x + (lon - min_lon) * kx * scale

    def Y(lat):
        return H - off_y - (lat - min_lat) * scale

    s = ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d" '
         'font-family="system-ui,-apple-system,\'Microsoft YaHei\',sans-serif">' % (W, H, W, H),
         '<rect width="%d" height="%d" fill="#fbfcfe"/>' % (W, H),
         '<text x="%d" y="34" font-size="17" font-weight="600" fill="#1f2328">'
         '坐标校正前后对比 · %s</text>' % (PAD, args.city),
         '<text x="%d" y="54" font-size="12" fill="#6b7280">'
         '灰圈 = 校正前（建库手填），实心 = 校正后（第三方楼栋记录 → GCJ-02 口径），细线 = 位移 '
         '· 共 %d 个点</text>' % (PAD, len(moved))]

    for pid, name, a, b in moved:
        s.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="#9ca3af" '
                 'stroke-width="1.2" stroke-dasharray="4 3"/>'
                 % (X(a[1]), Y(a[0]), X(b[1]), Y(b[0])))

    for pid, name, a, b in moved:
        s.append('<circle cx="%.1f" cy="%.1f" r="6" fill="none" stroke="#9ca3af" stroke-width="1.6"/>'
                 % (X(a[1]), Y(a[0])))

    for pid, name, a, b in moved:
        x, y = X(b[1]), Y(b[0])
        s.append('<circle cx="%.1f" cy="%.1f" r="5" fill="#2563eb"/>' % (x, y))
        s.append('<text x="%.1f" y="%.1f" font-size="11" fill="#1f2328" '
                 'stroke="#fbfcfe" stroke-width="3" paint-order="stroke">%s</text>'
                 % (x + 8, y - 6, name[:14]))
        s.append('<text x="%.1f" y="%.1f" font-size="10" fill="#6b7280" '
                 'stroke="#fbfcfe" stroke-width="3" paint-order="stroke">%s</text>'
                 % (x + 8, y + 7, pid))

    s.append('<text x="%d" y="%d" font-size="11" fill="#6b7280">'
             '投影：等距 + 按纬度余弦压缩经度，只表示相对位置</text>' % (PAD, H - 16))
    s.append("</svg>")

    out = Path(args.out) if args.out else ROOT / "docs" / "坐标校正对比.svg"
    out.write_text("\n".join(s), encoding="utf-8")
    print("已写出 %s（%d 个点）" % (out.relative_to(ROOT), len(moved)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
