# @author: 甲
# @since: 2026-11-07
"""v3.0 / B6：生成评测用例（异常路径覆盖）。

跑法：`python -m tools.gen_eval_cases`
**只新增、不覆盖** mock/ 里已有的 6 个用例 —— case_basic.json 是
tests/test_golden.py 的黄金夹具（0.8309），动它就会连累基线。
想强制重建加 `--force`（正常开发不要用）。

用例是纯数据，不带代码；`eval.baseline` 会自动把它们全部纳入对比。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CASE_DIR = ROOT / "mock"

# (文件名, 覆盖点, 请求体)。字段全是 PlanRequest 的合法字段，
# 未知字段（_note）会被 from_dict 忽略，所以说明文字可以直接留在文件里。
CASES: list[tuple[str, str, dict]] = [
    ("case_budget_tiny", "预算 5 元：候选全要钱时触发放宽降级，不应返回空行程",
     {"daily_budget": 5, "interests": ["餐饮"], "top_n": 4,
      "raw_query": "预算只有五块钱，想吃食堂"}),
    ("case_budget_group", "4 人 group 口径预算换算",
     {"daily_budget": 200, "travelers": 4, "budget_basis": "group", "top_n": 4}),
    ("case_time_1h", "1 小时极短时间窗：只排得下一站",
     {"start_time": "09:00", "end_time": "10:00", "top_n": 5}),
    ("case_time_night", "夜间 20:00-23:00：大量点位已关门，跳过而非报 CLOSED",
     {"start_time": "20:00", "end_time": "23:00", "top_n": 4}),
    ("case_early_bird", "06:20 出发：等开门段单独计时，不计入停留",
     {"start_time": "06:20", "end_time": "12:00", "top_n": 3,
      "interests": ["自习"]}),
    ("case_no_match", "兴趣完全匹配不上：候选池放宽到全部 POI",
     {"interests": ["火星基地"], "top_n": 4}),
    ("case_avoid_all", "排除掉绝大多数标签：验证不因过滤过猛而空行程",
     {"avoid": ["自习", "餐饮", "自然", "室内", "拍照"], "top_n": 4}),
    ("case_must_visit", "必去点硬要求：伯川图书馆 + 第一食堂必须落位",
     {"must_visit": ["伯川图书馆", "第一食堂"], "top_n": 4}),
    ("case_must_visit_miss", "必去点写错：必须报 MUST_VISIT_MISS 而不是静默忽略",
     {"must_visit": ["不存在的地点XYZ"], "top_n": 3}),
    ("case_waypoints", "途经点硬顺序 + deadline",
     {"waypoints": ["伯川图书馆", "第一食堂"], "deadline": "13:00", "top_n": 4}),
    ("case_start_poi", "start_poi_id 指定首站（允许突破兴趣过滤）",
     {"start_poi_id": "DL003", "interests": ["餐饮"], "top_n": 4}),
    ("case_origin", "origin 作为第一天第一段在途",
     {"origin": "大连理工大学", "top_n": 4}),
    ("case_multiday_3", "3 天：跨天不重复选点",
     {"days": 3, "top_n": 4, "daily_budget": 150}),
    ("case_pace_relaxed", "节奏 relaxed：站数应少于 packed",
     {"pace": "relaxed", "top_n": 6}),
    ("case_pace_packed", "节奏 packed",
     {"pace": "packed", "top_n": 6}),
    ("case_mobility_transit", "公共交通：在途时间按 transit 估算",
     {"mobility": "transit", "top_n": 4}),
    ("case_mobility_drive", "驾车：在途时间按 drive 估算",
     {"mobility": "drive", "top_n": 4}),
    ("case_profile_fast", "权重档位 fast",
     {"profile": "fast", "top_n": 4}),
    ("case_profile_save", "权重档位 save",
     {"profile": "save", "top_n": 4}),
    ("case_topn_1", "只想要 1 站",
     {"top_n": 1}),
    ("case_topn_upper", "top_n 打到上限附近（8）：校验不越界",
     {"top_n": 8, "daily_budget": 500, "start_time": "08:00", "end_time": "21:00"}),
    ("case_weekday_monday", "指定周一：closed_weekdays 过滤生效",
     {"date": "2026-11-09", "top_n": 4}),
    ("case_weekday_sunday", "指定周日：另一条闭馆日分支",
     {"date": "2026-11-08", "top_n": 4}),
    ("case_zone", "商圈过滤（约会模式候选池）",
     {"zone": "西安路", "top_n": 4}),
    ("case_beijing", "换城市：走 beijing 数据包与它自己的矩阵",
     {"city": "beijing", "top_n": 4, "daily_budget": 300,
      "raw_query": "在北京逛一天"}),
    ("case_anchors", "锚点（电影 14:30）→ 中枢强制委托 date 切段策略",
     {"anchors": [{"poi": "伯川图书馆", "time": "14:30",
                   "duration_min": 90, "label": "固定安排"}],
      "start_time": "09:00", "end_time": "20:00", "top_n": 4}),
    ("case_empty_query", "完全空的请求：所有默认值路径",
     {}),
]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="生成评测用例（默认不覆盖已有文件）")
    ap.add_argument("--force", action="store_true", help="覆盖已存在的用例（慎用）")
    args = ap.parse_args(argv)

    CASE_DIR.mkdir(parents=True, exist_ok=True)
    made, kept = 0, 0
    for stem, note, req in CASES:
        path = CASE_DIR / (stem + ".json")
        if path.exists() and not args.force:
            kept += 1
            continue
        payload = {"_note": note, "request": req}
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8")
        made += 1
    total = len(list(CASE_DIR.glob("*.json")))
    print("新增 %d 个用例，保留 %d 个，mock/ 现有 %d 个" % (made, kept, total))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
