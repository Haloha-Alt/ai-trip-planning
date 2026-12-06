# @author: 助手
# @since: 2026-11-23
"""可点链接：官方预约入口 + 社交平台搜索直达。

为什么用「搜索直达」而不是具体视频 / 笔记
--------------------------------------
具体视频会下架、会改标题，写死一条链接过两个月就是死链；而搜索链接只依赖
关键词，永远打得开，关键词就是「地点名 + 城市 / 学校名」。数据层若确实想钉
某一条内容，把地址填进 POI 的 ``url`` 字段即可，前端会多给一个「详情」按钮 ——
扩展点留着，但不作为默认（默认的批量链接必须零维护）。

铁律
----
- **不调模型、不联网**：纯函数拼 URL，可测试、可复现；
- **官方入口只来自数据**：``visitor_guide.json`` 的 ``entry.channels[].url``，
  人工核实过才写；没有 url 就不给按钮 —— 宁缺毋假，绝不编造预约入口。
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote

# 平台顺序即按钮顺序：B站 / 抖音 / 小红书（用户点开的三个主力内容站）
PLATFORMS: tuple[tuple[str, str, str], ...] = (
    ("bilibili", "B站", "https://search.bilibili.com/all?keyword={q}"),
    ("douyin", "抖音", "https://www.douyin.com/search/{q}"),
    ("xiaohongshu", "小红书",
     "https://www.xiaohongshu.com/search_result?keyword={q}&source=web_search_result_notes"),
)

# 回到完整导览须知的站内地址（预约渠道 / 校门 / 来源都在这页）
GUIDE_PAGE = "/guide.html?city={city}"


def _q(text: str) -> str:
    """关键词编码：空格是 %20，中文按 UTF-8 百分号编码。"""
    return quote((text or "").strip(), safe="")


def keyword(name: str, place: str = "") -> str:
    """搜索关键词 = 地点名 + 城市/学校名；地名里已包含城市时不再重复。"""
    name = (name or "").strip()
    place = (place or "").strip()
    if not name or not place or place in name:
        return name
    return "%s %s" % (place, name)


def media_links(name: str, place: str = "") -> list[dict[str, str]]:
    """一个地点的三平台搜索链接。名称为空时返回空列表（不生成残链接）。"""
    if not (name or "").strip():
        return []
    q = _q(keyword(name, place))
    return [{"kind": key, "label": label, "url": tpl.format(q=q)}
            for key, label, tpl in PLATFORMS]


def detail_links(url: str) -> list[dict[str, str]]:
    """数据层给了详情链接才生成；空字符串 = 没有，不猜。"""
    url = (url or "").strip()
    if not url.startswith(("http://", "https://")):
        return []
    return [{"kind": "detail", "label": "详情", "url": url}]


def item_links(item: Any, place: str = "") -> list[dict[str, str]]:
    """行程一站的链接：详情（有才给）+ 三平台搜索。

    「返程」这类虚拟站不是可玩的地方，给了链接反而是噪音，直接跳过。
    """
    flags = list(getattr(item, "flags", None) or [])
    if "return" in flags:
        return []
    links = detail_links(getattr(item, "url", "") or "")
    links.extend(media_links(getattr(item, "name", "") or "", place))
    return links


def city_place(city_key: str) -> str:
    """城市 key → 搜索用的地名；校区包用校名（去掉「（邯郸校区）」这类后缀）。"""
    key = (city_key or "").strip()
    if not key:
        return ""
    try:
        from data.cities import city_info

        info = city_info(key)
        name = info.display_name if info else key
    except Exception:                        # noqa: BLE001 - 数据层异常不该连累链接
        name = key
    # 「复旦大学（邯郸校区）」→「复旦大学」：括号里是校区，放进搜索词会缩小结果
    return re.sub(r"[（(].*?[)）]", "", name).strip() or key


def guide_page(city_key: str) -> str:
    return GUIDE_PAGE.format(city=_q(city_key or ""))


def entry_links(city_key: str) -> list[dict[str, str]]:
    """访客入校的官方入口：只取 visitor_guide.json 里人工核实过的 url。"""
    key = (city_key or "").strip()
    if not key:
        return []
    try:
        from llm.guide import load_guide

        guide = load_guide(key)
    except Exception:                        # noqa: BLE001 - 缺事实层就当没有入口
        return []
    channels = ((guide.get("entry") or {}).get("channels") or [])
    out: list[dict[str, str]] = []
    for c in channels:
        url = str(c.get("url") or "").strip()
        if not url.startswith(("http://", "https://")):
            continue
        out.append({
            "kind": "entry",
            "label": str(c.get("name") or "官方入口"),
            "url": url,
            "note": str(c.get("note") or ""),
        })
    return out


def spot_links(spot: dict, place: str = "") -> list[dict[str, str]]:
    """导览须知里的点位链接：社媒搜索 + 数据里可选的详情页。"""
    name = str(spot.get("name") or spot.get("poi_hint") or "")
    links = detail_links(str(spot.get("url") or spot.get("detail_url") or ""))
    links.extend(media_links(name, place))
    return links


def plan_links(city_key: str) -> dict[str, Any]:
    """响应顶层 links：官方入口 + 完整须知页。前端只在有入口时显示。"""
    return {"entry": entry_links(city_key), "guide": guide_page(city_key)}
