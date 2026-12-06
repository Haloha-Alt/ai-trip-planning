# @author: 助手
"""用外部锚点校正 POI 坐标（v1.6.7，"地图定位不准"的数据侧修法）。

背景
----
`pois*.csv` 里 `source=seed` 的点是建库时手填的近似值，实测有 200～1700 米偏差
（见 docs/16）。这些点画在高德卫星图上就会"落到隔壁楼"。

做法
----
1. 锚点写在 `data/cities/<city>/coord_anchors.csv`：`poi_id` + 第三方来源的
   **WGS-84** 坐标（本项目用 OSM，楼栋 way 的中心点）。
2. 本脚本把 WGS-84 **转换成 GCJ-02** 再写回 —— 因为 POI 表和高德底图都是 GCJ-02
   口径，不转换就会引入约 450 米的系统偏移（这正是本次 bug 的根因之一）。
3. 默认 dry-run，只打印"改前/改后/位移"；加 `--apply` 才落盘（先备份 .bak）。

用法
----
    .venv\\Scripts\\python.exe tools\\fix_seed_coords.py --city dalian
    .venv\\Scripts\\python.exe tools\\fix_seed_coords.py --city dalian --apply

改完坐标必须重拉受影响的步行边（位移 > 50 米那些点相关的边）：
    .venv\\Scripts\\python.exe tools\\amap_matrix.py --city dalian --mode walk --max-km 2.0
"""

from __future__ import annotations

import argparse
import csv
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.coord import wgs84_to_gcj02          # noqa: E402
from engine.geo import haversine_km              # noqa: E402

TARGET_FILES = ("pois.csv", "pois_date.csv")


def _read_csv(path: Path) -> tuple[list[str], list[dict]]:
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        r = csv.DictReader(f)
        return list(r.fieldnames or []), list(r)


def _write_csv(path: Path, fields: list[str], rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)


def load_anchors(city: str) -> dict[str, dict]:
    p = ROOT / "data" / "cities" / city / "coord_anchors.csv"
    if not p.exists():
        return {}
    _, rows = _read_csv(p)
    out = {}
    for r in rows:
        pid = (r.get("poi_id") or "").strip()
        if pid:
            out[pid] = r
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="用 coord_anchors.csv 校正 POI 坐标")
    ap.add_argument("--city", default="dalian")
    ap.add_argument("--apply", action="store_true", help="真正写回 CSV（默认只预览）")
    ap.add_argument("--threshold-m", type=float, default=50.0,
                    help="位移超过多少米才算'需要重拉边'，只影响提示")
    args = ap.parse_args(argv)

    anchors = load_anchors(args.city)
    if not anchors:
        print("没有 data/cities/%s/coord_anchors.csv，先补锚点" % args.city)
        return 2

    print("锚点 %d 条；目标文件 %s\n" % (len(anchors), ", ".join(TARGET_FILES)))
    moved: list[tuple[str, str, float]] = []
    touched: dict[str, int] = {}

    for fname in TARGET_FILES:
        path = ROOT / "data" / "cities" / args.city / fname
        if not path.exists():
            continue
        fields, rows = _read_csv(path)
        hit = 0
        for r in rows:
            a = anchors.get((r.get("poi_id") or "").strip())
            if not a:
                continue
            old_lat, old_lon = float(r["lat"]), float(r["lon"])
            new_lat, new_lon = wgs84_to_gcj02(float(a["lat_wgs84"]), float(a["lon_wgs84"]))
            d = haversine_km(old_lat, old_lon, new_lat, new_lon) * 1000.0
            print("%-6s %-14s %-22s %8.0f m  (%.5f,%.5f) -> (%.5f,%.5f)"
                  % (r["poi_id"], fname, r["name"][:20], d, old_lat, old_lon,
                     new_lat, new_lon))
            r["lat"], r["lon"] = "%.6f" % new_lat, "%.6f" % new_lon
            r["source"] = a.get("source") or "osm"
            r["source_date"] = a.get("source_date") or ""
            hit += 1
            if d >= args.threshold_m:
                moved.append((r["poi_id"], r["name"], d))
        touched[fname] = hit
        if args.apply and hit:
            bak = path.with_suffix(path.suffix + ".bak")
            if not bak.exists():
                shutil.copy2(path, bak)
            _write_csv(path, fields, rows)

    print("\n各文件命中：%s" % touched)
    print("位移 ≥ %.0f 米的点（这些点相关的边要在高德里重拉）：" % args.threshold_m)
    for pid, name, d in moved:
        print("  %-6s %-24s %6.0f m" % (pid, name, d))

    if not args.apply:
        print("\n[dry-run] 没有写文件。确认无误后加 --apply。")
    else:
        print("\n已写回，原文件备份为 *.bak")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
