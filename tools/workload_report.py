# @author: 甲
# @reviewer: 乙
# @since: 2026-12-04
"""按文件头 `@author` 粗算个人产出 —— 结题报告/PPT 的「产出清单」用。

为什么要这个脚本（结题答辩评分第 4 条要求"量化指标有测量方法"）：
个人工作量不能只写"我参与了"，要有**可重跑**的数字。本脚本的口径：

1. 先读文件头前 5 行的 `@author:`（项目规定的留痕方式，见 `docs/分工与所有权.md`）；
   没有写或写得认不出来的，再按路径兜底（`engine/` 归甲、`web/` 归乙…）。
2. 只数源码 `.py` / `.html` / `.js` / `.css`；数据 `.csv` / `.toml` / `.json`、
   文档 `.md` 各算一列，不混进"代码量"。
3. 跳过 `.git` / `.venv` / `__pycache__` / `outputs` / `_preview` / `_scratch` 等生成物。

跑法：
    .venv\\Scripts\\python.exe -m tools.workload_report
"""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

SKIP_DIRS = {
    ".git", ".venv", "__pycache__", "outputs", "_preview", "_scratch",
    "_backup", "_git_backup_ai-trip-planner", "_ppt_build", ".idea", ".cache",
    "node_modules", ".learnbuddy",
}

CODE_EXT = {".py", ".html", ".js", ".css"}
DATA_EXT = {".csv", ".toml", ".json"}
DOC_EXT = {".md"}

# 路径兜底：文件头没写 @author 时才用
FALLBACK: list[tuple[str, tuple[str, ...]]] = [
    ("乙", ("web/", "ui/", "docs/", "mock/", "README.md",
            "service/food_mode.py", "service/gift_mode.py", "service/night_mode.py",
            "service/family_mode.py", "service/solo_mode.py", "service/life_modes.py",
            "llm/prompts.py")),
    ("甲", ("engine/", "data/", "api/", "eval/", "tools/", "main.py",
            "service/", "llm/", "tests/")),
]
SHARED = ("engine/models.py", "engine/planner.py", "config/", "tests/test_golden.py")


def author_of(p: Path) -> str:
    if p.suffix.lower() != ".py":
        return ""
    try:
        head = p.read_text(encoding="utf-8", errors="ignore").splitlines()[:5]
    except OSError:
        return ""
    for line in head:
        if "@author" in line:
            v = line.split(":", 1)[-1].strip()
            if v in ("甲", "乙", "共同", "助手"):
                return v
            return ""
    return ""


def owner_of(rel: str, declared: str) -> str:
    if declared:
        return declared
    if rel.startswith(SHARED):
        return "共同"
    for who, prefixes in FALLBACK:
        if rel.startswith(prefixes):
            return who
    return "共同"


def walk() -> list[tuple[str, int, str]]:
    out: list[tuple[str, int, str]] = []
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in filenames:
            p = Path(dirpath) / name
            rel = p.relative_to(ROOT).as_posix()
            try:
                with p.open("r", encoding="utf-8", errors="ignore") as f:
                    n = sum(1 for _ in f)
            except OSError:
                continue
            out.append((rel, n, author_of(p)))
    return out


def main() -> None:
    rows = walk()
    buckets: dict[str, dict[str, dict[str, int]]] = {}
    tests: dict[str, int] = {}
    for rel, n, declared in rows:
        who = owner_of(rel, declared)
        if rel.startswith("tests/") and rel.endswith(".py") and rel != "tests/__init__.py":
            tests[who] = tests.get(who, 0) + 1
        ext = Path(rel).suffix.lower()
        kind = "代码" if ext in CODE_EXT else ("数据" if ext in DATA_EXT else ("文档" if ext in DOC_EXT else ""))
        if not kind:
            continue
        b = buckets.setdefault(who, {})
        k = b.setdefault(kind, {"files": 0, "lines": 0})
        k["files"] += 1
        k["lines"] += n

    print("| 归属（按文件头 @author） | 代码文件 | 代码行 | 数据文件 | 数据行 | 文档文件 | 文档行 | 测试文件 |")
    print("|---|---|---|---|---|---|---|---|")
    for who in ("甲", "乙", "共同", "助手"):
        b = buckets.get(who, {})
        c, d, m = b.get("代码", {}), b.get("数据", {}), b.get("文档", {})
        print("| %s | %d | %d | %d | %d | %d | %d | %d |" % (
            who, c.get("files", 0), c.get("lines", 0),
            d.get("files", 0), d.get("lines", 0),
            m.get("files", 0), m.get("lines", 0),
            tests.get(who, 0),
        ))
    grand = sum(k.get("lines", 0) for b in buckets.values() for k in b.values())
    print("\n合计（代码+数据+文档行）：%d 行；测试文件：%d 个" % (
        grand, sum(tests.values())))


if __name__ == "__main__":
    main()
