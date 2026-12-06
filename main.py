# @author: 甲
# @reviewer: 乙
# @since: 2026-10-27
"""命令行入口：跑通整条链路（请求 -> 规划 -> 打印 -> 落盘 JSON）。

常用命令（项目根目录）：

    .venv\\Scripts\\python.exe main.py
    .venv\\Scripts\\python.exe main.py --scenario demo --strategy random
    .venv\\Scripts\\python.exe main.py --request mock/case_basic.json
    .venv\\Scripts\\python.exe main.py --interests 自然 --budget 80
    .venv\\Scripts\\python.exe main.py --query "想走走自然类的地方，别太赶"

结果同时打印到终端，并落盘到 outputs/plan_<场景>_<策略>.json。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from service.exporters import export                  # noqa: E402
from service.bootstrap import load_dotenv             # noqa: E402
from service.usecases import save_plan                # noqa: E402

load_dotenv()                                          # .env 里的 Key 必须先灌进环境变量
from engine.config import list_scenarios, load_scenario  # noqa: E402
from engine.models import PlanRequest             # noqa: E402
from engine.planner import plan                   # noqa: E402
from engine.strategies import available           # noqa: E402


def _split(s: str | None) -> list[str]:
    if not s:
        return []
    return [x.strip() for x in s.replace("，", ",").split(",") if x.strip()]


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="main.py",
        description="AI 出行与规划 · 命令行入口",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="示例：python main.py --scenario demo --strategy stub --interests 自然",
    )
    p.add_argument("--scenario", default=None, help="场景名，可选：%s" % list_scenarios())
    p.add_argument("--strategy", default=None, help="算法名，可选：%s" % available())
    p.add_argument("--city", default=None,
                   help="城市（数据路由）。填 data/cities/registry.toml 里的 key 或别名；"
                        "未注册的城市回退到默认数据")
    p.add_argument("--request", default=None, help="请求 JSON 文件路径，例如 mock/case_basic.json")
    p.add_argument("--query", default=None, help="自然语言需求（走 llm/parser 解析，缺省补注册表默认城市）")
    p.add_argument("--days", type=int, default=None)
    p.add_argument("--start", dest="start_time", default=None, help='开始时间 "HH:MM"')
    p.add_argument("--end", dest="end_time", default=None, help='结束时间 "HH:MM"')
    p.add_argument("--budget", type=float, default=None, help="预算；0 或省略 = 不限制")
    p.add_argument("--top-n", dest="top_n", type=int, default=None, help="期望站点数")
    p.add_argument("--interests", default=None, help="兴趣词，逗号分隔")
    p.add_argument("--avoid", default=None, help="排除词，逗号分隔")
    p.add_argument("--pace", default=None, choices=["relaxed", "normal", "packed"])
    p.add_argument("--mobility", default=None, choices=["walk", "transit", "drive"],
                   help="出行方式：影响在途时间估算（默认 walk，与改造前一致）")
    # v3.9（验收补）：任务书第 1 条要求的输入项 + 第 4 条要求的"晚到"调整
    p.add_argument("--date", default=None, help='出行日期 "YYYY-MM-DD"（天气与闭馆判断用）')
    p.add_argument("--travelers", type=int, default=None, help="出行人数（预算按人数折算）")
    p.add_argument("--origin", default=None, help="出发地名称（校门 / 车站 / 酒店）")
    p.add_argument("--budget-basis", dest="budget_basis", default=None,
                   choices=["per_person", "group"],
                   help="预算口径：per_person 人均（默认）/ group 全队总额")
    p.add_argument("--late", type=int, default=None, metavar="MIN",
                   help="晚到多少分钟：出发时刻后移并**重新检查全部约束**（负数为提前）")
    p.add_argument("--export", dest="export_fmt", default="json",
                   choices=["json", "md", "csv"], help="导出格式，默认 json")
    p.add_argument("--out", default=None, help="输出路径，默认 outputs/plan_<场景>_<策略>.<格式>")
    return p


def make_request(args) -> PlanRequest:
    """构建请求。优先级：--query（走 llm/parser）> --request 文件 > 默认值，
    最后再用命令行单项参数覆盖 —— 单项参数永远最大。

    **默认城市**：除 `--request`（显式给了整份请求，按它的来）以外，其余路径在末尾补
    注册表默认城市，与网页 `/api/plan`、Streamlit 完全一致。不补的话 `req.city` 为空，
    `poi_path()` 会掉回 `data/pois.csv` 那 8 条占位数据 —— 终端上显示"占位点02"，
    而网页上是"伯川图书馆"，同一句话两个入口两个结果，演示时一眼就露馅（AC-66）。
    """
    if args.query:
        from service.usecases import build_request

        req = build_request(args.query, scenario=args.scenario)
    elif args.request:
        path = Path(args.request)
        if not path.is_absolute():
            path = ROOT / path
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        req = PlanRequest.from_dict(data.get("request", data))
    else:
        req = PlanRequest()

    # 命令行单项参数覆盖
    for field, value in (
        ("days", args.days),
        ("start_time", args.start_time),
        ("end_time", args.end_time),
        ("top_n", args.top_n),
        ("pace", args.pace),
        ("city", args.city),
        ("mobility", args.mobility),
        ("date", args.date),
        ("travelers", args.travelers),
        ("origin", args.origin),
        ("budget_basis", args.budget_basis),
    ):
        if value is not None:
            setattr(req, field, value)
    if args.budget is not None:
        req.daily_budget = None if args.budget <= 0 else args.budget
    if args.interests is not None:
        req.interests = _split(args.interests)
    if args.avoid is not None:
        req.avoid = _split(args.avoid)

    # "晚到 N 分钟"：等价于把出发时刻后移再重排 —— 与网页/接口里说
    # 「我晚到半小时」走的是同一条规则（engine.adjust.shift_start），不另搞一套。
    if args.late:
        from engine.geo import to_hhmm, to_minutes

        base = to_minutes(req.start_time or "09:00")
        req.start_time = to_hhmm(max(0, min(23 * 60 + 59, base + args.late)))

    if not args.request and not (req.city or "").strip():
        from data.cities import default_city

        req.city = default_city()
    return req


def print_response(resp) -> None:
    print("=" * 60)
    city = (resp.request.city or "").strip()
    print("场景 %s | 策略 %s | 城市 %s | 生成于 %s"
          % (resp.scenario, resp.strategy, city or "默认", resp.generated_at))
    print("=" * 60)

    for d in resp.days:
        print("\n[第 %d 天] 站点 %d 个 | 花费 %.2f | 停留 %d 分钟 | 在途 %.1f 分钟 | 距离 %.2f km"
              % (d.day_index, len(d.items), d.total_cost, d.total_stay_min,
                 d.total_travel_min, d.total_distance_km))
        if not d.items:
            print("  （空行程 —— 通常意味着时间窗太短或候选被过滤光了）")
        for it in d.items:
            t = it.transport
            move = "" if t.mode == "start" else "（%s %.1f 分钟 / %.2f km）" % (
                t.mode, t.minutes, t.distance_km)
            print("  %d. %s-%s  %s%s  花费%.2f" % (
                it.seq, it.arrive, it.leave, it.name, move, it.cost))
            print("     理由：%s" % it.reason)

    m = resp.metrics
    print("\n[指标] 满意度 %.2f | 预算友好 %.2f | 时间利用 %.2f | 路程紧凑 %.2f | 可行性 %.2f"
          % (m.satisfaction, m.cost, m.time, m.distance, m.feasibility))
    print("[总分] %.4f" % m.overall(resp.meta.get("weights") or None))

    if resp.warnings:
        print("\n[提示] 共 %d 条：" % len(resp.warnings))
        for w in resp.warnings:
            print("  - %s" % w)
    else:
        print("\n[提示] 无")


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    req = make_request(args)

    try:
        resp = plan(req, scenario=args.scenario, strategy=args.strategy)
    except KeyError as e:
        print("[错误] %s" % e)
        return 2

    if args.late:
        print("[调整] 晚到 %d 分钟：出发时刻已后移，全部约束已重新检查" % args.late)
    print_response(resp)

    # 落盘统一走 service/usecases.save_plan —— 与网页、API 同一套文件名与导出逻辑
    saved = save_plan(resp, args.out, args.export_fmt)
    print("\n已保存（%s）：%s" % (args.export_fmt, saved))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
