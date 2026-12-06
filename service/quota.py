# @author: 甲
# @since: 2026-11-07
"""v3.0 / C4：每用户每日调用配额 + 用量看板。

三条设计约束（都是为了"对外开放时别把学校公共额度刷爆"）：

1. **默认关闭**：`DAILY_QUOTA` 未设或为 0 时完全不介入 —— 本地演示、
   CI、443 个既有测试的路径逐字不变（tests/__init__.py 钉死了环境变量）。
2. **只数烧算力的写接口**：plan / date/brief / adjust / compare。
   health / options / export / search 这类不计，避免看板被刷新刷满。
3. **口令不进看板**：用户标识用 `code`（或显式 `user`）时，
   对外只给 SHA256 前 8 位，绝不把邀请码原文回显到前端。

数据落 `.cache/quota/YYYY-MM-DD.json`，一天一个文件，重启不丢。
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
from datetime import date, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
QUOTA_DIR = ROOT / ".cache" / "quota"

# 会计数的接口（方法, 路径）
QUOTA_PATHS = frozenset({
    ("POST", "/api/plan"),
    ("POST", "/api/date/brief"),
    ("POST", "/api/adjust"),
    ("POST", "/api/compare"),
    # v3.7 生活模式同样是"排一次行程"的写接口，一并计入（默认配额关闭，不影响本地）
    ("POST", "/api/mode/food/plan"),
    ("POST", "/api/mode/gift/plan"),
    ("POST", "/api/mode/night/plan"),
    ("POST", "/api/mode/family/plan"),
    ("POST", "/api/mode/solo/plan"),
    ("POST", "/api/mode/journey/plan"),
})

_LOCK = threading.Lock()


def daily_quota() -> int:
    """每日上限；<=0 表示关闭配额（默认）。"""
    try:
        return max(0, int(os.environ.get("DAILY_QUOTA") or "0"))
    except (TypeError, ValueError):
        return 0


def enabled() -> bool:
    return daily_quota() > 0


def _user_key(query: dict[str, Any]) -> str:
    raw = str(query.get("user") or query.get("code") or "anonymous").strip()
    return raw or "anonymous"


def _display_user(key: str) -> str:
    """看板里只显示短哈希，不暴露邀请码原文。"""
    if key == "anonymous":
        return key
    return "u-" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:8]


def _path_for(day: str) -> Path:
    return QUOTA_DIR / ("%s.json" % day)


def _read_day(day: str) -> dict[str, Any]:
    p = _path_for(day)
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, UnicodeDecodeError):
        return {}


def _write_day(day: str, data: dict[str, Any]) -> None:
    try:
        QUOTA_DIR.mkdir(parents=True, exist_ok=True)
        _path_for(day).write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except OSError:
        pass                    # 只读盘/沙箱写不进去时，配额降级为不生效也不拖垮服务


def check_and_count(method: str, path: str, query: dict[str, Any]
                    ) -> tuple[int, dict[str, Any]] | None:
    """在 dispatch 入口调一次。返回 None = 放行；返回 (429, payload) = 拒绝。"""
    cap = daily_quota()
    if cap <= 0 or (method.upper(), path) not in QUOTA_PATHS:
        return None

    today = date.today().isoformat()
    key = _user_key(query)
    with _LOCK:
        data = _read_day(today)
        row = data.get(key) or {"count": 0, "by_path": {}}
        used = int(row.get("count", 0))
        if used >= cap:
            return 429, {
                "ok": False,
                "quota_exceeded": True,
                "error": "今日调用已达上限（%d/%d），明天再来或联系管理员提额" % (used, cap),
                "quota": {"limit": cap, "used": used, "date": today},
            }
        row["count"] = used + 1
        by_path = row.get("by_path") or {}
        by_path[path] = int(by_path.get(path, 0)) + 1
        row["by_path"] = by_path
        data[key] = row
        _write_day(today, data)
    return None


def usage_report(days: int = 7) -> dict[str, Any]:
    """近 N 天用量：分日 + 分用户汇总（用户标识已脱敏）。"""
    cap = daily_quota()
    today = date.today()
    per_day: list[dict[str, Any]] = []
    totals: dict[str, int] = {}
    for i in range(days - 1, -1, -1):
        d = (today - timedelta(days=i)).isoformat()
        rows = _read_day(d)
        n = sum(int((r or {}).get("count", 0)) for r in rows.values())
        per_day.append({"date": d, "calls": n, "users": len(rows)})
        for k, r in rows.items():
            disp = _display_user(str(k))
            totals[disp] = totals.get(disp, 0) + int((r or {}).get("count", 0))
    return {
        "ok": True,
        "enabled": cap > 0,
        "daily_quota": cap,
        "today": today.isoformat(),
        "today_calls": per_day[-1]["calls"] if per_day else 0,
        "period_days": days,
        "per_day": per_day,
        "per_user": dict(sorted(totals.items(), key=lambda kv: -kv[1])),
        "counted_paths": sorted(p for _, p in QUOTA_PATHS),
    }


def reset_for_tests() -> None:
    """只给测试用：把今天与近 7 天的计数清零。

    刻意**不 unlink**：本机沙箱的 safe-delete 会拦截删除并往 stderr 刷一屏，
    写空 JSON 同样达到"归零"效果，也不留脏数据。
    """
    with _LOCK:
        for i in range(7):
            d = (date.today() - timedelta(days=i)).isoformat()
            if _path_for(d).exists():
                _write_day(d, {})
