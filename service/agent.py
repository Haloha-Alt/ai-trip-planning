# @author: 助手
# @since: 2026-11-09
"""对话式入口：把"特殊需求"翻译成引擎能吃的槽位，再由规则引擎排。

为什么不让模型直接排行程
------------------------
`docs/26` 立过的规矩：**数字归引擎，模型只负责把话说顺**。对话入口也一样 ——
模型这一层只做三件事：

    1. 听懂用户这句话里**明确说过**的约束（几点、去哪、要回哪、别太赶…）
    2. 拿不准就**追问一句**（宁可多问一句，也不要猜一个假时刻）
    3. 把结果写成 JSON 槽位，交回服务端校验

所以本模块里没有任何"算时间"的代码：时刻、在途、停留全部来自
`service.usecases.plan_from_request`。模型胡编一个"18:00"没关系 ——
`_sanitize` 会校验格式、校验点位是否真的存在于点位表，编的一律丢弃并在
`ignored` 里如实列出。

降级路径（重要）
----------------
没配 `LLM_API_KEY`、模型超时、返回不是 JSON —— 全部退到**规则解析**
（`build_request(use_llm=False)` + `date_mode.query_overrides`）。
答辩现场断网时，对话入口照样能用，只是听不懂"下周三下午"这种相对时间。

会话
----
进程内存里的 `_SESSIONS`（带 TTL 与条数上限）。不做持久化是有意的：
这是"一次对话一个临时黑板"，不是用户档案；进程重启 = 重来。
"""

from __future__ import annotations

import json
import re
import time
from typing import Any

from engine.config import load_scenario
from engine.models import PlanRequest
from service.usecases import apply_overrides, build_request, llm_client, plan_from_request

SESSION_TTL = 2 * 3600          # 2 小时不用就清掉
SESSION_CAP = 200               # 最多留 200 个会话，防止内存无界
_SESSIONS: dict[str, dict[str, Any]] = {}

_TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
_SCENARIOS = ("daily", "visit", "date", "food", "gift", "night", "family", "solo", "journey")
# v3.7 生活模式 + v3.10 全程模式：不吃"槽位 → 通用排程"这条路，
# 直接交给模式服务层（它们要选餐段/选商品/选班次与住宿，还要出卡片）。
_LIFE_SCENARIOS = ("food", "gift", "night", "family", "solo", "journey")
_PACES = ("relaxed", "normal", "packed")

# 模型只能碰这些键 —— 白名单，不是黑名单，防止它顺手改引擎内部字段
SLOT_KEYS = ("city", "scenario", "start_time", "end_time", "days", "pace",
             "daily_budget", "travelers", "interests", "avoid", "must_visit",
             "waypoints", "origin", "return_to", "mobility", "zone", "anchors")

# 提示词刻意保持**极短**：校内网关这个"思考型"模型一看到复杂提示就先长篇推理，
# 反而吐不出 JSON（实测：同一句话，短提示 3/3 成功，带示例/字段清单 0/3）。
# 字段名的兜底交给 `_normalize_raw` 与 `KEY_ALIASES`，不靠提示词保证。
SYSTEM = ('你是结构化抽取器。输入一句话，输出 JSON：'
          '{"reply":"","slots":{},"ask":"","ready":true}。不要分析。')

# 模型偶尔会用中文键名（"出发时间"），这里统一映射回槽位名 ——
# 比在提示词里反复强调"必须用英文键"更可靠（实测 GLM/DeepSeek 都会漂）。
KEY_ALIASES = {
    "出发时间": "start_time", "开始时间": "start_time", "去的时间": "start_time",
    "结束时间": "end_time", "返回时间": "end_time", "回校时间": "end_time",
    "回学校时间": "end_time", "截止时间": "end_time", "回家时间": "end_time",
    "预算": "daily_budget", "人数": "travelers", "天数": "days",
    "必去": "must_visit", "必去地点": "must_visit", "想去": "must_visit",
    "要去": "must_visit", "地点": "must_visit",
    "返程地点": "return_to", "返回地点": "return_to", "回哪里": "return_to",
    "商圈": "zone", "出发地": "origin", "起点": "origin",
    "兴趣": "interests", "不要": "avoid", "避开": "avoid",
    "节奏": "pace", "城市": "city",
    # 模型还会把槽位**拍平**输出（不是嵌套 slots），这些扁平键也认
    "departure_time": "start_time", "start": "start_time", "starttime": "start_time",
    "return_time": "end_time", "end": "end_time", "returntime": "end_time",
    "return_location": "return_to", "return_to_place": "return_to",
    "first_activity": "must_visit", "places": "must_visit", "visit": "must_visit",
    "movie_poi": "anchors", "cinema": "anchors",
}

# 值里出现这些字，说明这一项是"看电影"的时间 → 变成锚点
_MOVIE_KEYS = ("电影", "场次", "影院", "观影", "movie", "cinema", "showtime")
_MEAL_KEYS = ("吃饭", "午饭", "晚饭", "用餐", "餐")


def _to_hhmm(value: Any) -> str:
    """把模型给的各种时间写法统一成 HH:MM（已经是就从).

    模型经常直接抄用户原话："下午两点""六点半""十一点前"。
    这些能直接喂 `service.date_mode._chinese_time_to_hhmm` 归一化 ——
    与其在提示词里求它写 24 小时制，不如自己转一遍更稳。
    """
    s = _clean_str(value, 24)
    if not s:
        return ""
    if _TIME_RE.match(s):
        return s
    try:
        from service.date_mode import _chinese_time_to_hhmm

        got = _chinese_time_to_hhmm(s)
        if got:
            return got[0][0]
    except Exception:                       # noqa: BLE001
        pass
    try:
        from llm.parser import _extract_time

        a, _b = _extract_time(s)
        return a or ""
    except Exception:                       # noqa: BLE001
        return ""


def _normalize_raw(raw: dict[str, Any], city: str, scenario: str) -> dict[str, Any]:
    """中文键名/中文时间 → 槽位。顺带把"电影时间"提升成锚点。

    这一层存在的原因是实测出来的：模型很听话地输出了
    `{"出发时间":"下午两点","电影时间":"六点半","回校时间":"十一点前"}`，
    键名和值都是中文。与其反复调提示词，不如按"模型给意图、我们归一化"分工。
    """
    from service.date_mode import default_cinema

    out: dict[str, Any] = {}
    anchors: list[dict[str, Any]] = []
    for k, v in (raw or {}).items():
        key = str(k).strip()
        movie = any(w in key for w in _MOVIE_KEYS)
        meal = any(w in key for w in _MEAL_KEYS) and not movie

        if movie and not isinstance(v, (list, dict)):
            # v3.4：模型常把「18:05 到 20:25」拆成"开场"和"散场"两个键，
            # 两个都当锚点就会同一家影院排两遍（DUPLICATE、总价翻倍）。
            # 带"结束/散场/末/end/until"的键直接忽略 —— 只要开场那一个。
            if any(w in key.lower() for w in ("结束", "散场", "末", "end", "until", "return")):
                continue
            t = _to_hhmm(v)
            if t:
                anchors.append({"poi": default_cinema(city, ""), "time": t,
                                "label": "电影开场"})
            continue
        if meal and not isinstance(v, (list, dict)):
            continue                        # 吃饭交给引擎的饭点规则，不做锚点

        canon = KEY_ALIASES.get(key, key)
        if canon in ("start_time", "end_time"):
            t = _to_hhmm(v)
            if t:
                out[canon] = t
            continue
        out[canon] = v

    if anchors:
        exist = out.get("anchors") if isinstance(out.get("anchors"), list) else []
        # 同一部片的开场只留最早那个（模型有时把相邻时刻也标成电影时间）
        picked: list[dict[str, Any]] = []
        for a in anchors:
            if any(b.get("time") == a["time"] for b in exist + picked):
                continue
            picked.append(a)
        if len(picked) > 1:
            same_poi = [a for a in picked if a.get("poi") == picked[0].get("poi")]
            if len(same_poi) == len(picked):
                picked = sorted(picked, key=lambda x: _hhmm_min(str(x.get("time"))) or 0)[:1]
        out["anchors"] = exist + picked
    return out


def _extract_payload(text: str) -> dict[str, Any] | None:
    """从模型的自由文本里挖出那个 JSON 对象。

    为什么不用 `json_chat`：校内网关的 DeepSeek-V4 会先输出一段推理再给 JSON，
    `json_chat` 严格解析就会报"返回的不是 JSON"，整轮白跑。这里改成
    **花括号配对扫描 + 只认带 slots/reply 的对象**，把"爱思考"的模型也能用起来。
    """
    s = text or ""
    depth = 0
    start = -1
    candidates: list[str] = []
    in_str = False
    esc = False
    for i, ch in enumerate(s):
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            if depth == 0:
                start = i
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0 and start >= 0:
                candidates.append(s[start:i + 1])
                start = -1
    best: dict[str, Any] | None = None
    for c in candidates:
        try:
            obj = json.loads(c)
        except Exception:                   # noqa: BLE001
            continue
        if not isinstance(obj, dict):
            continue
        if "slots" in obj or "reply" in obj or "ask" in obj:
            best = obj
    return best


# ---------------------------------------------------------------- 会话

def _now() -> float:
    return time.time()


def _gc() -> None:
    dead = [k for k, v in _SESSIONS.items() if _now() - v.get("updated", 0) > SESSION_TTL]
    for k in dead:
        _SESSIONS.pop(k, None)
    if len(_SESSIONS) > SESSION_CAP:
        oldest = sorted(_SESSIONS.items(), key=lambda kv: kv[1].get("updated", 0))
        for k, _ in oldest[: len(_SESSIONS) - SESSION_CAP]:
            _SESSIONS.pop(k, None)


def get_session(session_id: str = "") -> dict[str, Any]:
    """取会话（没有就建）。返回的 dict 就是黑板，调用方可以直接改。"""
    _gc()
    sid = (session_id or "").strip()
    if not sid:
        from service import session as _session

        sid = _session.new_id()          # 与 /api/adjust 共用一套 id 规则，便于接着调整
    s = _SESSIONS.get(sid)
    if s is None:
        s = {"id": sid, "slots": {}, "history": [], "updated": _now(), "turns": 0}
        _SESSIONS[sid] = s
    return s


def reset_session(session_id: str) -> bool:
    return _SESSIONS.pop((session_id or "").strip(), None) is not None


# ---------------------------------------------------------------- 校验

def _poi_index(city: str, scenario: str) -> tuple[set[str], set[str]]:
    """(可用 id, 可用名称) —— 校验"用户说的地点到底存不存在"。"""
    from data.loader import load_pois

    try:
        pois = load_pois(load_scenario(scenario), city)
    except Exception:                       # noqa: BLE001
        return set(), set()
    ids = {p.poi_id for p in pois}
    names = {p.name for p in pois}
    for p in pois:                          # 短名也算（"星海渔港" ↔ "星海渔港(星海广场店)"）
        names.add(re.split(r"[（(]", p.name)[0].strip())
    return ids, names


def _clean_str(v: Any, limit: int = 40) -> str:
    return re.sub(r"\s+", " ", str(v or "")).strip()[:limit]


def _canon_names(city: str, scenario: str) -> dict[str, str]:
    """短名/简称 → 点位表里的全名（"雕塑公园" → "大连雕塑公园"）。"""
    from data.loader import load_pois

    out: dict[str, str] = {}
    try:
        pois = load_pois(load_scenario(scenario), city)
    except Exception:                       # noqa: BLE001
        return out
    for p in pois:
        out[p.name] = p.name
        short = re.split(r"[（(]", p.name)[0].strip()
        out.setdefault(short, p.name)
        for cut in range(1, max(1, len(short) - 2)):
            out.setdefault(short[cut:], p.name)
    return out


def _sanitize(raw: dict[str, Any], city: str, scenario: str,
              warn: list[str]) -> dict[str, Any]:
    """把模型（或规则）吐出来的槽位洗一遍：只留认识的键、只留合法的值。

    这一步是整个对话入口的**安全阀**：模型再怎么胡说，能进引擎的只有
    "格式正确 + 点位真实存在"的约束，其余全部进 `warn`。
    """
    out: dict[str, Any] = {}
    raw = raw or {}
    # 中文键名 → 槽位名（模型漂移的兜底，见 KEY_ALIASES 注释）
    raw = {KEY_ALIASES.get(str(k).strip(), k): v for k, v in raw.items()}

    if raw.get("city"):
        c = _clean_str(raw["city"], 20)
        from data.cities import resolve_city as _rc

        got = _rc(c)
        if got:
            out["city"] = got              # 顺手归一化成 key（"大连"→"dalian"）
        else:
            # v3.5：模型给的 city 不再来者不拒。认不出的目的地进不了引擎，
            # 也不能静默丢掉 —— 那样会退回默认城市接着排，用户看到的就是
            # "说去秦皇岛、排出来全是大连"。用 _unknown_city 带给上层如实回复。
            out["_unknown_city"] = c
            warn.append("目的地「%s」不在支持列表里，已忽略" % c)
    if raw.get("scenario") in _SCENARIOS:
        out["scenario"] = raw["scenario"]

    for key in ("start_time", "end_time"):
        v = _clean_str(raw.get(key), 5)
        if not v:
            continue
        if _TIME_RE.match(v):
            out[key] = v
        else:
            warn.append("%s「%s」不是 HH:MM，已忽略" % (key, v))

    if "days" in raw:
        try:
            out["days"] = max(1, min(7, int(raw["days"])))
        except (TypeError, ValueError):
            warn.append("days 不是整数，已忽略")
    if "travelers" in raw:
        try:
            out["travelers"] = max(1, min(20, int(raw["travelers"])))
        except (TypeError, ValueError):
            pass
    if "daily_budget" in raw:
        try:
            out["daily_budget"] = max(0.0, float(raw["daily_budget"]))
        except (TypeError, ValueError):
            warn.append("预算不是数字，已忽略")
    if raw.get("pace") in _PACES:
        out["pace"] = raw["pace"]
    if raw.get("mobility") in ("walk", "transit", "drive"):
        out["mobility"] = raw["mobility"]
    for key in ("zone", "origin"):
        if raw.get(key):
            out[key] = _clean_str(raw[key], 20)

    ids, names = _poi_index(out.get("city") or city, out.get("scenario") or scenario)
    canon = _canon_names(out.get("city") or city, out.get("scenario") or scenario)

    def _known(place: str) -> bool:
        p = _clean_str(place, 40)
        return bool(p) and (p in ids or p in names or p in canon
                            or any(p in n for n in names if len(p) >= 3))

    def _canon(place: str) -> str:
        """用户写"雕塑公园"，点位表叫"大连雕塑公园" → 统一成表里的全名。

        不统一会出两个错：① 必去点排不进去（`_mandatory_head` 按全名查）；
        ② 排进去了也会报 MUST_VISIT_MISS（校验按字符串比）。
        """
        p = _clean_str(place, 40)
        if p in ids:
            return p
        return canon.get(p, p)

    for key in ("must_visit", "waypoints"):
        vals = raw.get(key)
        if isinstance(vals, str):           # 模型常把"必去"写成单个字符串
            vals = [vals]
        if not isinstance(vals, (list, tuple)):
            continue
        keep = []
        for v in vals:
            p = _clean_str(v, 40)
            if _known(p):
                keep.append(_canon(p))
            elif p:
                warn.append("点位「%s」不在点位表里，已忽略" % p)
        if keep:
            out[key] = keep

    if raw.get("return_to"):
        p = _clean_str(raw["return_to"], 40)
        if _known(p):
            out["return_to"] = _canon(p)
        elif p in ("学校", "宿舍", "校区"):
            out["return_to"] = p
        else:
            warn.append("返程点「%s」认不出，已忽略" % p)

    if isinstance(raw.get("interests"), (list, tuple)):
        out["interests"] = [_clean_str(x, 20) for x in raw["interests"] if _clean_str(x)][:8]
    if isinstance(raw.get("avoid"), (list, tuple)):
        out["avoid"] = [_clean_str(x, 20) for x in raw["avoid"] if _clean_str(x)][:8]

    anchors = raw.get("anchors")
    if isinstance(anchors, (list, tuple)):
        keep_a = []
        for a in anchors:
            if not isinstance(a, dict):
                continue
            poi = _clean_str(a.get("poi"), 40)
            t = _clean_str(a.get("time"), 5)
            if not poi or not _TIME_RE.match(t):
                warn.append("锚点格式不对，已忽略：%s" % json.dumps(a, ensure_ascii=False)[:60])
                continue
            if not _known(poi):
                warn.append("锚点地点「%s」不在点位表里，已忽略" % poi)
                continue
            item = {"poi": poi, "time": t}
            try:
                dur = int(a.get("duration_min") or 0)
                if 15 <= dur <= 360:
                    item["duration_min"] = dur
            except (TypeError, ValueError):
                pass
            if a.get("label"):
                item["label"] = _clean_str(a["label"], 16)
            keep_a.append(item)
        if keep_a:
            out["anchors"] = keep_a
    return out


def _hhmm_min(t: str) -> int | None:
    """"18:05" → 1085。非法返回 None（只用于锚点去重，不参与规划）。"""
    s = str(t or "").strip()
    if ":" not in s:
        return None
    try:
        h, m = s.split(":", 1)
        h, m = int(h), int(m)
    except (TypeError, ValueError):
        return None
    if not (0 <= h <= 23 and 0 <= m <= 59):
        return None
    return h * 60 + m


def _merge_anchors(base: list[Any], new: list[Any]) -> list[dict[str, Any]]:
    """锚点去重：同一个点位、同一时刻只留一个。

    v3.3 实测出来的坑：模型看到「18:05 到 20:25 的电影」时，会把**开场和散场**
    各输出成一个"电影时间"锚点，于是同一家影院排两遍、触发 DUPLICATE、
    总价翻倍（158 → 197）。规则是：同点位且时刻相同，或者时刻正好等于
    已有锚点的 开场+片长（就是散场），一律视为重复丢掉。
    """
    out = [dict(x) for x in (base or []) if isinstance(x, dict)]
    for a in (new or []):
        if not isinstance(a, dict):
            continue
        poi = str(a.get("poi") or "")
        t = str(a.get("time") or "")
        dup = False
        for b in out:
            if str(b.get("poi") or "") != poi:
                continue
            bt = str(b.get("time") or "")
            if t and t == bt:
                dup = True
                break
            dur = b.get("duration_min")
            try:
                dur = int(dur) if dur not in (None, "") else 0
            except (TypeError, ValueError):
                dur = 0
            tm, bm = _hhmm_min(t), _hhmm_min(bt)
            if dur and tm is not None and bm is not None and tm == bm + dur:
                dup = True
                break
        if not dup:
            out.append(a)
    return out


def _merge(base: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    """槽位合并：列表去重保序，标量新值覆盖旧值。"""
    out = dict(base)
    for k, v in (new or {}).items():
        if k == "anchors" and isinstance(v, list):
            out[k] = _merge_anchors(out.get(k) if isinstance(out.get(k), list) else [], v)
        elif isinstance(v, list) and isinstance(out.get(k), list):
            merged = list(out[k])
            for x in v:
                if x not in merged:
                    merged.append(x)
            out[k] = merged
        else:
            out[k] = v
    return out


# ---------------------------------------------------------------- 模型一轮

def _as_turn(data: Any) -> dict[str, Any] | None:
    """把模型的各种 JSON 形状收敛成 {reply, slots, ask, ready}。

    实测到的三种形状：
      1) 标准嵌套 {"reply","slots","ask","ready"}
      2) **拍平** {"departure_time":"14:00","movie_time":"18:05",...} ← 最多
      3) 只给 {"ask":"…"}（追问）
    不收敛就会"模型明明答了、我们却说模型不可用"（踩过）。
    """
    if not isinstance(data, dict):
        return None
    if "slots" in data and isinstance(data.get("slots"), dict):
        return data
    slots = {k: v for k, v in data.items()
             if str(k).lower() not in ("reply", "ask", "ready", "slots")}
    if not slots and not data.get("reply") and not data.get("ask"):
        return None
    return {"reply": data.get("reply", ""), "slots": slots,
            "ask": data.get("ask", "") or "", "ready": bool(data.get("ready", True))}


def _llm_turn(client, message: str, slots: dict[str, Any],
              history: list[dict[str, str]]) -> dict[str, Any] | None:
    """让模型只做"理解+追问"。任何异常都返回 None（交由规则兜底）。"""
    if client is None or not getattr(client, "enabled", False):
        return None
    known = {k: v for k, v in slots.items() if k in SLOT_KEYS}
    lines = ["已知（来自前几轮，用户可能补充或修改）：%s"
             % (json.dumps(known, ensure_ascii=False) if known else "（还没有）"),
             # v3.5：让模型把目的地城市交出来 —— 规则正则抓不到的句式
             # （"秦皇岛有什么好玩的"）靠这个兜住；认不出的由 _sanitize 校验。
             "若用户提到目的地城市，把它写进 slots 的 city（中文原名即可）。"]
    for h in history[-6:]:
        lines.append("%s：%s" % ("用户" if h.get("role") == "user" else "助手", h.get("text", "")))
    lines.append("用户这一轮：%s" % message)
    attempts = ["\n".join(lines), message]      # 失败一次就退到"只给这一句"
    for i, user_text in enumerate(attempts):
        try:
            try:
                data = client.json_chat(SYSTEM, user_text, task="parse")
                got = _as_turn(data)
                if got is not None:
                    return got
            except Exception:                   # noqa: BLE001
                pass
            text = client.chat(SYSTEM, user_text, task="parse")
            got = _as_turn(_extract_payload(text))
            if got is not None:
                return got
        except Exception:                       # noqa: BLE001
            if i == len(attempts) - 1:
                return None
    return None


# ---------------------------------------------------------------- 规则兜底

def _rule_turn(message: str, slots: dict[str, Any], city: str,
               scenario: str) -> dict[str, Any]:
    """没模型时：用现成的规则解析器抽（中文时刻、必去点、返程、商圈都认）。

    约会场景多走一层 `query_overrides`：它能认出"18:05 到 20:25 的电影"这种
    区间写法并给出片长，而通用的 `build_request` 只会把它当成起止时间。
    """
    from service.date_mode import default_cinema, query_overrides

    got: dict[str, Any] = {}
    if scenario == "date":
        q = query_overrides(message, city=city)
        if q.get("start_time"):
            got["start_time"] = q["start_time"]
        if q.get("return_by"):
            got["end_time"] = q["return_by"]
        if q.get("must_visit"):
            got["must_visit"] = list(q["must_visit"])
        if q.get("zone"):
            got["zone"] = q["zone"]
        if q.get("movie_time"):
            poi = q.get("movie_poi") or default_cinema(city, q.get("zone") or "")
            if poi:
                anchor = {"poi": poi, "time": q["movie_time"]}
                if q.get("movie_duration"):
                    anchor["duration_min"] = int(q["movie_duration"])
                got["anchors"] = [anchor]

    req = build_request(message, scenario=scenario, overrides={}, use_llm=False)
    # 只有这句话**自己提到了**出发/结束，才覆盖前几轮已经定下的时间。
    # 否则第二轮说"六点半要看电影"，会把第一轮的"两点出发"顶成 06:30（实测踩过）。
    says_start = any(k in message for k in ("出发", "出门", "动身", "开始"))
    says_end = any(k in message for k in ("回学校", "返校", "回校", "结束", "之前得走", "前走"))
    try:
        from llm.parser import _extract_time

        t_start, _t_end = _extract_time(message)
    except Exception:                       # noqa: BLE001
        t_start = ""
    # "我想出去玩"这种没时间的句子：不要拿场景默认 09:00 硬填，
    # 否则会直接排出一份行程、而不是先问一句（实测踩过）。
    #
    # v3.3 修：**专有解析优先**。约会分支已经从 `query_overrides` 拿到 14:00，
    # 通用解析器却会把句子里第一个时刻（18:05 的电影）当成出发时间，
    # 于是把 14:00 顶掉 → 一下午的行程全丢、必去点报 MUST_VISIT_MISS。
    # 只有专有解析没给 start_time 时才允许通用解析兜底。
    if not got.get("start_time") and t_start and req.start_time and (says_start or not slots.get("start_time")):
        got["start_time"] = req.start_time
    elif not got.get("start_time") and says_start and req.start_time and not slots.get("start_time"):
        got["start_time"] = req.start_time
    if req.end_time and (says_end or (slots.get("end_time") and t_start)):
        got["end_time"] = req.end_time
    if req.interests:
        got["interests"] = list(req.interests)
    if req.avoid:
        got["avoid"] = list(req.avoid)
    if req.return_to:
        got["return_to"] = req.return_to
    got = {k: v for k, v in got.items() if v not in ("", None, [], {})}
    return {"reply": "", "slots": got, "ask": "", "ready": True}


# ---------------------------------------------------------------- 规划

def _normalize_anchor_list(anchors: list[Any]) -> list[dict[str, Any]]:
    """把"同一场电影的散场时刻"清掉，顺序无关。

    为什么还要这一层：`_merge_anchors` 只比较"新锚点 vs 已有锚点"，
    而模型有时**先**给出散场（20:25，没有片长），**后**才由规则补上
    开场（18:05，片长 140）—— 这种情况下前向检查看不到重复。
    这里按点位分组、按时刻排序，再扫一遍：同时刻、或等于上一条"开场+片长"
    的，一律丢掉（保留更早的那条）。
    """
    items = [dict(x) for x in (anchors or []) if isinstance(x, dict)]
    by_poi: dict[str, list[dict[str, Any]]] = {}
    order: list[str] = []
    for a in items:
        poi = str(a.get("poi") or "")
        if poi not in by_poi:
            by_poi[poi] = []
            order.append(poi)
        by_poi[poi].append(a)

    out: list[dict[str, Any]] = []
    for poi in order:
        group = sorted(by_poi[poi], key=lambda x: (_hhmm_min(str(x.get("time") or "")) or 0))
        # 同点位、同标签、又都没给片长 → 只可能是同一场电影的两个时刻，留最早
        labels = set(str(a.get("label") or "") for a in group)
        no_dur = all(a.get("duration_min") in (None, "", 0) for a in group)
        if len(group) > 1 and len(labels) == 1 and no_dur:
            group = group[:1]
        kept: list[dict[str, Any]] = []
        for a in group:
            tm = _hhmm_min(str(a.get("time") or ""))
            dup = False
            for b in kept:
                bm = _hhmm_min(str(b.get("time") or ""))
                if tm is not None and bm is not None and tm == bm:
                    dup = True
                    break
                dur = b.get("duration_min")
                try:
                    dur = int(dur) if dur not in (None, "") else 0
                except (TypeError, ValueError):
                    dur = 0
                if dur and tm is not None and bm is not None and tm == bm + dur:
                    dup = True
                    break
            if not dup:
                kept.append(a)
        out.extend(kept)
    return out


def _plan(slots: dict[str, Any], message: str, city: str, scenario: str,
          strategy: str | None) -> tuple[dict[str, Any] | None, str]:
    """槽位 → 行程。返回 (plan_dict, errmsg)。"""
    # v3.7：生活模式走自己的服务层（早上吃什么/带什么回去本来就不是"站点排序"问题）
    if scenario in _LIFE_SCENARIOS:
        try:
            from service import life_modes

            out = life_modes.mode_plan(scenario, {
                "city": city, "query": message, "no_llm": True,
            })
            return out["plan"], ""
        except ValueError as e:             # 缺数据 / 参数不可行：如实说
            return None, str(e)
        except Exception as e:              # noqa: BLE001
            return None, "%s: %s" % (type(e).__name__, e)

    overrides = {k: v for k, v in slots.items() if k in SLOT_KEYS}
    overrides.setdefault("city", city)
    # 文本里的兴趣先由规则解析拿一遍（模型不一定列全），再叠加槽位
    try:
        req = build_request(message, scenario=scenario, overrides=overrides, use_llm=False)
        req = apply_overrides(req, overrides)
        # v3.4：不管锚点从哪条路径进来（文本解析 / 模型槽位 / 面板），
        # 上场前排一次重 —— 同一场电影的开场与散场不能算两个锚点。
        req.anchors = _normalize_anchor_list(req.anchors)
        if "interests" in slots and slots["interests"]:
            req.interests = list(dict.fromkeys(list(req.interests) + list(slots["interests"])))
        if slots.get("return_to"):
            req.return_to = slots["return_to"]
        resp = plan_from_request(req, scenario=scenario, strategy=strategy)
    except Exception as e:                  # noqa: BLE001
        return None, "%s: %s" % (type(e).__name__, e)

    from service.dto import to_api_dict

    return to_api_dict(resp), ""


def _summary(plan: dict[str, Any]) -> str:
    """引擎事实摘要：时刻全部来自 plan，模型插不上嘴。"""
    meta = plan.get("meta") or {}
    # v3.7 生活模式：一句话回复要说"这顿吃什么/带什么回去/几点撤"，
    # 而不是"08:30 从焖子铺出发，最后 21:00 到面馆" —— 后者对吃饭行程毫无意义。
    try:
        if meta.get("food"):
            f = meta["food"]
            slots = f.get("slots") or []
            head = "、".join("%s·%s" % (s.get("slot"), s.get("name"))
                            for s in slots[:3])
            more = "等 %d 顿" % len(slots) if len(slots) > 3 else ""
            return "今天排了 %d 顿：%s%s；人均约 ¥%.0f。" % (
                len(slots), head, more, f.get("total") or 0)
        if meta.get("gift"):
            g = meta["gift"]
            items = g.get("items") or []
            shops = g.get("shops") or []
            return "挑了 %d 件：%s；合计约 ¥%.0f，分 %d 家店买（清单在右侧）。" % (
                len(items), "、".join(i.get("item") or "" for i in items[:4]),
                g.get("total") or 0, len(shops) or 0)
        if meta.get("night"):
            n = meta["night"]
            stops = n.get("stops") or []
            return "今晚 %d 站：%s；最晚 %s 必须离开（赶末班车）。" % (
                len(stops), " → ".join(s.get("name") or "" for s in stops),
                n.get("retreat_time") or "—")
        if meta.get("family"):
            f = meta["family"]
            stops = f.get("stops") or []
            nap = f.get("nap_window") or []
            return "%d 岁 · %d 站：%s%s。" % (
                f.get("age") or 0, len(stops),
                " → ".join(s.get("name") or "" for s in stops),
                ("；中间留了午睡 %s–%s" % (nap[0], nap[1])) if len(nap) == 2 else "")
        if meta.get("solo"):
            s_ = meta["solo"]
            stops = s_.get("stops") or []
            return "一个人的 %d 站：%s；都挑了安静度 ≥ %d 的地方。" % (
                len(stops), " → ".join(x.get("name") or "" for x in stops),
                s_.get("min_quiet") or 0)
    except Exception:                       # noqa: BLE001 - 摘要失败退回通用口径
        pass

    days = plan.get("days") or []
    if not days:
        return "这次没排出站点，可能是时间太紧或预算不够。"
    items = days[0].get("items") or []
    if not items:
        return "这次没排出站点。"
    head = items[0]
    tail = items[-1]
    parts = ["%s 从 %s 出发" % (head["arrive"], head["name"])]
    if len(items) > 1:
        parts.append("中间 %d 站" % (len(items) - 2) if len(items) > 2 else "")
    parts.append("最后 %s 到 %s" % (tail["arrive"], tail["name"]))
    cost = days[0].get("total_cost") or 0
    text = "，".join([p for p in parts if p])
    return text + ("；预计花费 ¥%.0f。" % cost if cost else "。")


def _need_ask(slots: dict[str, Any], scenario: str) -> str:
    """信息不足时问一句 —— 只问最关键的那个。"""
    if scenario in _LIFE_SCENARIOS:
        # 生活模式自带默认时段（早/午/晚），追问"几点出发"只会挡住第一次结果。
        return ""
    if not slots.get("start_time"):
        return "想几点出发？给我一个大概时间就行（比如「下午两点」）。"
    if scenario == "date" and not (slots.get("anchors") or slots.get("zone")
                                   or slots.get("must_visit")):
        return "有没有必须去的地方，或者几点要看电影/吃饭？"
    return ""


# ------------------------------------------------- 不认识的目的地（v3.5）
#
# 「我先去秦皇岛的一些景点看看」——秦皇岛不在城市注册表里，旧逻辑把这句
# 当成"没提城市"，静默拿面板传来的默认城市（dalian）排了一版校园行程。
# 用户看到的就是"驴唇不对马嘴"：说要去看秦皇岛的景点，排出来的全是大连
# 的图书馆。修复原则：**宁可如实说"这个目的地我排不了"，也不要拿错城市
# 的行程糊弄。** 规则侧保守匹配 + 模型槽位侧校验，双保险。

_PLACE_RE = re.compile(r"(?:去|到|在|飞|回)([一-龥]{2,6}?)"
                       r"(?=[的，。,；;！!？?\s]|看完|看看|逛逛|玩玩|之后|之前|以前|然后|路上|$)")
# 句子里出现这些"出游意图"词才做目的地检测 —— 防止"去一教拿快递"被误伤
_TRIP_INTENT = ("景点", "旅游", "旅行", "玩", "看看", "逛逛", "逛一", "攻略",
                "度假", "出差", "行程", "好玩")
# "地名开头 + 有什么好玩的/值得去吗" —— 这类句式没有"去"字，主正则抓不到
_PLACE_TOPIC_RE = re.compile(
    r"^(?:我想|我打算|打算|想|准备|要不要)?([一-龥]{2,4})"
    r"(?:有什么|有啥|好玩|值得去|值得玩|怎么样|咋样|攻略|适合)")
_PLACE_PREFIX = ("其他", "别的", "另外")
# 候选地名里混着这些字，基本是口语动作而不是地名（"吃个饭""拿快递"）
_JUNK_CHARS = "个一下点了吗呢啊吧呀哦嘛"
_LEAD_VERBS = "吃喝逛看玩见找买拿办开做试聊散跑飞来去"
# 常见生活词：不是地名也不该报给用户（"回学校""去朋友那"）
_PLACE_STOP = ("朋友", "公司", "学校", "宿舍", "食堂", "图书馆", "国外",
               "外地", "国家", "外国", "别处", "地方", "快递", "打印")


def _poi_names(city: str, scenario: str) -> set[str]:
    """当前城市/校区的点位名（含短名），用来区分"点位"和"城市"。

    "去星海广场看看" —— 星海广场不是城市，但它是当前城市的点位，
    不该被当成"不支持的目的地"拦下来。
    """
    from data.loader import load_pois

    out: set[str] = set()
    try:
        from engine.config import load_scenario as _ls

        for p in load_pois(_ls(scenario), city):
            out.add(p.name)
            out.add(re.split(r"[（(]", p.name)[0].strip())
    except Exception:                       # noqa: BLE001
        pass
    return out


def _unsupported_city_candidate(msg: str, city: str, scenario: str) -> str:
    """从这句话里找"提了但支持列表里没有"的目的地。找到返回名字，没有返回空。

    只做**保守匹配**：候选点必须是「去/到/在/飞/回 + 地名」的句式，
    句子里还得有出游意图词；候选既不是已注册城市、也不是当前城市的
    点位、也不在生活词黑名单里，才报出来。宁可漏报（退回旧行为），
    不要误报把正常请求拦住。
    """
    from data.cities import resolve_city as _rc

    if not any(w in msg for w in _TRIP_INTENT):
        return ""
    pois = _poi_names(city, scenario)

    def _judge(cand: str) -> str:
        if len(cand) < 2:
            return ""
        for w in _PLACE_PREFIX:
            if cand.startswith(w):
                cand = cand[len(w):]
        if any(c in cand for c in _JUNK_CHARS):
            return ""
        while cand and cand[0] in _LEAD_VERBS:
            cand = cand[1:]                     # "去吃个饭" → 剥掉动词开头
        if len(cand) < 2:
            return ""
        if _rc(cand):                           # 认识的目的地，交给正常流程
            return ""
        if cand in pois or any(cand in n for n in pois):
            return ""                           # 是当前城市的点位，不是城市
        if any(w in cand for w in _PLACE_STOP):
            return ""
        return cand

    for m in _PLACE_RE.finditer(msg):
        got = _judge(m.group(1))
        if got:
            return got
    # "秦皇岛有什么好玩的"：地名开头的疑问句式，补一刀
    m2 = _PLACE_TOPIC_RE.match(msg)
    if m2:
        got = _judge(m2.group(1))
        if got:
            return got
    return ""


def _free_explore(dest: str, msg: str, client, city: str,
                  free_mode: bool) -> dict | None:
    """自由探索模式（v3.6）：不支持的目的地交给大模型出灵感建议。

    只在开关打开时生效；任何失败返回 None（退回 v3.5 的如实拒绝）。
    """
    if not free_mode:
        return None
    try:
        from service.free_mode import build_free_reply

        return build_free_reply(dest, msg, client, current_city=city)
    except Exception:                       # noqa: BLE001 —— 锦上添花，不连累主对话
        return None


def _unsupported_city_reply(name: str, city: str) -> str:
    """如实告知：这个目的地排不了，列出支持的 14 个目的地，给一条出路。"""
    from data.cities import city_info, list_cities

    names = []
    for k in list_cities():
        info = city_info(k)
        if info:
            names.append(info.display_name)
    here_info = city_info(city)
    here = here_info.display_name if here_info else city
    return ("「%s」我现在排不了行程 —— 目的地数据只建了下面这些：%s。"
            "换一个上面列的地方，或者我直接在「%s」给你排一版？"
            "（也可以打开输入框上方的「🧭 自由探索」开关，"
            "让大模型直接给你出主意 —— 仅供灵感参考，不排精确行程。）"
            % (name, "、".join(names), here))


# ---------------------------------------------------------------- 改主意（v1.6.13）

# "改时刻"和"改站点"是两件不同的事，走两条路：
#   改时刻 → 直接改槽位里的时间/锚点，重排（确定性，不依赖模型）
#   删/换/加 → 交给成熟的 llm.adjust（它已经有规则版听懂 + 校验）
_TIME_VERBS = ("改到", "改成", "改到", "推迟", "提前", "挪到", "往后", "往前",
               "换成", "改", "调")
_ADJUST_WORDS = ("删", "去掉", "不要", "移除", "取消", "换一个", "换个",
                 "加一站", "再加", "多去", "太赶", "太松", "换顺序", "调换")


def _is_time_revision(msg: str) -> bool:
    """这句话是不是"把某个时刻改一下"。要同时有修订动词 + 可解析的时刻。"""
    if not any(v in msg for v in _TIME_VERBS):
        return False
    from llm.parser import _extract_time

    a, b = _extract_time(msg)
    return bool(a or b)


def _looks_like_revision(msg: str) -> bool:
    """这句话是不是在"改某份已经存在的行程"。

    判据要**具体**：要么点名"第 N 站/第 N 天"，要么"改时刻 + 能解析出时刻"。
    只看"换/改"两个字会误伤首次提问 —— "换个安静的地方吃饭"是提需求，不是改行程。
    """
    if re.search(r"第\s*[一二两三四五六七八九十\d]+\s*(站|天)", msg or ""):
        return True
    return _is_time_revision(msg)


def _target_of(msg: str) -> str:
    """改的是哪一类时间：depart / return / movie / dinner / station。"""
    if any(k in msg for k in ("出发", "出门", "动身")):
        return "depart"
    if any(k in msg for k in ("回学校", "回校", "返校", "回宿舍", "结束")):
        return "return"
    if any(k in msg for k in ("电影", "场次", "影城", "影院")):
        return "movie"
    if any(k in msg for k in ("吃饭", "晚餐", "晚饭", "午饭", "订座")):
        return "dinner"
    return "station"


def _nice_time(hhmm: str, old: str) -> str:
    """把"八点"这类没写上午/下午的时刻，按原来的时段补齐。

    "电影改八点"——原场次 18:30，那显然指 20:00 而不是 08:00；
    反过来原场次 10:00 就该是 08:00 之前…这里只做"同半天"的保守推断：
    原时刻在 12:00 之后、新时刻在 12:00 之前 → 加 12 小时。
    """
    try:
        nh = int(str(hhmm).split(":")[0])
        oh = int(str(old).split(":")[0]) if old else 12
    except (ValueError, IndexError):
        return hhmm
    if oh >= 12 and nh < 12:
        nh += 12
    return "%02d:%02d" % (nh, int(str(hhmm).split(":")[1]))


def _apply_time_revision(slots: dict[str, Any], msg: str) -> tuple[dict[str, Any], str]:
    """把"电影改八点"落成槽位改动。返回 (新槽位, 说明)。"""
    from llm.parser import _extract_time

    new = dict(slots)
    a, b = _extract_time(msg)
    target = _target_of(msg)
    raw_time = b or a                     # "改到八点"里 8 点可能落在结束位
    if not raw_time:
        return slots, ""

    anchors = [dict(x) for x in (slots.get("anchors") or [])]
    note = ""
    if target in ("movie", "dinner"):
        idx = -1
        for i, an in enumerate(anchors):
            label = str(an.get("label") or "")
            if target == "movie" and ("电影" in label or target in str(an.get("poi") or "")):
                idx = i
                break
            if target == "dinner" and "餐" in label:
                idx = i
                break
        if idx < 0 and anchors:
            idx = 0                       # 没说清是哪一场，就改第一个锚点
        if idx >= 0:
            old = str(anchors[idx].get("time") or "")
            t = _nice_time(raw_time, old)
            anchors[idx]["time"] = t
            new["anchors"] = anchors
            who = "电影" if target == "movie" else "订座"
            note = "%s时间 %s → %s" % (who, old, t)
            return new, note
        return slots, "当前行程里没有可改的场次/订座"

    if target in ("depart", "return"):
        key = "start_time" if target == "depart" else "end_time"
        old = str(slots.get(key) or "")
        t = _nice_time(raw_time, old or ("14:00" if key == "start_time" else "23:00"))
        new[key] = t
        return new, "%s %s → %s" % ("出发" if target == "depart" else "回程截止", old, t)

    return slots, "站点本身没有固定时刻，改时间请说「电影改八点」或「第 2 站删掉」"


def _diff_plans(old: dict[str, Any] | None, new: dict[str, Any] | None) -> list[dict[str, Any]]:
    """两版行程的差异：新增 / 取消 / 时刻变化。

    按 poi_id 对齐（同名不同 id 的点位数据里有，按名字会误判）。
    """
    def _items(p):
        d = (p or {}).get("days") or []
        return (d[0].get("items") if d else []) or []

    oi, ni = _items(old), _items(new)
    by_id = {it.get("poi_id"): it for it in oi}
    seen = set()
    out: list[dict[str, Any]] = []
    for it in ni:
        pid = it.get("poi_id")
        seen.add(pid)
        prev = by_id.get(pid)
        if prev is None:
            out.append({"kind": "added", "name": it.get("name"),
                        "to": it.get("arrive")})
            continue
        if prev.get("arrive") != it.get("arrive") or prev.get("leave") != it.get("leave"):
            out.append({"kind": "time", "name": it.get("name"),
                        "from": "%s–%s" % (prev.get("arrive"), prev.get("leave")),
                        "to": "%s–%s" % (it.get("arrive"), it.get("leave"))})
    for it in oi:
        if it.get("poi_id") not in seen:
            out.append({"kind": "removed", "name": it.get("name"),
                        "from": it.get("arrive")})
    return out


def _diff_reply(diff: list[dict[str, Any]], note: str) -> str:
    """把差异说成人话：**先说用户改的那一处，其余顺延只报个数**。

    第一版把每一站的时刻变化都列出来，读起来像对账单（实测 6 条 200 字）。
    用户只关心"我改的那件事成没成、后面有没有被顶掉"。
    """
    if not diff:
        return (note + "；" if note else "") + "行程没有变化。"
    moved = [d for d in diff if d["kind"] == "time"]
    removed = [d for d in diff if d["kind"] == "removed"]
    added = [d for d in diff if d["kind"] == "added"]

    parts = []
    if note:
        parts.append(note)
    for d in added:
        parts.append("新增「%s」（%s）" % (d["name"], d.get("to")))
    for d in removed:
        parts.append("取消「%s」" % d["name"])
    # 时刻变化里挑"变化最大"的一条当主角（通常是用户改的那站），其余只报数量
    if moved:
        moved.sort(key=lambda d: str(d["from"]))
        head = moved[0]
        parts.append("「%s」%s → %s" % (head["name"], head["from"], head["to"]))
        rest = len(moved) - 1
        if rest > 0:
            parts.append("另有 %d 站时刻顺延" % rest)
    return "已按你说的调整：" + "；".join(parts) + "。"


def _revision(msg: str, sess: dict[str, Any], slots: dict[str, Any], city: str,
              sc: str, client, use_llm: bool) -> dict[str, Any] | None:
    """识别并执行"改主意"。没识别出来返回 None，交回正常对话流程。"""
    if not sess.get("plan"):
        return None
    if not (any(w in msg for w in _ADJUST_WORDS) or _is_time_revision(msg)):
        return None

    old_plan = sess["plan"]

    # ---- A. 改时刻：自己算，确定性 ----
    if _is_time_revision(msg) and not any(w in msg for w in ("删", "去掉", "取消", "换一个", "加点")):
        new_slots, note = _apply_time_revision(slots, msg)
        if new_slots == slots:
            return {"reply": note or "这句我没听出要改哪个时刻。",
                    "slots": slots, "warnings": [], "ask": note}
        plan, err = _plan(new_slots, " ".join(h["text"] for h in sess["history"]
                                              if h.get("role") == "user"),
                          city, sc, None)
        if plan is None:
            return {"reply": "改完排不出来了：%s" % err, "slots": slots, "warnings": []}
        diff = _diff_plans(old_plan, plan)
        return {"reply": _diff_reply(diff, note), "slots": new_slots,
                "plan": plan, "diff": diff, "warnings": list(plan.get("warnings") or [])}

    # ---- B. 删/换/加：复用成熟的 adjust（规则听懂 + 引擎校验）----
    resp = None
    try:
        from service import session as _session

        resp = _session.load_response(sess["id"])
    except Exception:                       # noqa: BLE001
        resp = None
    if resp is None:
        return {"reply": "这一版行程还没存好，先把需求完整说一遍我再改。",
                "slots": slots, "warnings": []}
    try:
        from llm.adjust import adjust as do_adjust

        new_resp = do_adjust(resp, msg, client=client, use_llm=use_llm)
        from service.dto import to_api_dict

        plan = to_api_dict(new_resp)
    except Exception as e:                  # noqa: BLE001
        return {"reply": "改失败了：%s" % e, "slots": slots, "warnings": []}

    warn_replan = ""

    # ⚠️ 有锚点的行程（约会）不能直接用 apply_patch 的结果：
    # 它用 `_fill_day` 重铺时间轴，而 `_fill_day` 不认识锚点 ——
    # 实测"删掉第 2 站"会把 20:00 的电影变成 18:59 的普通一站。
    # 这里把打过补丁的站点顺序回灌成 must_visit，再按锚点重排一次。
    if slots.get("anchors"):
        try:
            # 注意：把返程段（flags 含 return）排除掉 —— 否则"回西门"会被当成
            # 一个必去站点，排出来中途去一次、结尾再去一次（实测踩过）。
            # 除了看 flags，还要按**名字**再排一遍：apply_patch 重铺时间轴时
            # 会把返程点当普通站铺进去（这时它身上没有 return 标记）。
            items = (plan.get("days") or [{}])[0].get("items", [])
            ret_names = {it["name"] for it in items if "return" in (it.get("flags") or [])}
            # 兜底：apply_patch 重排时可能压根没打 return 标记，那就按槽位里的返程点认人
            ret_slot = str(slots.get("return_to") or "").strip()
            if ret_slot:
                ret_names.add(_canon_names(city, sc).get(ret_slot, ret_slot))
            names = []
            for it in items:
                if "return" in (it.get("flags") or []) or it["name"] in ret_names:
                    continue
                if it["name"] not in names:
                    names.append(it["name"])
            re_slots = dict(slots)
            re_slots["must_visit"] = names
            replan, err2 = _plan(re_slots, " ".join(
                h["text"] for h in sess["history"] if h.get("role") == "user"),
                city, sc, None)
            if replan is not None:
                plan = replan
            else:
                warn_replan = "锚点重排失败：%s" % (err2 or "未知原因")
        except Exception as e:              # noqa: BLE001
            warn_replan = "锚点重排异常：%s" % e

    diff = _diff_plans(old_plan, plan)
    note = ""
    try:
        from llm.adjust import parse_rule

        note = parse_rule(msg, resp).note or ""
    except Exception:                       # noqa: BLE001
        note = ""
    return {"reply": _diff_reply(diff, note), "slots": slots,
            "plan": plan, "diff": diff,
            "warnings": ([warn_replan] if warn_replan else [])
            + list(plan.get("warnings") or [])}


# ---------------------------------------------------------------- 对外

# ---- v4.5：访客入校预约问答 ----
# 用户问「怎么预约 / 从哪进校」时，直接给事实层里的官方渠道与网址。
# 只认「明确在问流程」的说法：句子里同时出现预约类主题词和「怎么/如何/流程」，
# 或者干脆就是「校外预约」这四个字；"帮我约明天下午" 这种仍走正常规划，不劫持。
_ENTRY_TOPICS = ("校外预约", "入校预约", "访客预约", "预约入校", "入校流程",
                 "预约流程", "怎么预约", "如何预约", "怎么进校", "如何进校",
                 "怎么入校", "如何入校", "怎么进学校", "如何进学校")


def _is_entry_question(msg: str) -> bool:
    return any(k in (msg or "") for k in _ENTRY_TOPICS)


def _entry_help(city: str) -> dict[str, Any] | None:
    """入校预约的可执行回复；事实层没有该目的地时返回 None（交回正常流程）。"""
    from llm.guide import load_guide
    from service import links as links_mod

    guide = load_guide(city)
    entry = guide.get("entry") or {}
    channels = entry.get("channels") or []
    if not channels:
        return None
    lines = ["校外人员入校需要预约，官方渠道："]
    for i, c in enumerate(channels[:3], 1):
        line = "%d. %s：%s" % (i, c.get("name") or "", c.get("how") or "")
        if c.get("url"):
            line += "（%s）" % c["url"]
        lines.append(line)
    if entry.get("lead_time"):
        lines.append("提前量：%s" % entry["lead_time"])
    if entry.get("on_arrival"):
        lines.append("到校：%s" % entry["on_arrival"])
    lines.append("完整须知（校门 / 点位 / 来源）：%s" % links_mod.guide_page(city))
    return {"reply": "\n".join(lines), "links": links_mod.plan_links(city)}


def chat(message: str, session_id: str = "", city: str = "dalian",
         scenario: str = "", strategy: str | None = None,
         use_llm: bool = True, model: str | None = None,
         free_mode: bool = False) -> dict[str, Any]:
    """对话一轮：返回 {session_id, reply, slots, plan?, ask?, warnings}。

    永不抛业务异常：模型挂了走规则，规则也排不出就返回解释。
    """
    msg = (message or "").strip()
    sess = get_session(session_id)
    sid = sess["id"]
    if not msg:
        return {"session_id": sid, "reply": "说一句你想怎么安排就行。",
                "slots": sess["slots"], "ask": "", "warnings": []}

    slots = dict(sess["slots"])
    sc = (scenario or slots.get("scenario") or "").strip().lower()
    if sc not in _SCENARIOS:
        # 没指定场景：按关键词猜一次（只用于"该用哪套点位/时间窗"，猜错也不致命）
        # v3.7：先认生活模式的关键词，再退回 visit/date/daily —— 但那几个词必须够具体，
        # 不能拿"吃"当开关（"中午食堂吃饭"是日常出行，不是美食探店）。
        life = None
        if any(k in msg for k in ("伴手礼", "特产", "带回去", "带点", "买点什么")):
            life = "gift"
        elif any(k in msg for k in ("全程", "机票", "高铁票", "往返", "订票", "几天几晚")):
            life = "journey"
        elif any(k in msg for k in ("亲子", "带娃", "遛娃", "孩子", "宝宝", "幼儿园")):
            life = "family"
        elif any(k in msg for k in ("夜游", "夜市", "夜景", "夜宵", "宵夜", "酒吧", "清吧")):
            life = "night"
        elif any(k in msg for k in ("美食", "好吃的", "吃什么", "探店", "小吃街", "海鲜大餐")):
            life = "food"
        elif any(k in msg for k in ("一个人", "一人食", "独处", "独坐", "安静地待")):
            life = "solo"
        if life:
            sc = life
        else:
            sc = "visit" if any(k in msg for k in ("参观", "访客", "外校", "校园")) else (
                "date" if any(k in msg for k in ("约会", "电影", "场次", "订座")) else "daily")
    city = (city or slots.get("city") or "dalian").strip()
    # v3.1（docs/29）：正文里点名的城市/高校优先 —— 用户明说"去北京大学"，
    # 不该被面板传来的默认城市吃掉。解析不到就不动（保留面板/会话选择）；
    # 解析到就同步进 slots，后续轮次和 revision 都能记住。
    from data.cities import resolve_city as _resolve_msg_city

    _msg_city = _resolve_msg_city(msg)
    if _msg_city and _msg_city != city:
        city = _msg_city
        slots["city"] = _msg_city

    # v4.5：「怎么预约入校」直接给官方渠道与网址（事实层，不经模型编造）
    if _is_entry_question(msg):
        help_ = _entry_help(city)
        if help_ is not None:
            sess["history"].append({"role": "user", "text": msg})
            sess["history"].append({"role": "assistant", "text": help_["reply"]})
            sess["turns"] += 1
            sess["updated"] = _now()
            return {"session_id": sid, "reply": help_["reply"],
                    "slots": sess["slots"], "ask": "", "warnings": [],
                    "links": help_["links"]}

    # v3.6：client 提前构造 —— 自由探索要在 v3.5 的两个拦截点里用到它
    warnings: list[str] = []
    client = llm_client(model) if use_llm else None

    # v3.5：这句话提了"认识不了"的目的地 → 如实说，别拿默认城市硬排。
    # resolve_city 命中了就不进来 —— 支持的城市走上面正常切换流程。
    # v3.6：自由探索开着时，先试让大模型出灵感建议；模型不可用再退回如实拒绝。
    if not _msg_city:
        _unsup = _unsupported_city_candidate(msg, city, sc)
        if _unsup:
            free = _free_explore(_unsup, msg, client, city, free_mode)
            if free is not None:
                sess["history"].append({"role": "user", "text": msg})
                sess["history"].append({"role": "assistant", "text": free["reply"]})
                sess["turns"] += 1
                sess["updated"] = _now()
                return {"session_id": sid, "reply": free["reply"],
                        "slots": sess["slots"], "ask": "",
                        "warnings": free["warnings"], "free": True}
            reply = _unsupported_city_reply(_unsup, city)
            sess["history"].append({"role": "user", "text": msg})
            sess["history"].append({"role": "assistant", "text": reply})
            sess["turns"] += 1
            sess["updated"] = _now()
            return {"session_id": sid, "reply": reply, "slots": sess["slots"],
                    "ask": "", "warnings": []}

    # ---- 改主意：上一轮已经有一版行程，这句话是在改它（v1.6.13）----
    # 放在最前面：改主意不应该先被当成"新需求"重新解析一遍，
    # 否则"电影改八点"会被解析成一场新的 20:00 电影，而不是"把原来那场挪到 20:00"。
    rev = _revision(msg, sess, dict(sess["slots"]), city, sc, client, use_llm)
    if rev is not None:
        if rev.get("slots"):
            sess["slots"] = rev["slots"]
        sess["history"].append({"role": "user", "text": msg})
        sess["history"].append({"role": "assistant", "text": rev.get("reply", "")})
        sess["history"] = sess["history"][-12:]
        sess["turns"] += 1
        sess["updated"] = _now()
        if rev.get("plan"):
            sess["plan"] = rev["plan"]
            try:
                from service import session as _session

                _session.save(sid, body={"query": " ".join(
                    h["text"] for h in sess["history"] if h.get("role") == "user"),
                    "scenario": sc, "city": city}, plan=rev["plan"])
            except Exception:               # noqa: BLE001
                pass
        return {"session_id": sid, "reply": rev.get("reply", ""),
                "slots": sess["slots"], "scenario": sc,
                "plan": rev.get("plan"), "diff": rev.get("diff") or [],
                "ask": rev.get("ask", ""), "warnings": rev.get("warnings") or []}

    # 想改一份还不存在的行程：别硬排，先请他把整体需求说清楚
    if not sess.get("plan") and _looks_like_revision(msg):
        reply = "我们还没有排出行程。先说一下整体需求吧 —— 几点出发、想去哪、几点要回。"
        sess["history"].append({"role": "user", "text": msg})
        sess["history"].append({"role": "assistant", "text": reply})
        sess["turns"] += 1
        sess["updated"] = _now()
        return {"session_id": sid, "reply": reply, "slots": sess["slots"],
                "ask": reply, "warnings": []}

    # **规则优先，模型增补**（v1.6.12 定下的分工）
    # 原因是实测：校内网关的思考型模型对"只输出严格 JSON"很不稳定 ——
    # 同一句话反复问，有时给干净 JSON，有时给一大段推理，有时给空槽位。
    # 如果"模型没读懂就当整句没听见"，对话入口会时好时坏，这不可接受。
    # 所以：规则解析的结果先落袋（它认中文时刻/必去点/返程，且确定性），
    # 模型读出来的槽位只做**增补**（预算、人数、相对日期这些规则弱的地方）。
    rule = _rule_turn(msg, slots, city, sc)
    turn = _llm_turn(client, msg, slots, sess["history"])
    model_ok = turn is not None
    if not model_ok:
        turn = rule
        if use_llm:
            warnings.append("模型本轮没给出结构化结果，已用规则解析（行程不受影响）")

    rule_slots = _normalize_raw(rule.get("slots") or {}, city, sc)
    llm_slots = _normalize_raw((turn.get("slots") or {}) if model_ok else {}, city, sc)
    # 时间字段以规则为准：它来自用户原文里的显式时刻，比模型"推算"的可靠
    merged_raw = dict(llm_slots)
    for k in ("start_time", "end_time"):
        if rule_slots.get(k):
            merged_raw[k] = rule_slots[k]
    for k, v in rule_slots.items():
        if k not in merged_raw:
            merged_raw[k] = v

    clean = _sanitize(merged_raw, city, sc, warnings)
    _unknown_city = clean.pop("_unknown_city", "")
    slots = _merge(slots, clean)
    if slots.get("scenario") in _SCENARIOS:
        sc = slots["scenario"]
    if slots.get("city"):
        city = slots["city"]

    sess["slots"] = slots
    sess["history"].append({"role": "user", "text": msg})
    sess["history"] = sess["history"][-12:]
    sess["turns"] += 1
    sess["updated"] = _now()

    # v3.5：模型听出了规则正则漏掉的目的地（"秦皇岛有什么好玩的"）
    # —— 同样如实回复，不硬排。v3.6：自由探索先试灵感建议。
    if _unknown_city:
        free = _free_explore(_unknown_city, msg, client, city, free_mode)
        if free is not None:
            reply = free["reply"]
        else:
            reply = _unsupported_city_reply(_unknown_city, city)
        sess["history"].append({"role": "assistant", "text": reply})
        out = {"session_id": sid, "reply": reply, "slots": slots,
               "ask": "", "warnings": warnings}
        if free is not None:
            out["warnings"] = free["warnings"]
            out["free"] = True
        return out

    model_reply = _clean_str(turn.get("reply"), 300) if model_ok else ""
    ask = _clean_str(turn.get("ask"), 200) if model_ok else ""
    ready = bool(turn.get("ready", True))

    # 模型说没准备好、或者它要追问 → 只回话，不排行程（避免拿半截信息瞎排）
    if (not ready or ask) and not slots.get("start_time"):
        question = ask or _need_ask(slots, sc)
        reply = " ".join(x for x in (model_reply, question) if x)
        sess["history"].append({"role": "assistant", "text": reply})
        return {"session_id": sid, "reply": reply, "slots": slots,
                "ask": question, "warnings": warnings}

    # 一句"我想出去玩"：既没说时间，也没说去哪 —— 先问一句，别硬排一份 09:00 的行程
    # v3.7：生活模式例外 —— 它们有默认时段（早/午/晚），先给结果比先追问有用。
    has_signal = bool(slots.get("anchors") or slots.get("must_visit")
                      or slots.get("zone") or slots.get("return_to"))
    if not slots.get("start_time") and not has_signal and sc not in _LIFE_SCENARIOS:
        question = _need_ask(slots, sc)
        sess["history"].append({"role": "assistant", "text": question})
        return {"session_id": sid, "reply": question, "slots": slots,
                "ask": question, "warnings": warnings}

    # 缺出发时间但信息已经够 → 用场景默认时间排，并在回复里说明
    inferred = ""
    if not slots.get("start_time") and sc not in _LIFE_SCENARIOS:
        cfg = load_scenario(sc)
        slots["start_time"] = cfg.day_start
        inferred = "（没说几点出发，按 %s 的默认 %s 排）" % (sc, cfg.day_start)

    plan, err = _plan(slots, " ".join(h["text"] for h in sess["history"]
                                      if h.get("role") == "user"),
                      city, sc, strategy)
    if plan is None:
        reply = "这句我没排出来：%s。换个说法，或者把时间/地点说具体一点？" % err
        sess["history"].append({"role": "assistant", "text": reply})
        return {"session_id": sid, "reply": reply, "slots": slots,
                "warnings": warnings}

    reply = " ".join(x for x in (model_reply, _summary(plan) + inferred) if x)
    sess["history"].append({"role": "assistant", "text": reply})
    sess["updated"] = _now()

    # 记住这一版：下一句"电影改八点"要拿它当基准比差异
    sess["plan"] = plan

    # 顺手落一份磁盘会话：这样对话排出的行程可以直接接 /api/adjust
    # （"第 2 站换近一点"不用重新说一遍需求）
    try:
        from service import session as _session

        _session.save(sid, body={"query": " ".join(
            h["text"] for h in sess["history"] if h.get("role") == "user"),
            "scenario": sc, "city": city,
            "overrides": {k: v for k, v in slots.items() if k in SLOT_KEYS}},
            plan=plan)
    except Exception:                       # noqa: BLE001 —— 会话是便利品
        pass

    out = {
        "session_id": sid,
        "reply": reply,
        "slots": slots,
        "scenario": sc,
        "plan": plan,
        "diff": [],
        "warnings": warnings + list(plan.get("warnings") or []),
    }
    # v4.5：访客行程顺手带上「校外预约 / 入校」官方入口，页面可直接点开
    if sc == "visit":
        from service import links as links_mod

        out["links"] = links_mod.plan_links(city)
    return out
