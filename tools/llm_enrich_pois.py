# @author: 助手
"""用大模型**辅助**补齐目的地数据包的候选建议（v3.2）。

回答用户那句「能不能直接调用大模型」：能，项目早就接通了
（`llm/client.py` + `llm/guard.py`，`.env` 的 LLM_API_KEY 实测返回内容）。
但本项目有条铁律：**模型只做理解，数字全归引擎**。

所以这个工具：
  * 只把「已有点位名单」喂给模型，让它产出 tips / 玩法 / 类别缺口这类
    **文字建议**；
  * 绝不产出坐标、营业时间、票价、预约渠道、路网里程与耗时 —— 这些是事实，
    由高德矩阵、人工核实、coord-picker 负责；模型输出里夹带的这类字段会被整条丢弃；
  * 输出独立落在 ``<数据包目录>/llm_suggestions.json``，**默认不写盘、绝不改
    pois.csv / travel_matrix.csv / visitor_guide.json**；文件带
    ``source=llm`` / ``verified=false`` / ``review_required=true`` / ``source_date``，
    前端与审计都不会把它当已核实事实；
  * 全部调用经 ``llm/guard.guarded_json``（磁盘缓存、失败重试、鉴权熔断、降级），
    护栏永不抛异常；没有 Key 时如实返回 ``model_active=false``。

用法::

    python -m tools.llm_enrich_pois --city shanghai --scenario date           # 只看
    python -m tools.llm_enrich_pois --city shanghai --scenario date --write  # 落建议文件

审核通过的建议由人工写回 pois.csv（并把 source 改成 amap / 带上 source_date），
**本工具不会自动合并** —— 那条线一旦自动化，就等于让模型悄悄改事实。
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from data.loader import _poi_file_for, load_pois  # noqa: E402
from engine.config import load_scenario  # noqa: E402
from llm.guard import guarded_json  # noqa: E402

SYSTEM = """你是出行规划项目的数据助理。只根据给定的点位名单，给出「每个点适合怎么玩 / 一句话提示」以及「这个目的地还缺哪些类型的点位」的文字建议。

严禁输出以下内容：经纬度/坐标、营业时间/开放时段、票价/人均消费、预约渠道/电话/网址、路网距离/耗时、任何数字型事实。
严禁编造名单里不存在的点位，也不许改写点位名称。
只输出 JSON：{"items":[{"poi_id":"名单里的ID","tip":"一句话建议"}],"gaps":["还缺的类别"]}
无法判断就留空数组，不要猜，不要加解释文字。"""

# 模型偶尔会「好心」把事实一起补上；命中这些词的条目整条丢弃，不逐字段挑。
_FORBIDDEN_HINTS = (
    "lat", "lon", "coord", "open", "close", "price", "cost", "fee", "ticket",
    "time", "duration", "distance", "edge", "phone", "book", "hour", "minute",
    "addr", "source", "verified", "score", "stay",
)


def _clean_items(raw_items: Any, known: set[str]) -> tuple[list[dict], int]:
    """只留 ``{poi_id, tip}``，且 poi_id 必须在真实名单里。

    返回 ``(保留项, 丢弃数)``。丢弃数写进 warnings，让审核者知道模型试过塞东西。
    """
    out: list[dict] = []
    dropped = 0
    items = raw_items if isinstance(raw_items, list) else []
    for raw in items:
        if not isinstance(raw, dict):
            dropped += 1
            continue
        bad = [k for k in raw
               if any(h in str(k).lower() for h in _FORBIDDEN_HINTS)]
        if bad:
            dropped += 1
            continue
        pid = str(raw.get("poi_id") or "").strip()
        tip = raw.get("tip")
        if pid not in known or not isinstance(tip, str) or not tip.strip():
            dropped += 1
            continue
        out.append({"poi_id": pid, "tip": tip.strip()[:200]})
    return out, dropped


def _clean_gaps(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        return []
    return [str(x).strip()[:120] for x in raw
            if isinstance(x, str) and x.strip()][:12]


def suggestion_path(city: str, scenario: str = "daily") -> Path:
    """建议文件放到**该场景真实读取的数据包目录**，不另起一处。"""
    cfg = load_scenario(scenario)
    rel = Path(_poi_file_for(city, cfg))
    return ROOT / "data" / rel.parent / "llm_suggestions.json"


def build_suggestions(city: str, scenario: str = "daily", *,
                      client: Any = None,
                      use_cache: bool = True) -> dict[str, Any]:
    """生成候选建议。**永远不写文件**，返回可 JSON 序列化的结果。"""
    cfg = load_scenario(scenario)
    pois = load_pois(cfg, city)
    known = {p.poi_id for p in pois}
    brief = [{"poi_id": p.poi_id, "name": p.name,
              "category": getattr(p, "category", "") or ""} for p in pois[:60]]
    payload = {"city": city, "scenario": scenario,
               "poi_count": len(pois), "pois": brief}

    warnings: list[str] = []
    obj = guarded_json(
        client, SYSTEM, json.dumps(payload, ensure_ascii=False),
        fallback=None, use_cache=use_cache, tag="enrich_pois",
        on_warn=warnings.append,
    )
    raw = obj if isinstance(obj, dict) else {}
    items, dropped = _clean_items(raw.get("items"), known)
    if dropped:
        warnings.append("已丢弃 %d 条含事实字段 / 名单外点位的模型输出" % dropped)

    return {
        "city": city,
        "scenario": scenario,
        "source": "llm",
        "verified": False,
        "review_required": True,
        "source_date": date.today().isoformat(),
        "model_active": bool(obj),
        "poi_count": len(pois),
        "suggestions": items,
        "gaps": _clean_gaps(raw.get("gaps")),
        "warnings": warnings,
        "note": "候选建议，未核实；不得直接写回 pois.csv，需人工审核",
    }


def write_suggestions(res: dict, path: Path | None = None) -> str:
    """显式调用才落盘；只写 ``llm_suggestions.json``。"""
    p = path or suggestion_path(res["city"], res["scenario"])
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    return str(p)


def main() -> int:
    ap = argparse.ArgumentParser(description="大模型辅助补齐目的地数据（只出建议）")
    ap.add_argument("--city", required=True, help="注册表里的 key，如 shanghai / pku")
    ap.add_argument("--scenario", default="daily")
    ap.add_argument("--write", action="store_true", help="落盘 llm_suggestions.json（默认只打印）")
    ap.add_argument("--no-cache", action="store_true", help="绕过 guard 磁盘缓存")
    args = ap.parse_args()

    from llm.client import get_client
    from llm.router import wrap

    client = wrap(get_client())
    res = build_suggestions(args.city, args.scenario, client=client,
                            use_cache=not args.no_cache)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    target = suggestion_path(args.city, args.scenario)
    if args.write:
        print("\n已写入：%s" % write_suggestions(res, target))
    else:
        print("\n[DRY-RUN] 未写盘。确认建议无误后加 --write，会落到：%s" % target)
    print("提醒：这是 source=llm 的未核实候选，坐标/时间/票价一律不采信，"
          "审核后由人工写回 pois.csv。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
