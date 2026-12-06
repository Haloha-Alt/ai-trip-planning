# @author: 助手
# @since: 2026-11-08
"""把 `coord-picker` 导出的 `picked_coords.csv` 合回 POI 表。

输入：`poi_id,name,lat,lon` —— **GCJ-02**（高德底图点出来的就是 GCJ-02，
正好是 `pois*.csv` 的口径，所以这里不做任何坐标转换）。

写完把 `source` 标成 `survey`（人工点选），`source_date` 记今天，
前端就不会再把这些点画成"待核实"的虚线圈了。

用法
----
    .venv\\Scripts\\python.exe tools\\apply_picked_coords.py --file "%USERPROFILE%\\Downloads\\picked_coords.csv"
    .venv\\Scripts\\python.exe tools\\apply_picked_coords.py --file ... --apply

改完记得重拉受影响步行边（脚本会把位移 > 50 米的点列出来）：

    .venv\\Scripts\\python.exe tools\\amap_matrix.py --city dalian --mode walk --max-km 2.0
"""

from __future__ import annotations

import argparse
import csv
import datetime
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.coord import out_of_china        # noqa: E402
from engine.geo import haversine_km          # noqa: E402

TARGETS = ("pois.csv", "pois_date.csv")


def _read(path: Path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        r = csv.DictReader(f)
        return list(r.fieldnames or []), list(r)


def _write(path: Path, fields, rows) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="合并人工点选的坐标")
    ap.add_argument("--file", required=True, help="coord-picker 导出的 picked_coords.csv")
    ap.add_argument("--city", default="dalian")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--source-label", default="survey", help="写回 source 列的值")
    args = ap.parse_args(argv)

    src = Path(args.file).expanduser()
    if not src.exists():
        print("找不到 %s —— 先在 coord-picker 页面点「导出」" % src)
        return 2
    _, picked = _read(src)
    if not picked:
        print("文件里没有数据行")
        return 2

    today = datetime.date.today().isoformat()
    by_id = {}
    for r in picked:
        pid = (r.get("poi_id") or "").strip()
        if not pid:
            continue
        try:
            lat, lon = float(r["lat"]), float(r["lon"])
        except (KeyError, TypeError, ValueError):
            print("跳过格式不对的一行：%r" % (r,))
            continue
        if out_of_china(lat, lon):
            print("跳过 %s：坐标不在中国境内（经纬度写反了？%.5f,%.5f）" % (pid, lat, lon))
            continue
        by_id[pid] = (lat, lon)

    moved, hit_total = [], 0
    for fname in TARGETS:
        path = ROOT / "data" / "cities" / args.city / fname
        if not path.exists():
            continue
        fields, rows = _read(path)
        hit = 0
        for r in rows:
            xy = by_id.get(r["poi_id"])
            if not xy:
                continue
            old = (float(r["lat"]), float(r["lon"]))
            d = haversine_km(old[0], old[1], xy[0], xy[1]) * 1000.0
            print("%-6s %-8s %-20s %6.0f m  (%.5f,%.5f) -> (%.5f,%.5f)"
                  % (r["poi_id"], fname, r["name"][:18], d, old[0], old[1], xy[0], xy[1]))
            r["lat"], r["lon"] = "%.6f" % xy[0], "%.6f" % xy[1]
            r["source"] = args.source_label
            r["source_date"] = today
            hit += 1
            if d >= 50:
                moved.append((r["poi_id"], r["name"], d))
        hit_total += hit
        if args.apply and hit:
            bak = path.with_suffix(path.suffix + ".bak")
            if not bak.exists():
                shutil.copy2(path, bak)
            _write(path, fields, rows)

    missing = sorted(set(by_id) - {pid for pid, _, _ in moved}) if moved else []
    print("\n命中 %d 行；位移 ≥50 米 %d 个" % (hit_total, len(moved)))
    if missing:
        print("提示：这些 id 没改到（多半不在 %s 的 POI 表里）：%s"
              % (args.city, ", ".join(missing[:10])))
    print("下一步：.venv\\Scripts\\python.exe tools\\amap_matrix.py --city %s --mode walk --max-km 2.0"
          % args.city)
    if not args.apply:
        print("\n[dry-run] 没写文件。确认后加 --apply。")
    else:
        print("\n已写回，原文件备份为 *.bak。再用 fix 工具跑测试：unittest discover -s tests -t .")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
