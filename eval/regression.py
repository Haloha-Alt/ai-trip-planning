# @author: 甲
# @since: 2026-11-07
"""v3.0 / B6：评测回归门槛。

跑法（项目根目录）：

    python -m eval.regression --update     # 首次/主动调基线时生成 eval/baseline.json
    python -m eval.regression              # CI 里跑：劣化超阈值就非零退出

判三条，任一不过就 exit 1：
  1. 用例数不能比基线少（防误删 mock/*.json）
  2. 每个策略的平均总分相对基线劣化 >5%（默认）→ 拒绝
  3. **dp 的平均在途必须 ≤ greedy / two_opt**（B4 的可证明上界不能被改坏）

阈值是评测口径而非业务参数，用 --tolerance 调；不写死在场景配置里。
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from eval.baseline import DEFAULT_CASE_DIR, run  # noqa: E402

BASELINE_FILE = ROOT / "eval" / "baseline.json"
THRESHOLD_FILE = ROOT / "eval" / "thresholds.md"
DEFAULT_TOLERANCE = 0.05

# run() 返回的列，见 eval.baseline.COLUMNS
C_CASE, C_STRATEGY, C_STOPS, C_COST, C_STAY, C_TRAVEL = 0, 1, 2, 3, 4, 5
C_OVERALL, C_WARNINGS = 12, 13


def aggregate(rows: list[list]) -> dict[str, dict[str, float]]:
    out: dict[str, dict[str, float]] = {}
    for r in rows:
        s = str(r[C_STRATEGY])
        a = out.setdefault(s, {"overall": 0.0, "travel": 0.0,
                               "warnings": 0.0, "n": 0.0})
        a["overall"] += float(r[C_OVERALL])
        a["travel"] += float(r[C_TRAVEL])
        a["warnings"] += float(r[C_WARNINGS])
        a["n"] += 1
    for a in out.values():
        n = a["n"] or 1
        a["overall"] = round(a["overall"] / n, 6)
        a["travel"] = round(a["travel"] / n, 6)
        a["warnings"] = round(a["warnings"] / n, 6)
    return out


def write_thresholds(cur: dict, base: dict, case_count: int,
                     tolerance: float, problems: list[str]) -> None:
    lines = [
        "# 评测回归门槛",
        "",
        "> 由 `python -m eval.regression` 自动生成，不要手改。",
        "> 用例数 %d，相对劣化容忍 %.0f%%；基线见 `eval/baseline.json`。" % (
            case_count, tolerance * 100),
        "",
        "| 策略 | 平均总分 | 基线总分 | 变化 | 平均在途(min) | 判定 |",
        "|---|---|---|---|---|---|",
    ]
    for s in sorted(cur):
        c = cur[s]["overall"]
        b = base.get(s, {}).get("overall")
        delta = "" if b is None else "%+.2f%%" % ((c - b) / b * 100 if b else 0)
        ok = "FAIL" if any(s in p for p in problems) else "PASS"
        lines.append("| %s | %.4f | %s | %s | %.1f | %s |" % (
            s, c, "—" if b is None else "%.4f" % b, delta or "—",
            cur[s]["travel"], ok))
    lines += ["", "## 硬门槛", "",
              "- 用例数不得减少",
              "- 平均总分相对基线劣化 > %.0f%% 即失败" % (tolerance * 100),
              "- `dp` 平均在途 ≤ `greedy` 且 ≤ `two_opt`（精确解上界）",
              ""]
    if problems:
        lines += ["## 本次失败", ""] + ["- " + p for p in problems] + [""]
    THRESHOLD_FILE.write_text("\n".join(lines), encoding="utf-8")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="评测回归门槛")
    ap.add_argument("--scenario", default=None)
    ap.add_argument("--cases", default=str(DEFAULT_CASE_DIR))
    ap.add_argument("--tolerance", type=float, default=DEFAULT_TOLERANCE)
    ap.add_argument("--update", action="store_true", help="把当前结果写为基线")
    args = ap.parse_args(argv)

    case_dir = Path(args.cases)
    if not case_dir.is_absolute():
        case_dir = ROOT / case_dir
    case_count = len(list(case_dir.glob("*.json")))

    rows = run(args.scenario, case_dir)
    if not rows:
        print("[FAIL] 没有评测结果")
        return 1
    cur = aggregate(rows)

    if args.update:
        payload = {
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "scenario": args.scenario or "默认",
            "case_count": case_count,
            "strategies": cur,
        }
        BASELINE_FILE.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8")
        print("已写入基线：%s（%d 用例，%d 策略）" % (
            BASELINE_FILE, case_count, len(cur)))
        write_thresholds(cur, cur, case_count, args.tolerance, [])
        return 0

    if not BASELINE_FILE.exists():
        print("[FAIL] 没有基线文件，先跑：python -m eval.regression --update")
        return 1
    base_payload = json.loads(BASELINE_FILE.read_text(encoding="utf-8"))
    base = base_payload.get("strategies", {})

    problems: list[str] = []
    if case_count < int(base_payload.get("case_count", 0)):
        problems.append("用例数从 %s 降到 %d" % (
            base_payload.get("case_count"), case_count))

    for s, a in cur.items():
        b = base.get(s, {}).get("overall")
        if b is None:
            print("[warn] 新策略 %s 没有基线，跳过总分比较" % s)
            continue
        if b > 0 and (b - a["overall"]) / b > args.tolerance:
            problems.append("%s 平均总分 %.4f 相对基线 %.4f 劣化 >%.0f%%" % (
                s, a["overall"], b, args.tolerance * 100))

    if "dp" in cur:
        for peer in ("greedy", "two_opt"):
            if peer in cur and cur["dp"]["travel"] > cur[peer]["travel"] + 1e-6:
                problems.append("dp 平均在途 %.1f 高于 %s %.1f（精确解上界被破坏）" % (
                    cur["dp"]["travel"], peer, cur[peer]["travel"]))

    write_thresholds(cur, base, case_count, args.tolerance, problems)

    print("用例 %d 个，策略 %d 个，容忍 %.0f%%" % (
        case_count, len(cur), args.tolerance * 100))
    for s in sorted(cur):
        print("  %-8s 总分 %.4f  在途 %.1f min" % (
            s, cur[s]["overall"], cur[s]["travel"]))
    if problems:
        for p in problems:
            print("[FAIL] " + p)
        print("门槛表：%s" % THRESHOLD_FILE)
        return 1
    print("[PASS] 全部回归门槛通过；门槛表：%s" % THRESHOLD_FILE)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
