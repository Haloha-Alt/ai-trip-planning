# @author: 甲
# @reviewer: 乙
# @since: 2026-10-27
"""自然语言 -> PlanRequest。

两条底线（无论接不接大模型都成立）：
1. **永不失败**：解析不出来就用场景配置的默认值兜底，绝不抛异常。
2. **签名稳定**：`parse(text, cfg, client)` —— 第 3 个参数永远是可选的。

工作方式是"**规则打底，模型增强**"：
- 先跑规则解析（离线、零延迟、可复现），得到一个一定可用的 PlanRequest；
- 若传了 client 且配了 Key，再让模型在规则结果上做**增量修正**；
- 模型超时/返回垃圾/断网 → 护栏返回规则结果，并在 warnings 里留一句话。

这样"有没有大模型"只是效果好不好的差别，不存在"能不能用"的差别。
"""

from __future__ import annotations

import re

from engine.config import ScenarioConfig
from engine.models import PlanRequest

# 中文数字与阿拉伯数字的极简转换（只覆盖 1~10，够骨架用）
CN_NUM = {"一": 1, "两": 2, "二": 2, "三": 3, "四": 4, "五": 5,
          "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}

# 否定词：出现在标签前面表示"不想去"
NEG_WORDS = ("不想", "不要", "不想去", "避开", "别去", "拒绝", "讨厌", "不喜")


def _to_int(token: str) -> int | None:
    token = token.strip()
    if token.isdigit():
        return int(token)
    return CN_NUM.get(token)


def _alias_map() -> dict[str, list[str]]:
    """生活化说法 → 标签（`data/alias/interest_phrases.json`，模型离线生成一次）。

    文件不存在就返回空表 —— 解析行为退回原来的纯词表匹配，不影响任何测试。
    读一次缓存住：这是数据不是配置，进程内不会变。
    """
    global _ALIAS_CACHE
    if _ALIAS_CACHE is not None:
        return _ALIAS_CACHE
    try:
        import json
        from pathlib import Path

        p = Path(__file__).resolve().parents[1] / "data" / "alias" / "interest_phrases.json"
        raw = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
        if not isinstance(raw, dict):
            raw = {}
        # 长词优先，避免"室内"抢先命中"不晒"
        _ALIAS_CACHE = {k: v for k, v in sorted(raw.items(), key=lambda kv: (-len(kv[0]), kv[0]))
                        if isinstance(v, list) and v}
    except Exception:
        _ALIAS_CACHE = {}
    return _ALIAS_CACHE


_ALIAS_CACHE: dict[str, list[str]] | None = None


def _known_words(cfg: ScenarioConfig) -> list[str]:
    """可供匹配的兴趣词：场景配置的 alias 键 + 数据里出现过的所有标签。

    全部来自配置和数据，代码里不写死任何业务词。
    """
    words = set(cfg.interest_alias.keys())
    try:
        from data.loader import load_pois

        for p in load_pois(cfg):
            words.update(p.tags)
            words.add(p.category)
    except Exception:
        pass
    # 排序键必须**完全确定**：先长词优先（"取快递" 要排在 "快递" 前），同长再按字面排。
    # 只按 `len` 排是不够的 —— 输入是 set，等长词之间的先后由字符串哈希决定，
    # 而 Python 每个进程的哈希种子不同，于是 `/api/plan` 两次跑出来的
    # `request.interests` 顺序会变，同一份兜底 JSON 校验时假红（2026-10-30 实测）。
    return sorted(words, key=lambda w: (-len(w), w))


_CN_NUM = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
           "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}

_CN_PERIOD = {"凌晨": 0, "早上": 0, "上午": 0, "中午": 12, "下午": 12, "傍晚": 12, "晚上": 12, "夜里": 12}


def _cn_hour(token: str) -> int | None:
    """中文/阿拉伯数字小时 → int（"十"=10、"十一"=11、"两"=2、"零五"=5）。"""
    token = token.strip()
    if not token:
        return None
    if token.isdigit():
        return int(token)
    if token.startswith("零"):              # "零五" 这种分钟写法
        return _cn_hour(token[1:]) or 0
    if token in _CN_NUM:
        return _CN_NUM[token]
    if token.startswith("十"):
        rest = _CN_NUM.get(token[1:], 0) if len(token) > 1 else 0
        return 10 + rest
    if "十" in token:
        tens, _, ones = token.partition("十")
        return _CN_NUM.get(tens, 1) * 10 + _CN_NUM.get(ones, 0)
    return None


def _extract_cn_times(text: str) -> list[int]:
    """抽"下午一点""晚上七点半""中午12点""8点一刻""十八点零五"这类口语时刻，返回分钟数。

    为什么必须做：用户说的是"下午一点到""五点前得走"，而 `_extract_time`
    只认 `13:00` 这种写法 —— 结果访客说"下午一点到"，行程却从 09:06 开始（实测）。

    v1.6.11 两次补丁：
    - 时段词与数字之间允许夹口语（"下午**大概**两点"），否则会抽成 02:00；
    - 小时可以超过 12（"十八点零五"=18:05），分钟支持"零五"这种写法。
    """
    out: list[int] = []
    last_pm = False
    pat = re.compile(
        r"(凌晨|早上|上午|中午|下午|傍晚|晚上|夜里)?"
        r"(?:(?!凌晨|早上|上午|中午|下午|傍晚|晚上|夜里|今晚)[^0-9一二两三四五六七八九十]){0,4}"
        r"([一二两三四五六七八九十\d]{1,3})\s*[点时]"
        r"(半|一刻|三刻|\s*([零一二两三四五六七八九十\d]{1,3})\s*分?)?")
    for m in pat.finditer(text):
        period, hour_s, tail, min_s = m.group(1), m.group(2), m.group(3), m.group(4)
        h = _cn_hour(hour_s)
        if h is None or h > 24:
            continue
        mm = 0
        if tail:
            tail = tail.strip()
            if tail == "半":
                mm = 30
            elif tail == "一刻":
                mm = 15
            elif tail == "三刻":
                mm = 45
            elif min_s:
                mm = _cn_hour(min_s) or 0
        if period:
            last_pm = _CN_PERIOD[period] == 12
            if last_pm and h < 12:
                h += 12
        elif last_pm and h < 12:
            # "下午一点到，五点前得走" —— 第二个"五点"没写"下午"，
            # 但它承接前文的下午语境。按 05:00 理解会得到"05:00 出发"的荒唐结果（实测）。
            h += 12
        if 0 <= h < 24:
            out.append(h * 60 + mm)
    return out


def _extract_time(text: str) -> tuple[str | None, str | None]:
    """抽出文本里的时刻，最多两个，小的当开始、大的当结束。

    先认 `HH:MM`（精确），再认口语（"下午一点""七点半"）。两种都出现时取并集，
    因为"下午一点到，五点半走"这类句子只有口语写法。
    """
    mins: list[int] = []
    for h, m in re.findall(r"([01]?\d|2[0-3]):([0-5]\d)", text):
        mins.append(int(h) * 60 + int(m))
    mins.extend(_extract_cn_times(text))
    if not mins:
        return None, None
    fmt = lambda v: "%02d:%02d" % (v // 60, v % 60)  # noqa: E731
    if len(mins) == 1:
        return fmt(mins[0]), None
    # **按出现顺序**取首尾（"下午一点到、五点前走"），不排序 —— 排序会把 13:00 当结束。
    start, end = mins[0], mins[-1]
    if end <= start and end < 12 * 60:      # 后一个没写上午/下午，按同一天下午补
        end += 12 * 60
    if end <= start:                        # 还是反的就交换，别猜
        start, end = end, start
    return fmt(start), fmt(end)


def _extract_budget(text: str) -> float | None:
    """识别 "预算 100"、"100 元"、"100块" 这类写法。"""
    m = re.search(r"(?:预算|不超过|控制在)?\s*(\d+(?:\.\d+)?)\s*(?:元|块|rmb|RMB)", text)
    if m:
        try:
            return float(m.group(1))
        except ValueError:
            return None
    m = re.search(r"预算\s*(\d+(?:\.\d+)?)", text)
    if m:
        try:
            return float(m.group(1))
        except ValueError:
            return None
    return None


def _extract_days(text: str) -> int | None:
    m = re.search(r"([0-9一二三四五六七八九十两]+)\s*天", text)
    if m:
        return _to_int(m.group(1))
    return None


def _extract_pace(text: str) -> str | None:
    if any(k in text for k in ("轻松", "悠闲", "别太累", "慢一点", "别太赶", "不赶", "宽松")):
        return "relaxed"
    if any(k in text for k in ("紧凑", "多逛", "充实", "尽可能多", "赶一点")):
        return "packed"
    return None


def _rule_parse(text: str, cfg: ScenarioConfig | None = None) -> PlanRequest:
    """规则解析：把一句自然语言变成一个 PlanRequest。

    解析不到的字段一律用 cfg（或 PlanRequest 默认值）兜底，保证后续流程永远有东西可跑。
    """
    text = (text or "").strip()

    if cfg is None:
        from engine.config import load_scenario

        cfg = load_scenario()

    req = PlanRequest(
        days=cfg.days,
        start_time=cfg.day_start,
        end_time=cfg.day_end,
        daily_budget=cfg.daily_budget,
        pace=cfg.default_pace,
        top_n=cfg.default_top_n or cfg.max_poi_per_day,
        raw_query=text,
    )
    if not text:
        return req

    # 时间
    s, e = _extract_time(text)
    if s:
        req.start_time = s
    if e:
        req.end_time = e
    if req.end_time <= req.start_time:      # 抽出来的顺序不对就恢复默认
        req.start_time, req.end_time = cfg.day_start, cfg.day_end

    # 返程（v1.6.11）："十一点之前赶回学校"——"回学校"是一个动作，要占返程时间。
    # 只认明确的回家/回校说法，别把"回宿舍拿东西"这种中途站误判成返程终点。
    if any(k in text for k in ("回学校", "返校", "回校", "赶回学校")):
        req.return_to = getattr(cfg, "return_poi", "") or "学校"

    # 预算 / 天数 / 节奏
    budget = _extract_budget(text)
    if budget is not None:
        req.daily_budget = None if budget <= 0 else budget
    days = _extract_days(text)
    if days:
        req.days = max(1, days)
    pace = _extract_pace(text)
    if pace:
        req.pace = pace

    # 兴趣与排除
    interests: list[str] = []
    avoid: list[str] = []
    for w in _known_words(cfg):
        idx = text.find(w)
        if idx < 0 or not w:
            continue
        prefix = text[max(0, idx - 4):idx]
        if any(n in prefix for n in NEG_WORDS):
            avoid.append(w)
        else:
            interests.append(w)

    # 说法归一化表（`data/alias/interest_phrases.json`，由模型**离线**生成一次）：
    # "不晒""人少""想干饭"这类说法翻成固定标签。运行时零调用、零延迟，
    # 所以规则模式也能听懂一部分生活化表达 —— 模型的价值被固化成了数据。
    for phrase, tgs in _alias_map().items():
        idx = text.find(phrase)
        if idx < 0:
            continue
        prefix = text[max(0, idx - 4):idx]
        bucket = avoid if any(n in prefix for n in NEG_WORDS) else interests
        for t in tgs:
            if t not in bucket and len(bucket) < 8:
                bucket.append(t)

    req.interests = interests
    req.avoid = avoid
    return req


# ---------------------------------------------------------------- 对外入口


def _llm_overrides(text: str, cfg: ScenarioConfig, client) -> dict | None:
    """让模型输出一份"补丁字段"；拿不到就返回 None（调用方保持规则结果）。"""
    from llm.guard import guarded_json
    from llm.prompts import SYSTEM_PROMPT, USER_PROMPT_TEMPLATE

    cities = _city_names()
    vocab = _known_words(cfg)
    user = USER_PROMPT_TEMPLATE.format(
        query=text,
        cities="、".join(cities) if cities else "（无）",
        vocab="、".join(vocab) if vocab else "（无）",
    )
    return guarded_json(client, SYSTEM_PROMPT, user, fallback=None,
                        use_cache=True, tag="parse",
                        retries=0, client_kwargs={"max_tokens": 400, "timeout": 8.0})


def _city_names() -> list[str]:
    """候选地点名（给提示词用）。城市相关的东西只从 registry 读。

    v1.3 起维度是「高校」：显示名（校名）+ 全部别名都进候选，
    这样用户说「哈工大」「清华」「大连理工大学」模型都认得出。
    """
    try:
        from data.cities import city_info, list_cities

        out: list[str] = []
        for k in list_cities():
            info = city_info(k)
            if not info:
                continue
            out.append(info.display_name)
            out.extend(a for a in info.aliases if a not in out)
        return out
    except Exception:  # noqa: BLE001 - 提示词里少几个候选城市不影响解析
        return []


def _apply_llm_patch(req: PlanRequest, patch: dict | None, cfg: ScenarioConfig) -> PlanRequest:
    """把模型补丁套到规则结果上。

    **只填"规则没解析出来"或"模型明确给了"的字段**，
    且城市要走一遍 registry 规范化 —— 模型写"大连市"也要能落到 dalian。
    """
    if not isinstance(patch, dict) or not patch:
        return req

    city = patch.get("city")
    if city:
        try:
            from data.cities import resolve_city

            key = resolve_city(str(city))
        except Exception:  # noqa: BLE001
            key = None
        if key:
            req.city = key

    for field in ("days", "top_n"):
        v = patch.get(field)
        if isinstance(v, (int, float)) and v > 0:
            setattr(req, field, int(v))

    for field in ("start_time", "end_time"):
        v = patch.get(field)
        if isinstance(v, str) and re.match(r"^([01]\d|2[0-3]):[0-5]\d$", v.strip()):
            setattr(req, field, v.strip())

    v = patch.get("daily_budget")
    if isinstance(v, (int, float)):
        req.daily_budget = None if v <= 0 else float(v)

    v = patch.get("pace")
    if v in ("relaxed", "normal", "packed"):
        req.pace = v

    for field in ("interests", "avoid", "must_visit"):
        v = patch.get(field)
        if isinstance(v, list):
            words = [str(x).strip() for x in v if str(x).strip()]
            if words:
                setattr(req, field, words)

    # 时间窗自洽性：模型也可能给反
    if req.start_time and req.end_time and req.end_time <= req.start_time:
        req.start_time, req.end_time = cfg.day_start, cfg.day_end
    return req


def parse(text: str, cfg: ScenarioConfig | None = None, client=None) -> PlanRequest:
    """把一句自然语言变成一个 PlanRequest。

    :param client: 大模型 client；`None` 表示"用环境变量决定"（没 Key 就走纯规则）。
    :return:       PlanRequest，**永不返回 None、永不抛异常**
    """
    if cfg is None:
        from engine.config import load_scenario

        cfg = load_scenario()

    req = _rule_parse(text, cfg)

    if client is None:
        try:
            from llm.client import get_client

            client = get_client()
        except Exception:  # noqa: BLE001 - client 拿不到不影响规则解析
            client = None
    if client is None:
        return req

    patch = _llm_overrides(text, cfg, client)
    return _apply_llm_patch(req, patch, cfg)
