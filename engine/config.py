# @author: 甲
# @reviewer: 乙
# @since: 2026-10-27
"""场景配置加载：TOML 文件 -> ScenarioConfig 对象。

业务参数一律不准硬编码进 Python，只能写在 config/scenarios/*.toml 里。
本模块负责把它们读进来，并在文件缺失/字段缺失时给出兜底，保证永不崩溃。
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
SCENARIO_DIR = ROOT / "config" / "scenarios"
# 场景已锁定为「日常出行」（2026-10-28），所以默认场景是 daily。
# demo 只保留两个用途：骨架/占位数据和 `tests/test_golden.py` 的黄金样例——
# 它是 09:00–18:00 的"游客一日游"口径，与日常出行的时间窗不是一回事，
# 默认值若还指向 demo，网页/命令行打开时看到的会是"日常的点 + 游客的窗口"。
DEFAULT_SCENARIO = "daily"


@dataclass
class ScenarioConfig:
    """一个场景的全部可调参数。字段缺失时用这里的默认值兜底。"""

    name: str = DEFAULT_SCENARIO
    day_start: str = "09:00"
    day_end: str = "18:00"
    daily_budget: float | None = None      # None 或 <=0 表示"不限制预算"
    days: int = 1
    max_poi_per_day: int = 6
    default_pace: str = "normal"
    pace_factor: dict[str, float] = field(default_factory=dict)   # 节奏 -> 每天站数系数
    transport_speed_kmh: dict[str, float] = field(default_factory=dict)
    transport_cost_per_km: dict[str, float] = field(default_factory=dict)
    default_mode: str = "walk"
    weights: dict[str, float] = field(default_factory=dict)
    # 权重档位：{"save": {...}, "fast": {...}, "comfort": {...}}，由 PlanRequest.profile 选
    weight_presets: dict[str, dict[str, float]] = field(default_factory=dict)
    interest_alias: dict[str, list[str]] = field(default_factory=dict)
    poi_file: str = "pois.csv"
    matrix_file: str = "travel_matrix.csv"
    # v3.10：一个场景可以**叠加**多份点位表（相对 data/cities/<key>/ 或 data/）。
    # 全程模式要把"城市景点 + 特产店 + 机场/车站"放进同一张候选表，
    # 这样引擎的锚点与路线才能跨这三类地点排；不复制、不改契约。
    extra_poi_files: list[str] = field(default_factory=list)
    default_strategy: str = "stub"
    # 一句话需求里没说"每天几站"时的默认站数。0 = 用 max_poi_per_day（老行为）。
    # 之所以单独给一个字段：max_poi_per_day 是**上限**（校验用），
    # 拿上限当默认值等于"能塞多少塞多少"，一天会出现 8 站，日常出行没人这么过。
    default_top_n: int = 0

    # ---- v1.6 追加（访客多校区 / 详细行程；全部带默认值，旧场景逐字不变）----
    # 点位表路由口径："" = v1.5 老逻辑（场景显式 > 城市注册表 > 默认）；
    # "campus_visit" = 由高校注册表的 visit_poi 决定读哪份校内点位表。
    poi_routing: str = ""
    # 语义标签归一化：{语义标签: [点位名称/分类里出现的关键词]}。
    # 高德抓来的 tags 是「科教文化服务|学校|高等院校」这类原始分类，
    # 与用户说的「图书馆」「吃饭」对不上；配了这张表才做名称/分类匹配。
    # **不配 = 完全不启用**（老场景、老测试零回归）。
    tag_aliases: dict[str, list[str]] = field(default_factory=dict)
    # 候选池最少点数：命中兴趣的点太少时按质量分 + 类别多样性补足，
    # 避免"只命中 1 个点 → 只排 1 站"或"5 站全是图书馆"。
    # 0 = 不补位（老行为）。
    min_candidates: int = 0

    # ---- v1.6.5 追加：出租车计价（起步价制）。空 = 该场景不做出租车估算 ----
    # {"start_price": 10.0, "start_km": 3.0, "per_km": 2.0}，业务数值只写在场景 toml。
    taxi: dict[str, float] = field(default_factory=dict)
    # 访客停留上限：{POI 分类: 分钟}。高德抓来的点位默认 60/120 分钟，
    # 那是"进去自习/参观"的口径；访客只看外观、不进馆，照抄会一站占两小时。
    # 只压上限、不抬高：数据里本来就短的站保持原样。
    visit_stay_cap: dict[str, int] = field(default_factory=dict)
    visit_stay_default: int = 0       # 未列出分类的兜底上限；0 = 不限制
    # 候选池的"语义大类"：{大类: [分类/名称关键词]}。按大类限量才挡得住
    # 「中餐厅 / 快餐厅 / 星巴克咖啡」被当成 3 个不同类、结果 4 站都在吃饭。
    candidate_groups: dict[str, list[str]] = field(default_factory=dict)
    candidate_exclude_groups: list[str] = field(default_factory=list)
    candidate_exclude_names: list[str] = field(default_factory=list)
    # v3.0/A5 解说个性化：{"tone": neutral|freshman|parent,
    #                     "length": short|normal|detailed}
    # 只影响措辞层，不碰行程与评分；请求里的 tone/length 优先于这里。
    narrative: dict[str, str] = field(default_factory=dict)

    # ---- v1.6.8 追加 ----
    # 场景级默认出发地（POI 名称或 id）。访客场景填「西门」这类校门，
    # 请求里没写 origin 时用它兜底 —— 于是第一段在途不再是 0 分钟。
    default_origin: str = ""

    # ---- v1.6.9 追加 ----
    # 锚点缓冲（分钟）：按 category 给「必须提前多久到」。电影要取票、餐厅要等位，
    # 排程按 at-buffer 当硬截止，锚点前自然留出这段空白。
    anchor_buffer: dict[str, int] = field(default_factory=dict)

    # 饭点窗口：["11:30", "13:00"] + 算作"一顿饭"的分类 + 命中时的收益加成。
    # 不写进代码，是因为"几点算饭点""哪类算饭"各城市/各学校都不一样。
    meal_window: list[str] = field(default_factory=list)
    meal_categories: list[str] = field(default_factory=list)
    meal_bonus: float = 0.0
    # 吃过一顿之后的"冷却时间"：这段时间内不再排第二家饭馆，
    # 过了就允许（下午茶、宵夜不是"第二顿午饭"）。0 = 当天空档内一律不排。
    meal_cooldown_min: int = 0

    # ---- v1.6.10 追加 ----
    # 距离自适应：没指定出行方式时，超过 walk_max_km 就按公交/地铁估算；
    # 公交还要加 transit_overhead_min（等车 + 进出站），否则"6 公里 14 分钟"不像话。
    walk_max_km: float = 0.0
    transit_overhead_min: float = 0.0

    # ---- v1.6.11 追加 ----
    # 场景级返程终点（POI 名称或 id）。"11 点前赶回学校"落在这里：
    # 排程要给回程留时间，并在末尾补一段"返程"。
    return_poi: str = ""

    # ---- v3.7 追加：生活模式（美食/伴手礼/夜游/亲子/独处）的通用扩展口袋 ----
    # 这五个模式的业务数值（餐段、商店数量、午睡窗、安静度权重…）各不相同，
    # 与其每个模式往 ScenarioConfig 里加一堆字段，不如让它们统一写在场景 TOML
    # 的 [mode] 段里，由各模式的服务层按自己的约定去读。
    # **Python 代码里仍然不出现任何具体业务数值**：解析规则在服务层，数值在 TOML。
    # 空 = 这个场景不是生活模式（daily/visit/date 等逐字不受影响）。
    mode: dict[str, Any] = field(default_factory=dict)


def list_scenarios() -> list[str]:
    """列出所有可用场景名（不含扩展名），UI 下拉框用。"""
    if not SCENARIO_DIR.exists():
        return [DEFAULT_SCENARIO]
    return sorted(p.stem for p in SCENARIO_DIR.glob("*.toml"))


def load_scenario(name: str | None = None) -> ScenarioConfig:
    """加载场景。优先级：显式参数 > 环境变量 TRIP_SCENARIO > DEFAULT_SCENARIO。

    找不到文件时回退到内置默认值，不抛异常 —— 骨架阶段宁可跑出默认结果，也不能崩。
    """
    name = name or os.getenv("TRIP_SCENARIO") or DEFAULT_SCENARIO
    path = SCENARIO_DIR / ("%s.toml" % name)

    if not path.exists():
        print("[warn] scenario '%s' not found, fallback to '%s'" % (name, DEFAULT_SCENARIO))
        name = DEFAULT_SCENARIO
        path = SCENARIO_DIR / ("%s.toml" % name)

    if not path.exists():
        print("[warn] scenario dir missing, use builtin defaults")
        return ScenarioConfig()

    with open(path, "rb") as f:            # tomllib 必须以二进制模式读取
        raw = tomllib.load(f)

    dfs = raw.get("data_files", {})
    budget = raw.get("daily_budget", 0.0)

    return ScenarioConfig(
        name=raw.get("name", name),
        day_start=raw.get("day_start", "09:00"),
        day_end=raw.get("day_end", "18:00"),
        daily_budget=None if (budget is None or budget <= 0) else float(budget),
        days=int(raw.get("days", 1)),
        max_poi_per_day=int(raw.get("max_poi_per_day", 6)),
        default_pace=raw.get("default_pace", "normal"),
        pace_factor={k: float(v) for k, v in (raw.get("pace_factor") or {}).items()},
        transport_speed_kmh=dict(raw.get("transport_speed_kmh", {})),
        transport_cost_per_km=dict(raw.get("transport_cost_per_km", {})),
        default_mode=raw.get("default_mode", "walk"),
        weights=dict(raw.get("weights", {})),
        weight_presets={k: {kk: float(vv) for kk, vv in (v or {}).items()}
                        for k, v in (raw.get("weight_presets") or {}).items()},
        interest_alias={k: list(v) for k, v in (raw.get("interest_alias") or {}).items()},
        poi_file=dfs.get("pois", "pois.csv"),
        matrix_file=dfs.get("matrix", "travel_matrix.csv"),
        extra_poi_files=[str(x) for x in (
            dfs.get("extra_pois") if isinstance(dfs.get("extra_pois"), list)
            else ([dfs["extra_pois"]] if dfs.get("extra_pois") else []))],
        default_strategy=raw.get("default_strategy", "stub"),
        default_top_n=int(raw.get("default_top_n", 0) or 0),
        poi_routing=str(dfs.get("poi_routing", "") or ""),
        tag_aliases={k: [str(x) for x in v]
                     for k, v in (raw.get("tag_aliases") or {}).items()},
        min_candidates=int(raw.get("min_candidates", 0) or 0),
        visit_stay_cap={k: int(v) for k, v in (raw.get("visit_stay_cap") or {}).items()},
        visit_stay_default=int(raw.get("visit_stay_default", 0) or 0),
        candidate_groups={k: [str(x) for x in v]
                          for k, v in (raw.get("candidate_groups") or {}).items()},
        candidate_exclude_groups=[str(x) for x in
                                  (raw.get("candidate_exclude") or {}).get("groups", [])],
        candidate_exclude_names=[str(x) for x in
                                 (raw.get("candidate_exclude") or {}).get("name_keywords", [])],
        taxi={k: float(v) for k, v in (raw.get("taxi") or {}).items()
              if not isinstance(v, str)},
        narrative={k: str(v) for k, v in (raw.get("narrative") or {}).items()},
        default_origin=str(raw.get("default_origin", "") or ""),
        anchor_buffer={str(k): int(v) for k, v in (raw.get("anchor_buffer") or {}).items()
                       if not isinstance(v, str) or v.isdigit()},
        meal_window=[str(x) for x in (raw.get("meal") or {}).get("window", [])],
        meal_categories=[str(x) for x in (raw.get("meal") or {}).get("categories", [])],
        meal_bonus=float((raw.get("meal") or {}).get("bonus", 0) or 0),
        meal_cooldown_min=int((raw.get("meal") or {}).get("cooldown_min", 0) or 0),
        walk_max_km=float((raw.get("mobility_rules") or {}).get("walk_max_km", 0) or 0),
        transit_overhead_min=float(
            (raw.get("mobility_rules") or {}).get("transit_overhead_min", 0) or 0),
        return_poi=str(raw.get("return_poi", "") or ""),
        mode=dict(raw.get("mode") or {}),
    )
