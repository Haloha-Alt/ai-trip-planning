# @author: 甲
# @since: 2026-11-07
"""v3.0 / D6：规则路径性能基准（进 CI）。

跑法：
    python -m tools.bench                    # P95 超 300ms 就非零退出
    python -m tools.bench --p95 500         # 慢机器放宽门槛
    python -m tools.bench --runs 100        # 多跑几轮取分位数

口径：**只量离线规则路径**（stub 策略，no_llm，无网络），
因为这是"断网可演示"承诺的那条路径，也是唯一能稳定复现的。
LLM 路径受网关波动影响，不进门槛，只单独报一个参考值。
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from time import perf_counter

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.models import PlanRequest          # noqa: E402
from engine.planner import plan                # noqa: E402

REPORT = ROOT / "eval" / "bench.json"
DEFAULT_P95_MS = 300.0

# 代表性输入：覆盖单日/多日/换城市/必去点/极短时间窗
QUERIES = [
    PlanRequest(days=1, top_n=4, interests=["自习"], raw_query="上午去图书馆自习"),
    PlanRequest(days=1, top_n=4, daily_budget=50, raw_query="中午食堂吃饭"),
    PlanRequest(days=2, top_n=5, raw_query="两天，第一天自习第二天逛逛"),
    PlanRequest(days=1, top_n=4, city="beijing", raw_query="在北京逛一天"),
    PlanRequest(days=1, top_n=3, must_visit=["伯川图书馆"], raw_query="必须去图书馆"),
    PlanRequest(days=1, start_time="09:00", end_time="10:00", top_n=2,
                raw_query="只有一小时"),
]


def _pct(xs: list[float], p: float) -> float:
    if not xs:
        return 0.0
    s = sorted(xs)
    return s[min(len(s) - 1, max(0, int(round(p * (len(s) - 1)))))]


def measure(runs: int) -> list[float]:
    # 预热：把 CSV / 注册表 / 场景配置都灌进缓存，避免首轮 IO 混进分位数
    for q in QUERIES:
        plan(q, scenario="daily", strategy="stub")

    out: list[float] = []
    for i in range(runs):
        q = QUERIES[i % len(QUERIES)]
        t0 = perf_counter()
        plan(q, scenario="daily", strategy="stub")
        out.append((perf_counter() - t0) * 1000)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="规则路径性能基准")
    ap.add_argument("--runs", type=int, default=60)
    ap.add_argument("--p95", type=float, default=DEFAULT_P95_MS)
    args = ap.parse_args(argv)

    xs = measure(max(1, args.runs))
    p50, p95, worst = _pct(xs, 0.5), _pct(xs, 0.95), max(xs)
    report = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "runs": len(xs),
        "queries": len(QUERIES),
        "strategy": "stub",
        "p50_ms": round(p50, 3),
        "p95_ms": round(p95, 3),
        "max_ms": round(worst, 3),
        "threshold_ms": args.p95,
        "passed": p95 <= args.p95,
    }
    try:
        REPORT.parent.mkdir(parents=True, exist_ok=True)
        REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                          encoding="utf-8")
    except OSError:
        pass

    print("规则路径 %d 次：P50 %.1f ms · P95 %.1f ms · 最慢 %.1f ms（门槛 %.0f ms）" % (
        len(xs), p50, p95, worst, args.p95))
    print("报告：%s" % REPORT)
    if not report["passed"]:
        print("[FAIL] P95 超门槛，先查是不是把 IO 塞进了 plan()")
        return 1
    print("[PASS] 规则路径性能达标")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
