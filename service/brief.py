# @author: 助手
# @since: 2026-11-30
"""行前一页纸：把一份行程压成"出门前 60 秒能看完"的一页。

为什么单独做
------------
行程表回答"怎么走"，但出门前真正要确认的是另外几件事：
**带什么证件、哪些点必须预约、提前几天约、天气穿什么、末班车几点、预算上限**。
这些信息现在散在导览须知、天气条、预算块、末班车文案里，用户得自己拼。

三条纪律
--------
1. **只搬运不发明**：证件、预约渠道、电话全部来自 `visitor_guide.json` /
   `plan.meta`；没有的写"未获取"，不猜。
2. **通用建议要标出来**：充电宝、雨具这类不是校方事实，统一带「通用」前缀。
3. **可打印、可导出、可提醒**：返回结构化字段 + Markdown + ICS（预约提前提醒）。
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any

from service import links as links_mod


def _valid_hhmm(text: str) -> bool:
    m = re.fullmatch(r"(\d{2}):(\d{2})", (text or "").strip())
    return bool(m) and int(m.group(1)) < 24 and int(m.group(2)) < 60


def _parse_open(text: str, day: str = "") -> str:
    """放票时刻统一成 ``YYYY-MM-DDTHH:MM``。

    兼容两种输入：``"20:00"``（按行程当天）与 ``"2026-12-08T20:00"``（完整时刻）。
    解析不了就返回空串 —— 宁可让用户重填，也不猜一个日期。
    """
    t = (text or "").strip()
    if re.fullmatch(r"\d{2}:\d{2}", t) and _valid_hhmm(t) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", day or ""):
        return "%sT%s" % (day, t)
    m = re.fullmatch(r"(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})", t)
    if m and _valid_hhmm(m.group(2)):
        return t
    return ""


def _guide_open(guide: dict, day: str) -> dict[str, Any]:
    """事实层里最早一条"官方放票规则"：参观日 − lead_days 的 time。

    只认 spots[].booking_open（有 source / source_date 的数据），
    没写就不返回 —— 绝不用第三方攻略的时间冒充官方。
    """
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day or ""):
        return {}
    for s in (guide.get("spots") or []) if guide else []:
        bo = s.get("booking_open") or {}
        if not isinstance(bo, dict):
            continue
        time = str(bo.get("time") or "")
        if not _valid_hhmm(time):
            continue
        try:
            lead = max(0, int(bo.get("lead_days") or 0))
        except (TypeError, ValueError):
            lead = 0
        d = _minus_days(day, lead)
        if not d:
            continue
        return {
            "open_at": "%sT%s" % (d, time),
            "note": str(bo.get("note") or ""),
            "source": str(bo.get("source") or ""),
            "source_date": str(bo.get("source_date") or ""),
            "name": str(s.get("name") or s.get("poi_hint") or ""),
        }
    return {}


def _m(hhmm: str) -> int:
    try:
        h, m = str(hhmm).split(":")
        return int(h) * 60 + int(m)
    except Exception:
        return -1


def _hhmm(minutes: int) -> str:
    minutes = max(0, min(24 * 60 - 1, int(minutes)))
    return "%02d:%02d" % (minutes // 60, minutes % 60)


def _items(plan: dict) -> list[dict]:
    out: list[dict] = []
    for d in plan.get("days") or []:
        for it in d.get("items") or []:
            out.append(it)
    return out


def _explicit_date(plan: dict) -> str:
    """用户真的写了日期才算 —— 预约期限只认它，不能拿"今天生成"冒充出行日。"""
    d = str((plan.get("request") or {}).get("date") or "").strip()
    return d if re.fullmatch(r"\d{4}-\d{2}-\d{2}", d) else ""


def _trip_date(plan: dict) -> str:
    """页面上显示的日期：优先 request.date，其次 generated_at 的日期部分。"""
    d = _explicit_date(plan)
    if d:
        return d
    g = str(plan.get("generated_at") or "")
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}.*", g):
        return g[:10]
    return ""


def _lead_days(text: str, default: int = 2) -> int:
    """从"建议提前 1–2 个工作日 / 参观前 7 日"里取天数。

    先把 "20:00" 这种时刻剔掉，否则"前 7 日 20:00"会被读成提前 20 天。
    """
    clean = re.sub(r"\d{1,2}:\d{2}", " ", str(text or ""))
    nums = [int(x) for x in re.findall(r"(\d+)\s*(?:个)?\s*(?:工作日|天|日)", clean)]
    return max(nums) if nums else default


def _weather_line(plan: dict) -> dict[str, Any]:
    ws = ((plan.get("realtime") or {}).get("weather") or [])
    cond = {"clear": "晴", "cloudy": "多云", "rain": "雨", "snow": "雪", "storm": "雷雨"}
    if not ws:
        return {"known": False,
                "text": "本次未获取实时天气，出发前请自行查当天预报",
                "tips": ["通用：看一次当天预报，再决定带不带伞"]}
    parts, bad, hot, cold = [], False, False, False
    for w in ws[:3]:
        c = w.get("condition")
        t = w.get("temp_c")
        parts.append("%s %s%s" % (w.get("date", ""), cond.get(c, c or ""),
                                  "" if t is None else " %.0f℃" % t))
        bad = bad or c in ("rain", "snow", "storm")
        hot = hot or (isinstance(t, (int, float)) and t >= 28)
        cold = cold or (isinstance(t, (int, float)) and t <= 5)
    tips = []
    if bad:
        tips.append("通用：带伞 / 防水外套，户外段留出避雨时间")
    if hot:
        tips.append("通用：防晒、补水")
    if cold:
        tips.append("通用：外套 + 保暖内层")
    if not tips:
        tips.append("通用：按当天体感带一件薄外套即可")
    return {"known": True, "text": "；".join(parts),
            "tips": tips, "rain_or_snow": bad, "hot": hot, "cold": cold}


def _bookings(plan: dict, guide: dict) -> list[dict[str, Any]]:
    """要提前办的事：入校预约 / 场馆预约 / 锚点订座购票。

    每条都带 `due`（最晚办理日）、`url`（有就点）、`source`（事实来源）。
    没有日期的，`due` 留空，前端显示"出发前确认"。
    """
    out: list[dict[str, Any]] = []
    req = plan.get("request") or {}
    # 期限只按用户明说的出行日算；没写日期就不编期限
    day = _explicit_date(plan)
    entry = (guide.get("entry") or {}) if guide else {}
    scenario = str(plan.get("scenario") or "")

    # 入校预约只属于访客场景：全程/约会行程不该出现"校外人员入校"
    if scenario == "visit" and entry.get("need_booking"):
        lead_text = str(entry.get("lead_time") or "")
        lead = _lead_days(lead_text)
        due, urgent = _due(day, lead)
        for c in entry.get("channels") or []:
            if not c.get("name"):
                continue
            out.append({
                "kind": "entry",
                "title": "入校预约：" + str(c.get("name")),
                "how": str(c.get("how") or ""),
                "url": str(c.get("url") or ""),
                "due": due,
                "urgent": urgent,
                "lead": lead,
                "source": "visitor_guide.entry",
            })

    # 锚点（电影场次 / 订座）：不是"预约入口"，但必须提前买票/订位
    for a in req.get("anchors") or []:
        if not isinstance(a, dict):
            continue
        label = str(a.get("label") or "固定安排")
        due, urgent = _due(day, 1)
        out.append({
            "kind": "anchor",
            "title": "提前购票 / 订座：" + label,
            "how": "%s %s 开始，时长约 %s 分钟" % (
                a.get("poi") or "", a.get("time") or "", a.get("duration_min") or "?"),
            "url": "",
            "due": due,
            "urgent": urgent,
            "lead": 1,
            "source": "plan.request.anchors",
        })

    # 访客：点位自身的预约说明（校史馆团体预约这类）
    for s in (guide.get("spots") or []) if guide else []:
        booking = str(s.get("booking") or "").strip()
        if not booking or "无需预约" in booking:
            continue
        bo = s.get("booking_open") if isinstance(s.get("booking_open"), dict) else {}
        try:
            lead_days = int(bo.get("lead_days") or 0) or _lead_days(booking)
        except (TypeError, ValueError):
            lead_days = _lead_days(booking)
        due, urgent = _due(day, lead_days)
        open_at = ""
        if due and _valid_hhmm(str(bo.get("time") or "")):
            open_at = "%sT%s" % (due, str(bo.get("time")))
        out.append({
            "kind": "spot",
            "title": "点位预约：" + str(s.get("name") or s.get("poi_hint") or ""),
            "how": booking,
            "url": str(s.get("url") or ""),
            "due": due,
            "due_time": str(bo.get("time") or "") if open_at else "",
            "urgent": urgent,
            "open_at": open_at,
            "lead": lead_days,
            "source": "visitor_guide.spots",
        })

    # 全程模式：车票与住宿（meta.journey 是结构化字典，不是一段文案）
    if scenario == "journey":
        j = (plan.get("meta") or {}).get("journey") or {}
        start = str(j.get("start_date") or day or "")
        due, urgent = _due(start, 3)
        for key, label in (("outbound", "去程"), ("return", "返程")):
            leg = j.get(key) or {}
            if not isinstance(leg, dict) or not leg:
                continue
            out.append({
                "kind": "journey",
                "title": "订票：%s %s %s" % (label, leg.get("mode") or "",
                                          leg.get("service_no") or ""),
                "how": "%s → %s，%s 出发 %s 到达（示例班次，以购票平台为准）" % (
                    leg.get("from_place") or leg.get("from_city") or "",
                    leg.get("to_place") or leg.get("to_city") or "",
                    leg.get("depart") or "", leg.get("arrive") or ""),
                "url": "", "due": due, "urgent": urgent, "lead": 3,
                "source": "meta.journey." + key,
            })
        stay = j.get("stay") or {}
        if isinstance(stay, dict) and stay:
            out.append({
                "kind": "journey",
                "title": "订房：%s %s" % (stay.get("zone") or "", stay.get("kind") or ""),
                "how": "%s，参考 ¥%s/晚（示例价，以平台为准）" % (
                    stay.get("area") or "", stay.get("price_per_night") or "?"),
                "url": "", "due": due, "urgent": urgent, "lead": 3,
                "source": "meta.journey.stay",
            })

    # 同一条渠道只留一次
    seen, uniq = set(), []
    for b in out:
        k = (b["title"], b["url"])
        if k in seen:
            continue
        seen.add(k)
        uniq.append(b)
    return uniq


def _minus_days(day: str, n: int) -> str:
    try:
        return (datetime.strptime(day, "%Y-%m-%d") - timedelta(days=max(0, n))).strftime("%Y-%m-%d")
    except ValueError:
        return ""


def _due(day: str, lead: int) -> tuple[str, bool]:
    """最晚办理日 + 是否已经"今天就得办"。

    行程没写日期时不编一个日期出来（只写"出发前确认"）；
    算出来的日子已经过去（比如当天临时规划），就压到今天并标 urgent。
    """
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day or ""):
        return "", False
    due = _minus_days(day, lead)
    today = datetime.now().strftime("%Y-%m-%d")
    if due < today:
        return today, True
    return due, False


def _packing(plan: dict, weather: dict, scenario: str) -> list[str]:
    """出门要带的东西：证件来自事实层，其余标「通用」。"""
    out: list[str] = []
    req = plan.get("request") or {}
    identity = str(req.get("identity") or "")
    if scenario == "visit" or identity == "visitor":
        out.append("身份证原件（入校核验用）")
    elif scenario in ("journey", "date"):
        out.append("身份证原件（购票 / 入住 / 取票）")
    else:
        out.append("校园卡 / 玉兰卡")
    if not weather.get("known") or weather.get("rain_or_snow"):
        out.append("通用：伞或防水外套")
    if weather.get("hot"):
        out.append("通用：防晒、补水")
    out.append("通用：充电宝、少量现金")
    me = ((plan.get("request") or {}).get("mobility") or "").strip()
    if me and me not in ("walk",):
        out.append("通用：确认交通卡 / 乘车码可用")
    return out


def build_brief(plan: dict, city: str = "", scenario: str = "") -> dict[str, Any]:
    """把 `/api/plan` 的 plan 字典压成一页纸。

    ``plan`` 必须是 DTO 形状（前端拿到的那份）；缺失字段一律降级为"未获取"，
    绝不为了好看补一个编出来的电话或时间。
    """
    from llm.guide import load_guide

    req = plan.get("request") or {}
    scenario = (scenario or plan.get("scenario") or "").strip()
    city = (city or plan.get("city") or req.get("city") or "").strip()
    guide = load_guide(city) if city else {}
    items = _items(plan)
    weather = _weather_line(plan)
    bookings = _bookings(plan, guide)
    day = _trip_date(plan)

    first = items[0] if items else {}
    last = items[-1] if items else {}
    origin_leg = (plan.get("meta") or {}).get("origin_leg") or {}
    return_leg = (plan.get("meta") or {}).get("return_leg") or {}
    trains = (plan.get("meta") or {}).get("last_trains") or []
    total_cost = sum(float(d.get("total_cost") or 0) for d in plan.get("days") or [])
    travelers = int(req.get("travelers") or 1)
    budget = float(req.get("daily_budget") or 0)
    journey = (plan.get("meta") or {}).get("journey") or {}

    # 最晚出门：第一站到达 − 出发段耗时 − 10 分钟缓冲。
    # 没有出发段（人在起点）时不编一个"出门时刻"。
    leave_by, leave_basis = "", ""
    if first:
        travel0 = float(origin_leg.get("minutes") or 0)
        t0 = first.get("transport") or {}
        if not travel0 and t0.get("mode") not in (None, "start"):
            travel0 = float(t0.get("minutes") or 0)
        first_arr = _m(first.get("arrive") or "")
        if travel0 > 0 and first_arr >= 0:
            leave_by = _hhmm(first_arr - int(round(travel0)) - 10)
            leave_basis = "出发段 %d 分钟 + 10 分钟缓冲" % int(round(travel0))
        hub_leave = str(journey.get("hub_leave_center") or "") if isinstance(journey, dict) else ""
        if hub_leave and _valid_hhmm(hub_leave):
            leave_by = hub_leave
            leave_basis = "从市区去机场/车站的倒推时刻（含到站缓冲）"

    arrival_rows = [
        {"k": "日期", "v": day or "未指定"},
        {"k": "最晚出门", "v": (leave_by + "（" + leave_basis + "）") if leave_by else "未计算（没有出发段）"},
        {"k": "第一站", "v": "%s %s" % (first.get("arrive", ""), first.get("name", "")) if first else "—"},
        {"k": "最后一站", "v": "%s %s" % (last.get("leave", ""), last.get("name", "")) if last else "—"},
        {"k": "出发打车", "v": ("约 %.0f 元 / %s 分钟（%s）" % (
            origin_leg.get("fare") or 0, origin_leg.get("minutes") or 0,
            origin_leg.get("basis") or "估算")) if origin_leg else "未计入（出发地未入库）"},
    ]
    if isinstance(journey, dict) and journey:
        for key, label in (("outbound", "去程"), ("return", "返程")):
            leg = journey.get(key) or {}
            if isinstance(leg, dict) and leg:
                arrival_rows.append({"k": label, "v": "%s %s：%s → %s，%s–%s（示例班次）" % (
                    leg.get("mode") or "", leg.get("service_no") or "",
                    leg.get("from_city") or "", leg.get("to_city") or "",
                    leg.get("depart") or "", leg.get("arrive") or "")})

    sections: list[dict[str, Any]] = []
    sections.append({"title": "出发与到达", "rows": arrival_rows})
    sections.append({
        "title": "必须提前办的事",
        "bookings": bookings,
        "rows": [{"k": "共", "v": "%d 项" % len(bookings)}] if bookings else
                [{"k": "预约", "v": ("本目的地无需入校预约" if guide.get("guide_kind") != "city"
                                     else "城市公共空间通常无需预约")}],
    })
    sections.append({
        "title": "天气与穿衣",
        "rows": [{"k": "天气", "v": weather["text"]}] +
                [{"k": "建议", "v": t} for t in weather["tips"]],
    })
    transport_rows = []
    if trains and scenario != "journey":
        for t in trains[:3]:
            transport_rows.append({"k": "末班", "v": "%s %s %s 末班 %s（%s）" % (
                t.get("kind") or "", t.get("line") or "", t.get("station") or "",
                t.get("last_time") or "", t.get("source_date") or "未标注")})
    elif scenario != "journey":
        transport_rows.append({"k": "末班", "v": "末班车时刻未入库，赶末班请提前查证"})
    if return_leg:
        transport_rows.append({"k": "返程", "v": "打车回校约 %s 分钟 / ¥%s（%s）" % (
            return_leg.get("minutes") or "?", return_leg.get("fare") or "?",
            return_leg.get("basis") or "估算")})
    if isinstance(journey, dict) and journey:
        transport_rows.append({"k": "赶车", "v": "建议 %s 从市区出发，预留 %s 分钟到站" % (
            journey.get("hub_leave_center") or "按班次倒推",
            journey.get("transfer_min") or "?")})
    sections.append({"title": "交通与末班", "rows": transport_rows})
    jb0 = journey.get("budget_pp") if isinstance(journey, dict) else None
    cap = budget or float(jb0 or 0)
    budget_rows = [
        {"k": "已估算", "v": "%.2f 元（人均 / 单人交通）" % total_cost},
        {"k": "预算上限", "v": ("%.2f 元/人" % cap) if cap else "未设置"},
        {"k": "人数", "v": "%d 人%s" % (travelers, "" if travelers == 1 else
                                      "，合计约 %.2f 元" % (total_cost * travelers))},
    ]
    jb = journey.get("budget") if isinstance(journey, dict) else {}
    if isinstance(jb, dict) and jb:
        budget_rows.insert(0, {"k": "全程人均", "v": "约 %.0f 元（交通 %.0f / 住宿 %.0f / 当地 %.0f / 伴手礼 %.0f）" % (
            jb.get("total_pp") or 0, jb.get("transport_pp") or 0, jb.get("stay_pp") or 0,
            jb.get("local_pp") or 0, jb.get("souvenir_pp") or 0)})
    sections.append({"title": "预算", "rows": budget_rows})
    notes = list((guide.get("notes") or [])[:4])
    if isinstance(journey, dict) and journey.get("notes"):
        notes = list(journey["notes"])[:3] + notes
    sections.append({
        "title": "紧急与注意",
        "rows": [{"k": "注意", "v": n} for n in notes] or
                [{"k": "注意", "v": "无额外事项；以现场公告为准"}],
        "guide": links_mod.guide_page(city) if city else "",
    })

    # 城市行程写城市名（大连），校园/访客写校名（大连理工大学）
    place = links_mod.city_place(city) if city else ""
    if city and scenario in ("journey", "date"):
        try:
            from data.cities import city_info

            info = city_info(city)
            if info:
                place = re.sub(r"[（(].*?[)）]", "", info.name or "").strip() or place
        except Exception:                   # noqa: BLE001 - 展示名拿不到就用默认口径
            pass

    return {
        "title": "行前一页纸",
        "day": day,
        "city": city,
        "place": place,
        "scenario": scenario,
        "headline": _headline(plan, first, last),
        "leave_by": leave_by,
        "leave_basis": leave_basis,
        "packing": _packing(plan, weather, scenario),
        "sections": sections,
        "bookings": bookings,
        "weather": weather,
        "guide_url": links_mod.guide_page(city) if city else "",
    }


def _headline(plan: dict, first: dict, last: dict) -> str:
    n = len(_items(plan))
    if not n:
        return "这一版没有排入站点"
    return "%s–%s，%d 站；从 %s 开始，%s 收尾" % (
        first.get("arrive", ""), last.get("leave", ""), n,
        first.get("name", ""), last.get("name", ""))


def build_checklist(city: str = "", date: str = "", scenario: str = "visit",
                    open_at: str = "") -> dict[str, Any]:
    """独立预约清单：不用先生成行程，只要目的地 + 出行日期。

    「其他功能」页的③号卡片用它。日期为空时不编期限（写"出发前确认"）。
    ``open_at`` 是放票时刻，统一成 ``YYYY-MM-DDTHH:MM``：用户填的优先；
    没填时从 ``spots[].booking_open``（官方核实过的放票规则）自动算。
    它只用于倒计时与日历提醒，不参与"最晚办理日"的计算。
    """
    from llm.guide import load_guide

    city = (city or "").strip()
    guide = load_guide(city) if city else {}
    fake_plan = {
        "city": city,
        "scenario": scenario,
        "generated_at": "",
        "request": {"date": date, "city": city},
        "days": [],
        "meta": {},
    }
    bookings = _bookings(fake_plan, guide)
    place = links_mod.city_place(city) if city else ""
    user_open = _parse_open(open_at, date)
    auto = {} if user_open else _guide_open(guide, date)
    open_norm = user_open or str(auto.get("open_at") or "")
    return {
        "city": city,
        "place": place,
        "day": date,
        "open_at": open_norm,                 # YYYY-MM-DDTHH:MM
        "open_auto": bool(auto),
        "open_note": str(auto.get("note") or ""),
        "open_source": str(auto.get("source") or ""),
        "open_source_date": str(auto.get("source_date") or ""),
        "open_name": str(auto.get("name") or ""),
        "bookings": bookings,
        "guide_url": links_mod.guide_page(city) if city else "",
        "ics": to_ics({"day": date, "bookings": bookings,
                       "open_at": open_norm, "place": place,
                       "open_from_guide": bool(auto),
                       "open_name": str(auto.get("name") or "")}),
    }


def to_markdown(brief: dict[str, Any]) -> str:
    """给微信/打印用的一页纸。只写 brief 里已有的字段。"""
    out = ["# " + brief.get("title", "行前一页纸")]
    head = " · ".join(x for x in (brief.get("day"), brief.get("place") or brief.get("city")) if x)
    if head:
        out.append("> " + head)
    out.append("")
    if brief.get("headline"):
        out.append("**" + brief["headline"] + "**")
        out.append("")
    if brief.get("packing"):
        out.append("## 出门带这些")
        out.extend("- [ ] " + x for x in brief["packing"])
        out.append("")
    for sec in brief.get("sections") or []:
        out.append("## " + sec["title"])
        for b in sec.get("bookings") or []:
            if b.get("urgent"):
                due = "（今天就要办）"
            elif b.get("due"):
                due = "（最晚 %s 前办）" % b["due"]
            else:
                due = "（出发前确认）"
            url = (" " + b["url"]) if b.get("url") else ""
            out.append("- [ ] **%s**%s%s" % (b["title"], due, url))
            if b.get("how"):
                out.append("  - " + b["how"])
        for r in sec.get("rows") or []:
            out.append("- **%s**：%s" % (r["k"], r["v"]))
        if sec.get("guide"):
            out.append("- 完整须知：%s" % sec["guide"])
        out.append("")
    out.append("> 预约渠道与证件要求来自事实层；通用建议已标注「通用」。")
    return "\n".join(out)


def to_ics(brief: dict[str, Any]) -> str:
    """把"提前办的事"写成日历提醒。

    每条预约一个 **09:00 的定时事件**（不是全天事件）：
    全天事件在多数日历里不会在早上响，而"提前办"恰恰需要当天上午被提醒。
    用户填了放票时刻的，再多一条"放票"事件，提前 10 分钟响。
    """
    day = brief.get("day") or "1970-01-01"
    dt_day = day.replace("-", "")
    now = datetime.now().strftime("%Y%m%dT%H%M%S")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0",
             "PRODID:-//ai-trip-planner//brief//v4.9//CN", "CALSCALE:GREGORIAN",
             "X-WR-CALNAME:行前预约提醒",
             # 订阅场景：让日历每 6 小时回来拉一次（Google/Outlook 认这两个字段）
             "REFRESH-INTERVAL;VALUE=DURATION:PT6H",
             "X-PUBLISHED-TTL:PT6H"]
    for i, b in enumerate(brief.get("bookings") or [], 1):
        due = b.get("due") or day or datetime.now().strftime("%Y-%m-%d")
        dt = due.replace("-", "")
        # 点位自身带"官方放票时刻"的，事件就落在放票那一刻，而不是早上 9 点；
        # 这样北京故宫这类"前 7 天 20:00 放票"的规则不会被记成"早上该办"。
        bm = re.fullmatch(r"(\d{4}-\d{2}-\d{2})T(\d{2}):(\d{2})",
                          str(b.get("open_at") or ""))
        if bm:
            bdt = bm.group(1).replace("-", "")
            start_min = int(bm.group(2)) * 60 + int(bm.group(3))
            end_min = min(24 * 60 - 1, start_min + 30)
            stamp = "%sT%s%s00" % (bdt, bm.group(2), bm.group(3))
            end_stamp = "%sT%02d%02d00" % (bdt, end_min // 60, end_min % 60)
            trigger = "-PT10M"
        else:
            stamp = "%sT090000" % dt
            end_stamp = "%sT091500" % dt
            trigger = "-PT0S"
        desc = "；".join(x for x in (b.get("how"), b.get("url")) if x)
        lines += [
            "BEGIN:VEVENT",
            "UID:brief-%s-%d@ai-trip-planner" % (stamp[:8], i),
            "DTSTAMP:%s" % now,
            "DTSTART:%s" % stamp,
            "DTEND:%s" % end_stamp,
            "SUMMARY:%s" % ("提前办：" + b["title"]).replace(",", "\\,"),
            "DESCRIPTION:%s" % desc.replace(",", "\\,"),
            "BEGIN:VALARM",
            "ACTION:DISPLAY",
            "DESCRIPTION:%s" % ("该办预约了：" + b["title"]).replace(",", "\\,"),
            "TRIGGER:%s" % trigger,
            "END:VALARM",
            "END:VEVENT",
        ]
    # 出门提醒：到点前 10 分钟响一次（"该出门了"）
    leave = str(brief.get("leave_by") or "")
    if _valid_hhmm(leave) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", day or ""):
        lh, lm = leave.split(":")
        lstart = int(lh) * 60 + int(lm)
        lend = min(24 * 60 - 1, lstart + 15)
        place = str(brief.get("place") or "目的地")
        lines += [
            "BEGIN:VEVENT",
            "UID:leave-%s@ai-trip-planner" % day.replace("-", ""),
            "DTSTAMP:%s" % now,
            "DTSTART:%sT%s%s00" % (day.replace("-", ""), lh, lm),
            "DTEND:%sT%02d%02d00" % (day.replace("-", ""), lend // 60, lend % 60),
            "SUMMARY:%s" % ("出发：" + place).replace(",", "\\,"),
            "DESCRIPTION:该出门了；到第一站前留了 10 分钟缓冲。",
            "BEGIN:VALARM",
            "ACTION:DISPLAY",
            "DESCRIPTION:%s" % ("该出门了：" + place).replace(",", "\\,"),
            "TRIGGER:-PT10M",
            "END:VALARM",
            "END:VEVENT",
        ]

    open_at = str(brief.get("open_at") or "")
    m = re.fullmatch(r"(\d{4}-\d{2}-\d{2})T(\d{2}):(\d{2})", open_at)
    if m and not brief.get("open_from_guide"):
        oday, hh, mm = m.group(1), m.group(2), m.group(3)
        oday_compact = oday.replace("-", "")
        start_min = int(hh) * 60 + int(mm)
        end_min = min(24 * 60 - 1, start_min + 30)
        stamp = "%sT%s%s00" % (oday_compact, hh, mm)
        end_stamp = "%sT%02d%02d00" % (oday_compact, end_min // 60, end_min % 60)
        place = str(brief.get("open_name") or brief.get("place") or "目的地")
        lines += [
            "BEGIN:VEVENT",
            "UID:open-%s@ai-trip-planner" % oday_compact,
            "DTSTAMP:%s" % now,
            "DTSTART:%s" % stamp,
            "DTEND:%s" % end_stamp,
            "SUMMARY:%s" % ("放票：" + place).replace(",", "\\,"),
            "DESCRIPTION:到点去官方入口预约；本工具只提醒，不代提交。",
            "BEGIN:VALARM",
            "ACTION:DISPLAY",
            "DESCRIPTION:%s" % ("10 分钟后放票：" + place).replace(",", "\\,"),
            "TRIGGER:-PT10M",
            "END:VALARM",
            "END:VEVENT",
        ]
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"
