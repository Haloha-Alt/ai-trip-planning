# -*- coding: utf-8 -*-
"""把 data/cities/dalian/campus3d.json 转成页面用的 web/campus3d/campus3d-data.js。

用途：在 `web/campus3d/editor.html` 里描完楼 → 导出 campus3d.json → 覆盖
`data/cities/dalian/campus3d.json` → 跑这条命令，3D 页面就换成你描的轮廓。

    .venv\\Scripts\\python.exe tools\\campus3d_to_web.py
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "data" / "cities" / "dalian" / "campus3d.json"
OUT = ROOT / "web" / "campus3d" / "campus3d-data.js"


def main() -> None:
    data = json.loads(SRC.read_text(encoding="utf-8"))
    if data.get("schema") != "campus3d/1" or "buildings" not in data:
        raise SystemExit("不是 campus3d/1 数据：%s" % SRC)
    js = "/* 自动生成，别手改：tools/build_campus3d.py 或 tools/campus3d_to_web.py */\n"
    js += "window.CAMPUS3D_DATA = " + json.dumps(data, ensure_ascii=False, separators=(",", ":")) + ";\n"
    OUT.write_text(js, encoding="utf-8")
    print("ok  %d 栋楼 → %s（%.1f KB）" % (len(data["buildings"]), OUT, OUT.stat().st_size / 1024))


if __name__ == "__main__":
    main()
