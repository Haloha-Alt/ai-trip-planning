# @author: 甲
# @since: 2026-12-06
"""数字口径检查：答辩文档里不许再出现旧测试数。

规则：
- 旧数字 685 / 720 / 726 / 737 一旦出现就报错；
- 例外：同一行含「历史 / 当时 / 散落 / 旧文档 / 以前 / → / 中间值」——这些是演进记录；
- 关键文档必须出现当前值 740；
- `eval/results.md` 必须是 33×6 = 198 行。

跑法：
    .venv\\Scripts\\python.exe -m tools.check_numbers
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STALE = ("685", "720", "726", "737")
EXEMPT = ("历史", "当时", "散落", "旧文档", "以前", "→", "中间值")
CURRENT = "740"

FILES = [
    ROOT / "README.md",
    ROOT / "docs" / "44-答辩前的功能取舍与叙事建议.md",
    ROOT / "docs" / "45-结题答辩对照与4分钟视频脚本.md",
    ROOT / "docs" / "数字口径.md",
    *sorted((ROOT / "docs" / "submission").glob("*.md")),
]
REQUIRED = [
    ROOT / "README.md",
    ROOT / "docs" / "submission" / "课程报告.md",
    ROOT / "docs" / "submission" / "答辩讲稿.md",
    ROOT / "docs" / "submission" / "演示视频脚本.md",
    ROOT / "docs" / "submission" / "交付对照表.md",
    ROOT / "docs" / "submission" / "产出清单-沈志文.md",
]


def main() -> int:
    issues: list[str] = []

    for p in FILES:
        if not p.exists():
            continue
        rel = p.relative_to(ROOT).as_posix()
        for no, line in enumerate(p.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
            if any(x in line for x in EXEMPT):
                continue
            for old in STALE:
                if re.search(r"(?<!\d)%s(?!\d)" % old, line):
                    issues.append("%s:%d 出现旧数字 %s：%s" % (rel, no, old, line.strip()[:70]))

    for p in REQUIRED:
        if not p.exists():
            issues.append("缺少关键文档：%s" % p.relative_to(ROOT).as_posix())
            continue
        if CURRENT not in p.read_text(encoding="utf-8", errors="ignore"):
            issues.append("%s 没有写当前值 %s" % (p.relative_to(ROOT).as_posix(), CURRENT))

    results = ROOT / "eval" / "results.md"
    if results.exists():
        rows = sum(1 for line in results.read_text(encoding="utf-8").splitlines()
                   if line.startswith("| case_"))
        if rows != 198:
            issues.append("eval/results.md 用例行数 %d，应为 33×6=198" % rows)

    if issues:
        print("发现 %d 处数字口径问题：" % len(issues))
        for x in issues[:40]:
            print("  -", x)
        return 1
    print("数字口径一致：%d 个文档，当前值 %s，评测 198 行" % (len(FILES), CURRENT))
    return 0


if __name__ == "__main__":
    sys.exit(main())
