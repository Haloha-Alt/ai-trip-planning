# @author: 甲
# @reviewer: 乙
# @since: 2026-10-27
"""数据层唯一出口。

铁律：只有本模块允许读 data/*.csv。engine 与 ui 都必须通过这里的函数拿数据，
这样将来把 CSV 换成数据库 / 网络接口时，改动只发生在这一个文件里。

对外只暴露四个函数：
    load_pois(cfg, city="")                     -> list[POI]
    load_matrix(cfg, city="")                   -> list[TravelEdge]
    get_poi(poi_id, cfg, city="")               -> POI | None
    get_matrix_edge(a_id, b_id, cfg, city="")   -> Transport | None   （查不到返回 None，由 engine/geo.py 估算兜底）

**city 是数据路由，不是代码分支**（v1.2）：
    city 传了且注册表里有 → 读 data/cities/<key>/pois.csv；
    city 为空 / 未注册 / 文件缺失 → 回退到场景配置里的 poi_file。
    所以存量调用（不传 city）的行为与改造前**逐字一致**，零回归。

v1.6 访客多校区：`poi_routing = "campus_visit"` 的场景（visit.toml）改由
**高校注册表的 visit_poi** 决定读哪份校内点位表，场景里的路径只兜底。
"""

from __future__ import annotations

import csv
import threading
from pathlib import Path

from data.cities import city_info as _city_info
from data.cities import matrix_path as _city_matrix_path
from data.cities import poi_path as _city_poi_path
from data.cities import resolve_city as _resolve_city
from data.cities import has_matrix as _city_has_matrix
from data.cities import visit_poi_path as _visit_poi_path
from engine.config import ScenarioConfig, load_scenario
from engine.models import POI, Transport, TravelEdge

ROOT = Path(__file__).resolve().parent          # data/
DATA_DIR = ROOT

# 模块级只读缓存：Streamlit 长驻进程下避免每次交互都重读磁盘。
# 骨架阶段改了 CSV 想立刻生效，调用 clear_cache() 即可（或重启 streamlit）。
# key 用"解析后的文件路径"，城市不同文件就不同，天然不串味。
_POI_CACHE: dict[str, list[POI]] = {}
_MATRIX_CACHE: dict[str, list[TravelEdge]] = {}

# v4.9：当前线程内的"实测边"覆盖（真实耗时重排用）。
# 用 thread-local 而不是全局字典 + 锁：重排只影响自己这条线程，
# 不会让别的请求读到它，也不会因为持锁把别的规划请求堵住。
_RUNTIME_TLS = threading.local()


class runtime_edges:
    """上下文管理器：在 `with` 内用实测边覆盖矩阵查询，退出后恢复原状。

    为什么不用全局变量常驻：服务是多线程的，一个请求的路况不能泄漏到另一个请求；
    而且评测基线要求"同一输入同一结果"，常驻覆盖会让结果不可复现。
    """

    def __init__(self, edges: list[TravelEdge]):
        self.edges = list(edges or [])

    def __enter__(self):
        self._prev = getattr(_RUNTIME_TLS, "edges", None)
        _RUNTIME_TLS.edges = {(e.from_id, e.to_id): e
                              for e in self.edges if e.from_id and e.to_id}
        return self

    def __exit__(self, *exc):
        _RUNTIME_TLS.edges = self._prev
        return False

# 同一个未注册城市只提醒一次，避免每次交互刷屏
_UNKNOWN_CITY_WARNED: set[str] = set()


def clear_cache() -> None:
    """清空缓存。改了 CSV 之后调用它。"""
    _POI_CACHE.clear()
    _MATRIX_CACHE.clear()
    _LM_CACHE.clear()
    _LT_CACHE.clear()
    _TASK_CACHE.clear()
    _CITY_TABLE_CACHE.clear()


def _resolve(cfg: ScenarioConfig | None) -> ScenarioConfig:
    return cfg if cfg is not None else load_scenario()


def _poi_file_for(city: str, cfg: ScenarioConfig) -> str:
    """按城市挑 POI 文件；城市未知时提醒一次并回退。

    优先级（v1.6.3 起）：
    **城市约会表（仅 city_date 场景）> 高校访客表（仅 campus_visit 场景）
    > 场景显式指定 > 城市注册表 > 内置默认**

    v1.6.3 约会模式独立化：`poi_routing = "city_date"` 的场景（date）以
    **城市**为地点，读每个城市自己的 `cities/<key>/pois_date.csv`。
    该城市没建约会数据包时**不借别人的**（与矩阵同一口径：宁缺毋假），
    返回一个不存在的路径让 load_pois 得到空表，由上层如实说"暂无约会数据"。
    这里场景里写的路径退居"未注册城市 / 老调用（不传 city）"的兜底。

    `poi_routing = "campus_visit"` 的语义（v1.6）不变：visit 场景让**高校注册表**
    说了算，否则选哈工大 / 清华也会读到大连的点位 —— 换学校等于没换数据。
    """
    routing = getattr(cfg, "poi_routing", "")
    # v3.7 生活模式：`city_pois:<文件名>` —— 每个模式在自己的城市数据包里放一份
    # 点位表（pois_food.csv / pois_gift.csv），语义与 city_date 完全一致：
    # 该城市没建这个包就**不借别人的**，返回不存在的路径让上层如实报"暂无数据"。
    if routing.startswith("city_pois:") and city:
        info = _city_info(city)
        if info is not None:
            rel = "cities/%s/%s" % (info.key, routing.split(":", 1)[1])
            if (DATA_DIR / rel).exists():
                return rel
            if rel not in _UNKNOWN_CITY_WARNED:
                _UNKNOWN_CITY_WARNED.add(rel)
                print("[warn] 城市 '%s' 没有这个模式的数据包（%s），候选池为空"
                      % (city, rel))
            return rel                      # 不存在 → _read_csv 返回空表
    if routing == "city_date" and city:
        info = _city_info(city)
        if info is not None:
            rel = "cities/%s/pois_date.csv" % info.key
            if (DATA_DIR / rel).exists():
                return rel
            if city not in _UNKNOWN_CITY_WARNED:
                _UNKNOWN_CITY_WARNED.add(city)
                print("[warn] 城市 '%s' 没有自己的约会数据包（%s），候选池为空"
                      % (city, rel))
            return rel                      # 不存在 → _read_csv 返回空表

    if routing == "campus_visit" and city:
        info = _city_info(city)
        if info is not None and info.kind == "campus":
            rel = _visit_poi_path(city, "")
            if rel and (DATA_DIR / rel).exists():
                return rel
        elif info is not None:
            # v3.2 数据齐全修复：普通城市 + 访客场景，读**该城市自己的**基础
            # 点位表，绝不能落到 cfg.poi_file —— visit.toml 里那份是大连理工
            # 的校内表（cities/dalian/pois_campus.csv）。否则「北京 + 访客」
            # 会悄悄排出大连的 114 个校内点，页面看起来能跑，实际是借数据。
            rel = _city_poi_path(city, "pois.csv")
            if rel and (DATA_DIR / rel).exists():
                return rel

    if cfg.poi_file and cfg.poi_file != "pois.csv" and (DATA_DIR / cfg.poi_file).exists():
        return cfg.poi_file
    resolved = _city_poi_path(city, cfg.poi_file)
    if city and resolved == cfg.poi_file and _resolve_city(city) is None:
        if city not in _UNKNOWN_CITY_WARNED:
            _UNKNOWN_CITY_WARNED.add(city)
            print("[warn] 城市 '%s' 未在 data/cities/registry.toml 注册，回退到默认数据 %s"
                  % (city, cfg.poi_file))
    return resolved


def _matrix_file_for(city: str, cfg: ScenarioConfig) -> str:
    """挑矩阵文件。**注册过但没有自己矩阵的城市，不要再借用别的城市的边。**

    以前这里无脑回退到场景的 `matrix_file`：选「北京」时会读到 `data/travel_matrix.csv`
    里 P001–P008 那几条占位边 —— 北京的点是 BJ001…，一条都命中不了，
    于是"矩阵存在"这件事是假的，真实覆盖度也看不出来。现在直接返回空，
    全部走 `engine/geo.py` 的直线估算，并让 `meta.data.matrix_edges = 0` 说出来。
    """
    if not city:
        return cfg.matrix_file
    if _resolve_city(city) is None:              # 未注册城市：保持老行为（回退并提醒）
        return cfg.matrix_file
    if _city_has_matrix(city):
        return _city_matrix_path(city, cfg.matrix_file)
    if city not in _UNKNOWN_CITY_WARNED:
        _UNKNOWN_CITY_WARNED.add(city)
        print("[warn] 城市 '%s' 没有自己的交通矩阵，在途时间全部按直线估算" % city)
    return ""                                     # 空文件名 → load_matrix 返回空表


_ENCODINGS = ("utf-8-sig", "gbk")      # 顺序不能反：utf-8-sig 也能读无 BOM 的 UTF-8


def _read_csv(name: str) -> list[dict]:
    """按 utf-8-sig -> gbk 依次尝试，返回"每行一个 dict"的列表（绝不崩）。

    为什么用标准库 csv 而不是第三方库：
    数据层只读两张小表，csv 完全够用；少一个重依赖，
    就少一类"别人机器上装不上 / DLL 被策略拦"的现场事故 —— 答辩机器不受控，这点很值钱。

    为什么不让异常抛出去：data/README.md 承诺"不会让整个程序崩掉"，
    抛异常会让 Streamlit 页面直接白屏。所以兜底成空表，但错误信息要够响，
    并且在 load_pois / load_matrix 里再补一条"解析出 0 行"的提醒。
    """
    path = DATA_DIR / name
    if not path.exists():
        print("[error] 找不到数据文件：%s" % path)
        return []

    last_err: Exception | None = None
    for enc in _ENCODINGS:
        try:
            with open(path, "r", encoding=enc, newline="") as f:
                return [dict(row) for row in csv.DictReader(f)]
        except UnicodeDecodeError as e:
            last_err = e
            print("[warn] %s 用 %s 解码失败，换下一种编码重试" % (path.name, enc))
        except (csv.Error, OSError) as e:
            print("[warn] %s 读取异常，按空表处理：%s" % (path.name, e))
            return []

    print("[error] %s 无法解码（已尝试 %s）。请用 Excel「另存为 → CSV UTF-8（带 BOM）」后重试。"
          % (path.name, "、".join(_ENCODINGS)))
    if last_err is not None:
        print("[error] 最后一次解码错误：%s" % last_err)
    return []


def _is_empty(v) -> bool:
    """csv 读出来全是字符串，所以"空"= None 或去掉空白后长度为 0。"""
    if v is None:
        return True
    if isinstance(v, str):
        return not v.strip()
    return False


def _extra_poi_files(city: str, cfg: ScenarioConfig) -> list[str]:
    """场景声明的附加点位表（v3.10）：先按城市目录找，再按 data/ 找；缺失静默跳过。

    静默是有意的：附加表是"可选增强"（特产店 / 机场 / 车站），
    没有它也不该让主线行程崩或刷一屏 error。
    """
    out: list[str] = []
    for name in (getattr(cfg, "extra_poi_files", None) or []):
        rel = str(name or "").strip()
        if not rel:
            continue
        if city:
            info = _city_info(city)
            key = info.key if info else str(city).strip()
            cand = "cities/%s/%s" % (key, rel)
            if (DATA_DIR / cand).exists():
                out.append(cand)
                continue
        if (DATA_DIR / rel).exists():
            out.append(rel)
    return out


def load_pois(cfg: ScenarioConfig | None = None, city: str = "") -> list[POI]:
    """读取 POI 表。字段缺失/空值一律走默认值，坏行跳过，绝不抛异常。

    city 非空时按 data/cities/registry.toml 路由到该城市的数据文件。
    v3.10：`cfg.extra_poi_files` 里的附加点位表会**并进来**（按 poi_id 去重，主表优先），
    供全程模式把"景点 + 特产店 + 机场/车站"放进同一张候选表。
    """
    cfg = _resolve(cfg)
    file = _poi_file_for(city, cfg)
    extras = _extra_poi_files(city, cfg)
    key = "|".join([file] + extras)
    if key in _POI_CACHE:
        return _POI_CACHE[key]

    rows: list[dict] = []
    for name in [file] + extras:
        rows.extend(_read_csv(name))
    # 同一 poi_id 只留第一条（主表优先）；附加表里重复的点不会排两次
    seen: set[str] = set()
    merged: list[dict] = []
    for row in rows:
        pid = str(row.get("poi_id") or "").strip()
        if pid and pid in seen:
            continue
        seen.add(pid)
        merged.append(row)
    rows = merged
    pois: list[POI] = []
    for row in rows:
        # 去掉空值，让 dataclass 用默认值兜底
        d = {k: (None if _is_empty(v) else v) for k, v in row.items()}
        d = {k: v for k, v in d.items() if v is not None}
        for required in ("poi_id", "name", "category", "lat", "lon"):
            if required not in d:
                d[required] = "" if required != "lat" and required != "lon" else 0.0
        d["poi_id"] = str(d["poi_id"])
        try:
            pois.append(POI.from_dict(d))
        except Exception as e:                      # 坏行跳过，不拖垮整张表
            print("[warn] skip bad POI row %s: %s" % (d.get("poi_id"), e))

    if not pois:
        # 解析出 0 条通常不是"数据为空"，而是编码错了或列名被改过。
        # 这里不缓存，方便你改完 CSV 直接重跑就生效。
        print("[error] %s 解析出 0 条 POI，请检查编码与列名（对照 data/README.md）" % file)
        return pois

    _POI_CACHE[key] = pois
    return pois


def load_matrix(cfg: ScenarioConfig | None = None, city: str = "") -> list[TravelEdge]:
    """读取距离/耗时矩阵。允许不完整 —— 缺的边由 engine/geo.py 估算。

    city 非空时优先读该城市的矩阵；没有就回退到场景配置的 matrix_file。
    """
    cfg = _resolve(cfg)
    file = _matrix_file_for(city, cfg)
    if not file:                                  # 该城市没有自己的矩阵：全部交给估算
        return []
    key = file
    if key in _MATRIX_CACHE:
        return _MATRIX_CACHE[key]

    rows = _read_csv(file)
    edges: list[TravelEdge] = []
    for row in rows:
        d = {k: (None if _is_empty(v) else v) for k, v in row.items()}
        d = {k: v for k, v in d.items() if v is not None}
        if "from_id" not in d or "to_id" not in d:
            continue
        try:
            edges.append(
                TravelEdge(
                    from_id=str(d["from_id"]),
                    to_id=str(d["to_id"]),
                    mode=str(d.get("mode", "walk")),
                    minutes=float(d.get("minutes", 0.0)),
                    distance_km=float(d.get("distance_km", 0.0)),
                    cost=float(d.get("cost", 0.0)),
                )
            )
        except Exception as e:
            print("[warn] skip bad matrix row: %s" % e)

    _MATRIX_CACHE[key] = edges
    return edges


def get_poi(poi_id: str, cfg: ScenarioConfig | None = None, city: str = "") -> POI | None:
    """按主键取单个 POI，取不到返回 None。"""
    for p in load_pois(cfg, city):
        if p.poi_id == poi_id:
            return p
    return None


def get_matrix_edge(a_id: str, b_id: str, cfg: ScenarioConfig | None = None,
                    city: str = "", mode: str = "") -> Transport | None:
    """查两个 POI 之间的已知交通边。

    - 双向都能查（矩阵里只写了一边也能命中）
    - 查不到返回 None，调用方应当回退到 `engine/geo.py` 的 `estimate_edge()`
    - `mode` 非空时只认该方式的边：矩阵里存的是"步行 112 分钟"，
      就不能拿它去顶"公共交通"方案 —— 那是两套完全不同的时间尺度。
      方式对不上时返回 None，让估算按用户选的方式重算。
    """
    if not a_id or not b_id or a_id == b_id:
        return None
    # v4.9：实测边的优先级最高（只在 runtime_edges 上下文里存在，且只对当前线程可见）
    runtime = getattr(_RUNTIME_TLS, "edges", None) or {}
    hit = runtime.get((a_id, b_id)) or runtime.get((b_id, a_id))
    if hit is not None and (not mode or hit.mode == mode):
        return Transport(mode=hit.mode, minutes=hit.minutes,
                         distance_km=hit.distance_km, cost=hit.cost)
    for e in load_matrix(cfg, city):
        if (e.from_id == a_id and e.to_id == b_id) or (e.from_id == b_id and e.to_id == a_id):
            if mode and e.mode != mode:
                continue
            return Transport(
                mode=e.mode,
                minutes=e.minutes,
                distance_km=e.distance_km,
                cost=e.cost,
            )
    return None


# ---------------------------------------------------------------- v1.6.5 城市补充数据
# 地标（出发/返回锚点）与末班时刻表：都是 data/cities/<key>/ 下的可选小表，
# 没建就返回空 —— 引擎与导出层如实说"没有这份资料"，绝不编。

_LM_CACHE: dict[str, list[dict]] = {}
_LT_CACHE: dict[str, list[dict]] = {}
_TASK_CACHE: dict[str, list[dict]] = {}
# v3.7：生活模式的"城市侧表"（美食菜品/伴手礼/夜间/亲子/独处），同一个读取器，
# 按文件名分键缓存。它们都是**可选**的：没建就返回空表，由服务层如实说"暂无数据"。
_CITY_TABLE_CACHE: dict[str, list[dict]] = {}


def _city_table(city: str, filename: str, cache: dict) -> list[dict]:
    """读 data/cities/<key>/<filename>；城市未注册或文件缺失 → 空表（不提醒刷屏）。"""
    if not city:
        return []
    info = _city_info(city)
    key = (info.key if info else str(city).strip().lower()) + "/" + filename
    if key in cache:
        return cache[key]
    path = DATA_DIR / "cities" / (info.key if info else str(city).strip()) / filename
    rows = _read_csv(str(path.relative_to(DATA_DIR))) if path.exists() else []
    out: list[dict] = []
    for row in rows:
        d = {k: (v.strip() if isinstance(v, str) else v) for k, v in row.items() if not _is_empty(v)}
        if d:
            out.append(d)
    cache[key] = out
    return out


def load_landmarks(cfg: ScenarioConfig | None = None, city: str = "") -> list[dict]:
    """城市地标表（出发/返回锚点）：name/lat/lon/note/source_date。缺失返回空表。"""
    return _city_table(city, "landmarks.csv", _LM_CACHE)


def load_last_trains(cfg: ScenarioConfig | None = None, city: str = "") -> list[dict]:
    """城市末班时刻表：kind/line/direction/station/last_time/source_date。缺失返回空表。"""
    return _city_table(city, "last_trains.csv", _LT_CACHE)


def load_tasks(cfg: ScenarioConfig | None = None, city: str = "") -> list[dict]:
    """城市碎片任务表（E3）：task_id/name/duration_min/consumes/tags/desc。缺失返回空表。"""
    return _city_table(city, "tasks.csv", _TASK_CACHE)


# ---------------------------------------------------------------- v3.7 生活模式数据包
# 约定：`data/cities/<key>/<文件名>`，一行为一条事实；列名由各模式服务层解释。
# 为什么用**城市侧表**而不是往 POI 契约里加字段：菜品/保质期/适龄这些语义只属于
# 某个模式，塞进 POI 会让 daily/visit 也被迫理解它们；契约保持稳定。

def city_packet(city: str, filename: str) -> list[dict]:
    """读一份城市侧表（缺失=空表，不抛异常）。公开给服务层用。"""
    return _city_table(city, filename, _CITY_TABLE_CACHE)


def has_city_file(city: str, filename: str) -> bool:
    """该城市有没有这份表 —— 用来如实回答"这个城市有没有这个模式的数据"。"""
    if not city:
        return False
    info = _city_info(city)
    key = info.key if info else str(city).strip()
    return (DATA_DIR / "cities" / key / filename).exists()


def load_food_guide(city: str = "") -> list[dict]:
    """美食事实层：poi_id / dishes / price / queue_min / taste / avoid / slot / note。"""
    return city_packet(city, "food_guide.csv")


def load_gifts(city: str = "") -> list[dict]:
    """伴手礼事实层（按商品成行）：shop_id / item / price / shelf_life / carry / for_gift / note。"""
    return city_packet(city, "gifts.csv")


def load_night_guide(city: str = "") -> list[dict]:
    """夜间事实层：poi_id / night_type / best_from / best_to / note。"""
    return city_packet(city, "night_guide.csv")


def load_family_guide(city: str = "") -> list[dict]:
    """亲子事实层：poi_id / age_min / age_max / stroller / baby_room / nap_ok / note。"""
    return city_packet(city, "family_guide.csv")


def load_solo_guide(city: str = "") -> list[dict]:
    """独处事实层：poi_id / quiet / bar_seat / solo_ok / stay_max / note。"""
    return city_packet(city, "solo_guide.csv")
