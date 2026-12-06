# @author: 助手
"""数据齐全度体检：目的地 × 业务场景 × 所需文件，一眼看出哪里还是空的。

用法：
    python -m tools.audit_data                 # 打印人读的表格
    python -m tools.audit_data --json         # 机器可读（给 CI / 前端用）
    python -m tools.audit_data --strict       # 有「硬缺口」时退出码 1

为什么要这个工具
----------------
registry.toml 里加一段只是"登记"，不等于"能用"。`data/loader.py` 的
回退语义是「文件不存在就用场景默认数据」，于是会出现一种最危险的假象：
页面上能选到这个城市、也能排出行程，但排的是**大连的点**。
本工具走真实路由函数 `_poi_file_for / _matrix_file_for`，并检查解析出来的
路径是否真的属于该 key，把这种隐性借数据如实标成 FALLBACK。

口径
----
* POI / 矩阵边数都用 `load_pois / load_matrix` 的真实结果，不猜。
* `config/scenarios/demo.toml`、`template.toml` 是骨架/模板，不算业务模式。
* 约会模式只对「城市」有意义；高校条目不建 `pois_date.csv` 是设计，
  标 n/a 且**不调 load_pois**（否则会刷一堆"找不到数据文件"的噪声日志）。
* `visitor_guide.json` 走 `llm/guide.load_guide()`，与页面上「访客速览简报」同源。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from data.cities import city_info, list_campuses, list_cities  # noqa: E402
from data.loader import (  # noqa: E402
    _matrix_file_for, _poi_file_for, clear_cache, load_matrix, load_pois,
)
from engine.config import load_scenario  # noqa: E402
from llm.guide import load_guide  # noqa: E402

BUSINESS_SCENARIOS = (
    "daily", "visit", "date", "commute", "errand", "rainy", "tight-budget",
)
# v3.7 生活模式：按城市建包，没建的城市**不算硬缺口**（页面上会如实说"暂无"），
# 但体检表里要列出来 —— 否则"哪些城市能玩美食模式"只能靠翻目录。
LIFE_MODES = ("food", "gift", "night", "family", "solo", "journey")
SKIP_SCENARIOS = {"demo", "template"}


def _belongs_to(rel: str, key: str) -> bool:
    """解析出的相对路径是否真的属于这个 key（否则就是回退到别人的数据）。"""
    parts = Path(rel).parts
    return key in parts


def audit_one(key: str, scenario: str,
              campus_keys: set[str] | None = None) -> dict:
    cfg = load_scenario(scenario)
    # 高校 × 约会 = 不适用，不是缺口。连 _poi_file_for 都不调：那条路由函数
    # 会对「没有 pois_date.csv」打印 warn，把体检结论淹没在噪声里。
    n_a = scenario == "date" and bool(campus_keys) and key in campus_keys
    poi_rel = ("cities/%s/pois_date.csv" % key) if n_a else _poi_file_for(key, cfg)
    mat_rel = _matrix_file_for(key, cfg)
    poi_file = ROOT / "data" / poi_rel
    mat_file = ROOT / "data" / mat_rel
    pois = [] if n_a else load_pois(cfg, key)
    edges = load_matrix(cfg, key)
    poi_own = _belongs_to(poi_rel, key)
    mat_own = _belongs_to(mat_rel, key)

    return {
        "city": key,
        "scenario": scenario,
        "not_applicable": n_a,
        "poi_file": poi_rel,
        "poi_exists": poi_file.exists(),
        "poi_count": len(pois),
        "poi_own": poi_own,
        "matrix_file": mat_rel,
        "matrix_exists": mat_file.exists(),
        "matrix_edges": len(edges),
        "matrix_own": mat_own,
        "fallback": bool(pois) and not poi_own,
    }


def run() -> dict:
    clear_cache()
    keys = list_cities()
    campuses = set(list_campuses())
    rows: list[dict] = []
    for key in keys:
        for sc in BUSINESS_SCENARIOS:
            rows.append(audit_one(key, sc, campuses))

    guides = {}
    for key in keys:
        g = load_guide(key)
        guides[key] = {
            "has_guide": bool(g),
            "campus": (g.get("campus") or ""),
            "updated": (g.get("updated") or ""),
            "sources": len(g.get("sources") or []),
        }

    hard_gaps = []
    for r in rows:
        if r["not_applicable"]:
            continue
        if r["poi_count"] == 0:
            hard_gaps.append("%s / %s：POI 为空" % (r["city"], r["scenario"]))
        elif r["fallback"]:
            hard_gaps.append("%s / %s：回退到别人的点位表" % (r["city"], r["scenario"]))
    for key in campuses:
        if not guides[key]["has_guide"]:
            hard_gaps.append("%s：缺 visitor_guide.json（页面会显示『未配置该校的入校须知』）" % key)

    # v3.7 生活模式数据包覆盖（不算硬缺口：缺包时接口会如实报"该城市暂无"）
    try:
        from service import life_common as _lc

        life_packets = {m: [k for k in keys if _lc.has_packet(m, k)]
                        for m in LIFE_MODES}
    except Exception:                       # noqa: BLE001 - 体检工具不能因新模块挂掉
        life_packets = {m: [] for m in LIFE_MODES}

    return {
        "cities": keys,
        "campuses": sorted(campuses),
        "scenarios": list(BUSINESS_SCENARIOS),
        "life_modes": list(LIFE_MODES),
        "life_packets": life_packets,
        "rows": rows,
        "guides": guides,
        "hard_gaps": hard_gaps,
    }


def _print_table(res: dict) -> None:
    print("=" * 78)
    print("数据齐全度体检 · 目的地 × 场景")
    print("=" * 78)
    hdr = "%-13s %-14s %7s %7s %8s  %s" % (
        "目的地", "场景", "POI", "矩阵边", "须知", "点位文件")
    print(hdr)
    print("-" * 78)
    last = None
    for r in res["rows"]:
        key, sc = r["city"], r["scenario"]
        if key != last:
            print("%-13s" % key, end="")
            last = key
        else:
            print("%-13s" % "", end="")
        n_a = r.get("not_applicable")
        guide = "有" if res["guides"][key]["has_guide"] else "—"
        if n_a:
            guide = "n/a"
        flag = ""
        if r["fallback"]:
            flag = "  ⚠FALLBACK"
        elif r["poi_count"] == 0 and not n_a:
            flag = "  ⚠EMPTY"
        poi_col = "-" if n_a else str(r["poi_count"])
        print(" %-14s %7s %7d %8s  %s%s" % (
            sc, poi_col, r["matrix_edges"], guide, r["poi_file"], flag))
    print("-" * 78)
    lp = res.get("life_packets") or {}
    if lp:
        print("生活模式数据包（按城市建，缺的城市页面上会如实说『暂无』）：")
        for m in res.get("life_modes") or []:
            cities = lp.get(m) or []
            print("  %-8s %s" % (m, "、".join(cities) if cities else "（尚无城市建包）"))
    print("-" * 78)
    gaps = res["hard_gaps"]
    if gaps:
        print("硬缺口 %d 处：" % len(gaps))
        for g in gaps:
            print("  · " + g)
    else:
        print("✅ 无硬缺口：所有目的地在其适用场景下都有自己完整的数据包。")
    print("=" * 78)


def _tolerant_stdout() -> None:
    """把 stdout/stderr 的错误策略改成 replace。

    Windows 默认控制台编码是 GBK，「✅ / ⚠」这类字符不在 GBK 里，直接 print 会抛
    `UnicodeEncodeError` 让整个工具崩掉——看起来像"体检失败"，其实是打印崩了
    （2026-11-13 实测 `--strict` 退出码 1 就是这么来的，数据本身是全齐的）。
    这里只改 error 策略、不动编码：GBK 控制台上缺字显示成 `?`，绝不因打印而崩；
    UTF-8 控制台上是无操作。
    """
    for stream in (sys.stdout, sys.stderr):
        try:
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(errors="replace")
        except Exception:
            pass


def main() -> int:
    _tolerant_stdout()
    ap = argparse.ArgumentParser(description="目的地数据包齐全度体检")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    ap.add_argument("--strict", action="store_true", help="有硬缺口时退出码 1")
    args = ap.parse_args()
    res = run()
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=1))
    else:
        _print_table(res)
    return 1 if args.strict and res["hard_gaps"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
