# @author: 甲
# @reviewer: 乙
# @since: 2026-10-27
"""接口契约 v1（当前修订 v1.2）—— 全项目唯一的数据结构定义。

改字段的规矩（见 docs/接口契约.md）：
1. 谁都不许单方面改；要改先在项目消息里说，双方同意后 v1 -> v2。
2. 改完必须同步：docs/接口契约.md、schemas/itinerary.schema.json、mock/*.json。
3. 只增字段、不改语义、不改字段名；新字段必须给默认值。

v1.2 的边界（2026-10-27）：只在每个 dataclass **末尾**追加带默认值的字段，
用于承载多城市 / 实时数据 / LLM 解说 / 导出这几件事，`CONTRACT_VERSION` 因此仍为 "v1"。
`PlanMetrics` 一个字段都没动 —— 保证 AC-31 的历史评分口径可比。

v1.5（2026-11-04，约会模式）：继续沿用同一规则 —— 末尾追加 `PlanRequest.zone/anchors`
与 `POI.zone`，全部带默认值；旧 JSON/旧 CSV 逐字节不受影响。

v1.6（2026-11-07，详细行程单）：`POI` 末尾追加 `tips`（数据层的"这站怎么玩"文案，
如拍照机位、点单建议），由引擎复制进 `ItineraryItem.tips`；LLM narrate 侧保持
"已有 tips 不覆盖"（`it.tips or ...`），即**数据事实优先、模型只补空位**。
`CONTRACT_VERSION` 仍为 "v1"。

本文件只允许 import 标准库，保证零依赖。
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from typing import Any

CONTRACT_VERSION = "v1"


# ---------------------------------------------------------------- 请求输入


@dataclass
class PlanRequest:
    """引擎唯一输入。所有字段都有默认值 —— 空请求也能跑通。"""

    city: str = ""                        # 骨架不绑定城市，留空即可
    days: int = 1
    start_time: str = "09:00"             # "HH:MM"
    end_time: str = "18:00"               # "HH:MM"
    daily_budget: float | None = None     # None 或 <=0 = 不限制预算
    interests: list[str] = field(default_factory=list)   # 正向偏好
    avoid: list[str] = field(default_factory=list)       # 负向偏好
    pace: str = "normal"                  # relaxed | normal | packed
    start_poi_id: str | None = None       # None = 由引擎决定起点
    top_n: int = 6                        # 期望站点数（软目标，不是硬约束）
    raw_query: str = ""                   # 用户原始输入，留痕用，不参与计算

    # ---- v1.2 追加（全部带默认值，旧 JSON 不受影响）----
    origin: str = ""                      # 出发地名称（酒店/家/车站）；空 = 由策略决定起点
    date: str = ""                        # "YYYY-MM-DD"；空 = 今天。天气与闭馆判断用
    travelers: int = 1                    # 出行人数，只用于预算换算，不参与排程
    budget_basis: str = "per_person"      # daily_budget 的口径：per_person | group
    must_visit: list[str] = field(default_factory=list)   # 必去点（名称或 poi_id），软约束
    mobility: str = "walk"                # walk | transit | drive，影响在途时间估算。
                                          # 默认 walk：与接这个字段之前的行为一致，保证历史基线可比
    seed: int | None = None               # 随机种子；None = 用策略内置种子

    # ---- v1.3 追加（全部带默认值，旧 JSON 不受影响）----
    deadline: str = ""                    # "HH:MM"：该时刻前必须抵达最后一个途经点（无途经点则末站）
    waypoints: list[str] = field(default_factory=list)   # 途经点（名称或 poi_id），按给出的先后强制顺序
    profile: str = ""                     # 权重档位：save | fast | comfort；空 = 用场景 [weights]

    # ---- v1.5 追加（约会模式；全部带默认值，旧 JSON 不受影响）----
    zone: str = ""                        # 商圈/分区（如"西安路"）：候选池按此过滤，空 = 不过滤
    anchors: list[dict] = field(default_factory=list)
    # 锚点/预订约束：[{"poi": "名称或poi_id", "time": "HH:MM",
    #                "duration_min": 120, "label": "电影开场"}]
    # 语义：到点必须"已经开始的事"（电影/订座），晚到**只告警不拒绝** —— 与全项目
    # "违规进 warnings" 的哲学一致。排程由 date 策略按锚点切段。

    # ---- v1.6.11 追加（全部带默认值，旧 JSON 不受影响）----
    return_to: str = ""
    # 返程终点（名称或 poi_id）。"11 点前赶回学校"就是这个字段：
    # 排程要给返程**留出时间**，并在行程末尾补一段"回程"，而不是排完最后一站就结束。
    # 空 = 不管返程（老行为逐字不变）。

    # ---- v1.7 追加（多天去重；全程模式 v3.10 起用）----
    exclude_poi_ids: list[str] = field(default_factory=list)
    # 硬排除的点位（poi_id）。多天行程里"第 1 天去过的地方"不该第 2 天再去一次：
    # 全程模式按天分别排程，靠这个字段把已访问的点从后续天的候选池里剔掉。
    # 空 = 不排除（旧行为逐字不变）。

    @staticmethod
    def from_dict(d: dict[str, Any]) -> "PlanRequest":
        """只取认识的字段，未知的忽略 —— 保证旧 JSON 不会被新字段搞崩。"""
        d = d or {}
        known = {f: d[f] for f in PlanRequest.__dataclass_fields__ if f in d}
        return PlanRequest(**known)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# ---------------------------------------------------------------- 数据层对象


@dataclass(frozen=True)
class POI:
    """兴趣点。data/pois.csv 的一行对应一个 POI。"""

    poi_id: str                           # "P001"，全局唯一主键
    name: str
    category: str                         # 分类，取值口径见 data/README.md
    lat: float                            # 纬度
    lon: float                            # 经度
    open_time: str = "00:00"              # "HH:MM"，全天填 "00:00"
    close_time: str = "23:59"             # "HH:MM"
    stay_min: int = 60                    # 建议停留分钟数
    cost: float = 0.0                     # 人均花费（门票/餐饮），0 = 免费
    tags: list[str] = field(default_factory=list)   # 兴趣标签，与 request.interests 匹配
    score: float = 0.5                    # 静态质量分 0~1，由数据给出

    # ---- v1.2 追加 ----
    city: str = ""                        # 所属城市 key；多城市数据合并时用于区分
    address: str = ""                     # 人类可读地址，UI 展示用
    source: str = "seed"                  # 数据来源：seed | amap | osm | llm
    url: str = ""                         # 详情链接，前端可点
    closed_weekdays: list[int] = field(default_factory=list)   # 每周固定闭馆日，0=周一 … 6=周日

    # ---- v1.4 追加 ----
    cost_unit: str = "per_person"         # 计价单位：per_person 人均 | per_trip 单次 | per_night 每晚
    source_date: str = ""                 # 来源适用/核对日期 "YYYY-MM-DD"；空 = 尚未核实（进待确认清单）

    # ---- v1.5 追加 ----
    zone: str = ""                        # 商圈/分区（约会模式用）；空 = 不属于任何分区（旧数据自动为空）

    # ---- v1.6 追加 ----
    tips: str = ""                        # 这站怎么玩（数据层事实文案：机位/点单/进场建议）；空 = 无

    @staticmethod
    def from_dict(d: dict[str, Any]) -> "POI":
        d = dict(d or {})
        tags = d.pop("tags", [])
        if isinstance(tags, str):         # CSV 里写作 "海景|拍照"
            tags = [t for t in tags.split("|") if t]
        d["tags"] = list(tags)

        raw_days = d.pop("closed_weekdays", [])
        if raw_days is None:
            raw_days = []
        elif isinstance(raw_days, str):   # CSV 里写作 "1|3"
            raw_days = [x.strip() for x in raw_days.replace("|", ",").split(",") if x.strip()]
        elif not isinstance(raw_days, (list, tuple, set)):
            raw_days = [raw_days]         # CSV 里只填了一个数字（如 "0"）
        d["closed_weekdays"] = [int(float(x)) for x in raw_days]

        # 契约只增字段：数据里多出来的列在旧代码里应当被忽略，而不是让整行报废。
        # （与 PlanRequest.from_dict 同一套哲学）
        known = set(POI.__dataclass_fields__)
        d = {k: v for k, v in d.items() if k in known}

        for k in ("lat", "lon", "stay_min", "cost", "score"):
            if k in d and d[k] is not None and d[k] != "":
                d[k] = float(d[k]) if k in ("lat", "lon", "cost", "score") else int(float(d[k]))
        return POI(**d)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class TravelEdge:
    """两点之间的已知交通信息；data/travel_matrix.csv 的一行。缺失时由 engine/geo.py 估算。"""

    from_id: str
    to_id: str
    mode: str = "walk"
    minutes: float = 0.0
    distance_km: float = 0.0
    cost: float = 0.0


@dataclass(frozen=True)
class Transport:
    """行程项上挂的"怎么去"信息。"""

    mode: str = "start"                   # 当天第一项固定为 "start"
    minutes: float = 0.0
    distance_km: float = 0.0
    cost: float = 0.0


# ---------------------------------------------------------------- 行程输出


@dataclass
class ItineraryItem:
    """行程中的一站。"""

    seq: int                              # 当天序号，从 1 开始
    poi_id: str
    name: str
    lat: float = 0.0                      # 由引擎从 POI 复制，UI 画地图用（避免 UI 直连数据层）
    lon: float = 0.0
    arrive: str = "09:00"                 # "HH:MM"
    leave: str = "10:00"                  # "HH:MM"
    stay_min: int = 60
    cost: float = 0.0
    transport: Transport = field(default_factory=Transport)   # 从上一站到本站
    reason: str = ""                      # 可解释性输出：为什么选它 / 为什么排这时

    # ---- v1.2 追加 ----
    category: str = ""                    # 分类，UI 按类型上色用
    address: str = ""                     # 人类可读地址
    tips: str = ""                        # 解说/贴士（LLM narrate 生成，可为空）
    flags: list[str] = field(default_factory=list)   # 风险标记：rain_risk / closed_today / queue_long
    url: str = ""                         # 详情链接

    # ---- v1.1(B2) 追加：等开门单独计时，不计入停留 ----
    wait_min: int = 0                     # arrive 比「到站时刻」多等了几分钟（开门时间约束）

    # ---- v1.1(E3) 追加：碎片时间任务（移动片/等待片里能做的事）----
    tasks: list[dict] = field(default_factory=list)   # [{task_id,name,duration_min,consumes,desc}]

    # ---- v1.6.7 追加：这一站的坐标是"查证过的"还是"手填近似值" ----
    # 直接复制 POI 的 source/source_date：地图要据此把未核实的点画成空心，
    # 否则用户会以为"点落在隔壁楼"是引擎的锅（实际是数据里那行坐标本来就不准）。
    source: str = ""                      # seed | amap | osm | llm
    source_date: str = ""                 # "YYYY-MM-DD"；空 = 未核实

    # ---- v1.6.8 追加：锚点晚到多少分钟 ----
    # 早到 → 0（有 wait_min 记等待）；晚到 → 实际到达比锚点晚几分钟。
    # 有了它，时间表就不会再出现"14:40 出发、却写 14:30 到场"的自相矛盾。
    late_min: int = 0

    @staticmethod
    def from_dict(d: dict[str, Any]) -> "ItineraryItem":
        d = dict(d or {})
        d["transport"] = Transport(**(d.pop("transport", None) or {}))
        return ItineraryItem(**d)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class DayPlan:
    """一天的行程。"""

    day_index: int = 1                    # 从 1 开始
    items: list[ItineraryItem] = field(default_factory=list)
    total_cost: float = 0.0
    total_stay_min: int = 0
    total_travel_min: float = 0.0
    total_distance_km: float = 0.0

    # ---- v1.2 追加 ----
    date: str = ""                        # "YYYY-MM-DD"
    weather: str = ""                     # 天气摘要，人类可读
    theme: str = ""                       # 当天主题（如"老城漫步"）

    # ---- v1.1(E3) 追加 ----
    task_min: int = 0                     # 当天被碎片任务占用的分钟数（不占地点停留）

    def refresh_stats(self) -> None:
        """由 items 汇总当天统计。引擎生成完必须调一次。"""
        self.total_cost = round(sum(i.cost + i.transport.cost for i in self.items), 2)
        self.total_stay_min = sum(i.stay_min for i in self.items)
        self.total_travel_min = round(sum(i.transport.minutes for i in self.items), 1)
        self.total_distance_km = round(sum(i.transport.distance_km for i in self.items), 2)

    @staticmethod
    def from_dict(d: dict[str, Any]) -> "DayPlan":
        d = dict(d or {})
        d["items"] = [ItineraryItem.from_dict(x) for x in d.pop("items", [])]
        return DayPlan(**d)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class PlanMetrics:
    """评分指标，全部归一到 0~1，越大越好。"""

    satisfaction: float = 0.0             # 兴趣/标签匹配度
    cost: float = 0.0                     # 预算友好度
    time: float = 0.0                     # 时间利用率
    distance: float = 0.0                 # 路程紧凑度
    feasibility: float = 1.0              # 1.0 = 零硬约束违规；有违规按条扣分

    def overall(self, weights: dict[str, float] | None = None) -> float:
        w = weights or {"satisfaction": 0.5, "cost": 0.2, "time": 0.2, "distance": 0.1}
        vals = {
            "satisfaction": self.satisfaction,
            "cost": self.cost,
            "time": self.time,
            "distance": self.distance,
        }
        s = sum(vals[k] * w.get(k, 0.0) for k in vals)
        return round(s * self.feasibility, 4)

    @staticmethod
    def from_dict(d: dict[str, Any]) -> "PlanMetrics":
        return PlanMetrics(**(d or {}))

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class PlanResponse:
    """引擎唯一输出。"""

    request: PlanRequest
    days: list[DayPlan] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)   # 人类可读的降级/违规说明
    metrics: PlanMetrics = field(default_factory=PlanMetrics)
    strategy: str = ""                    # 用了哪个策略（写进结果，便于复现）
    scenario: str = ""                    # 用了哪个场景配置
    generated_at: str = ""                # ISO 时间字符串

    # ---- v1.2 追加 ----
    meta: dict[str, Any] = field(default_factory=dict)      # 扩展口袋：数据来源/耗时/降级链留痕
    realtime: dict[str, Any] = field(default_factory=dict)  # 本次使用的实时快照，便于回放

    # ---- 序列化 ----
    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=2)

    @staticmethod
    def from_dict(d: dict[str, Any]) -> "PlanResponse":
        d = d or {}
        return PlanResponse(
            request=PlanRequest.from_dict(d.get("request") or {}),
            days=[DayPlan.from_dict(x) for x in d.get("days", [])],
            warnings=list(d.get("warnings", [])),
            metrics=PlanMetrics.from_dict(d.get("metrics") or {}),
            strategy=d.get("strategy", ""),
            scenario=d.get("scenario", ""),
            generated_at=d.get("generated_at", ""),
            meta=dict(d.get("meta") or {}),
            realtime=dict(d.get("realtime") or {}),
        )

    @staticmethod
    def from_json(text: str) -> "PlanResponse":
        return PlanResponse.from_dict(json.loads(text))


# ---------------------------------------------------------------- 约束违规


@dataclass(frozen=True)
class Violation:
    """一条硬约束违规。constraints.py 产出，写进 warnings，不抛异常。"""

    code: str        # BUDGET_OVER / TIME_WINDOW / CLOSED / DUPLICATE / NO_CANDIDATE
    message: str
    day_index: int | None = None
    poi_id: str | None = None

    def __str__(self) -> str:             # 直接塞进 warnings 列表
        loc = "" if self.day_index is None else "[Day%s] " % self.day_index
        return "%s%s: %s" % (loc, self.code, self.message)
