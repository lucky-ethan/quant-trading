"""消息时效衰减（News Decay）

核心问题：一条消息对股价的影响随时间指数衰减，且**跨夜会加速衰减**。
今天的盘后消息，隔夜盘（含盘后交易）已经在定价，次日开盘时作用大打折扣。

三个衰减因子叠加：
1. 自然衰减：按半衰期指数衰减（不同事件类型半衰期不同）
2. 跨夜惩罚：跨过「收盘 → 次日开盘」这段，额外打 0.6 折（夜盘已消化）
3. 周末惩罚：跨周末额外打 0.7 折（48 小时无连续交易，但情绪会冷静）

用法：
    from decay import effective_weight, decay_news

    w = effective_weight("2026-12-11T21:00:00Z")          # → 0.53 左右
    news = decay_news(provider.news("NVDA.US"))            # 加权重排序
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

# 各类事件的半衰期（小时）——数值越大，影响越持久
HALF_LIFE_HOURS = {
    "earnings": 24.0,   # 财报：影响持续数日
    "guidance": 36.0,   # 业绩指引：比财报更持久
    "policy": 48.0,     # 政策：影响最久
    "regulation": 24.0,  # 监管/诉讼
    "analyst": 8.0,     # 分析师评级调整
    "news": 6.0,        # 一般新闻
    "flash": 3.0,       # 盘中突发（快讯）
    "social": 2.0,      # 社交媒体情绪
}

# 默认类型
DEFAULT_KIND = "news"

# 跨夜额外衰减系数（夜盘已 price in 一部分）
OVERNIGHT_DECAY = 0.6
# 跨周末额外衰减系数
WEEKEND_DECAY = 0.7

# 美股常规交易时段（ET，简化为固定值，不处理夏令时精细切换）
US_OPEN_HOUR = 9.5    # 9:30
US_CLOSE_HOUR = 16.0  # 16:00


def _to_dt(v) -> datetime | None:
    """把多种时间格式统一成 aware datetime（UTC）"""
    if v is None:
        return None
    if isinstance(v, datetime):
        return v if v.tzinfo else v.replace(tzinfo=timezone.utc)
    s = str(v).strip()
    if not s:
        return None
    # 兼容 2026-12-11T21:00:00Z / 2026-12-11 21:00:00 / 2026-12-11
    s = s.replace("Z", "+00:00")
    for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S",
                "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(s.split(".")[0] if "." in s else s, fmt)
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    try:
        dt = datetime.fromisoformat(s)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _overnight_count(start: datetime, end: datetime) -> int:
    """计算区间内跨过的「收盘→次日开盘」次数（近似）

    简化判定：起点和终点之间每跨过一个自然日边界，且该日边界之前
    已过美股收盘，就算一次跨夜。
    """
    if end <= start:
        return 0
    count = 0
    cur = start
    # 最多检查 30 天，避免异常输入死循环
    for _ in range(30):
        # 下一个美东收盘后（用 UTC 近似：ET = UTC-5，16:00 ET ≈ 21:00 UTC）
        next_close = cur.replace(hour=21, minute=0, second=0, microsecond=0)
        if next_close <= cur:
            next_close += timedelta(days=1)
        if next_close >= end:
            break
        count += 1
        cur = next_close
    return count


def _weekend_count(start: datetime, end: datetime) -> int:
    """区间内跨过的周末次数"""
    if end <= start:
        return 0
    days = (end.date() - start.date()).days
    count = 0
    for i in range(days + 1):
        d = start.date() + timedelta(days=i)
        if d.weekday() == 5:  # 周六
            count += 1
    return count


def effective_weight(published_at, now=None, kind: str = DEFAULT_KIND,
                     half_life_hours: float | None = None) -> float:
    """计算一条消息在 now 时刻的有效权重（0~1）。

    参数
    ----
    published_at : 消息发布时间（字符串或 datetime）
    now          : 当前时间，默认 UTC now
    kind         : 事件类型，见 HALF_LIFE_HOURS
    half_life_hours : 显式指定半衰期，覆盖 kind

    返回
    ----
    float 0~1。1 表示刚发生、完全有效；0.1 以下基本可忽略。
    """
    pub = _to_dt(published_at)
    if pub is None:
        return 0.3  # 时间不明：给中间偏低权重，不当作新鲜消息

    now_dt = _to_dt(now) or datetime.now(timezone.utc)

    if now_dt <= pub:
        return 1.0

    hours = (now_dt - pub).total_seconds() / 3600.0
    hl = half_life_hours if half_life_hours is not None else HALF_LIFE_HOURS.get(kind, 6.0)

    # 1) 自然指数衰减
    w = 0.5 ** (hours / hl)

    # 2) 跨夜惩罚：每跨一夜，额外乘 0.6
    nights = _overnight_count(pub, now_dt)
    if nights > 0:
        w *= OVERNIGHT_DECAY ** nights

    # 3) 跨周末惩罚
    weekends = _weekend_count(pub, now_dt)
    if weekends > 0:
        w *= WEEKEND_DECAY ** weekends

    return max(0.0, min(1.0, w))


def classify_kind(title: str) -> str:
    """从标题猜事件类型（粗粒度，用于自动分档）"""
    t = (title or "").lower()
    if any(k in t for k in ("earnings", "quarterly", "q1", "q2", "q3", "q4",
                            "营收", "净利", "财报", "业绩")):
        if any(k in t for k in ("guidance", "outlook", "forecast", "指引", "展望")):
            return "guidance"
        return "earnings"
    if any(k in t for k in ("fed", "rate", "policy", "tariff", "regulation",
                            "senate", "congress", "sec ", "doj", "政策", "监管",
                            "关税", "听证")):
        return "policy"
    if any(k in t for k in ("upgrade", "downgrade", "price target", "评级",
                            "目标价", "analyst")):
        return "analyst"
    if any(k in t for k in ("recall", "lawsuit", "probe", "investigation",
                            "召回", "诉讼", "调查")):
        return "regulation"
    return "news"


def decay_news(items: list[dict], now=None, weight_key: str = "weight") -> list[dict]:
    """给一批新闻打上衰减权重并按权重降序排列。

    items 需含标题与时间字段，自动识别常见键名：
      时间：published_at / time / datetime / date
      标题：title / headline / content
    返回原地增强后的列表（附加 weight / kind / age_hours）。
    """
    if not items:
        return []

    now_dt = _to_dt(now) or datetime.now(timezone.utc)
    out = []
    for it in items:
        if not isinstance(it, dict):
            continue
        ts = (it.get("published_at") or it.get("time")
              or it.get("datetime") or it.get("date"))
        title = it.get("title") or it.get("headline") or it.get("content") or ""
        kind = classify_kind(str(title))
        w = effective_weight(ts, now_dt, kind)

        pub = _to_dt(ts)
        age_h = round((now_dt - pub).total_seconds() / 3600.0, 1) if pub else None

        item = dict(it)
        item[weight_key] = round(w, 3)
        item["kind"] = kind
        item["age_hours"] = age_h
        out.append(item)

    out.sort(key=lambda x: x.get(weight_key, 0), reverse=True)
    return out


def summarize(items: list[dict]) -> dict:
    """给一批已加权的新闻做个汇总，便于报告展示"""
    if not items:
        return {"count": 0, "effective_count": 0, "top": None}

    eff = [i for i in items if i.get("weight", 0) >= 0.3]
    top = items[0] if items else None
    return {
        "count": len(items),
        "effective_count": len(eff),      # 权重 >= 0.3，仍值得关注
        "stale_count": len(items) - len(eff),
        "top_weight": top.get("weight") if top else 0,
        "top_title": (top.get("title") or top.get("headline") or "")[:80] if top else "",
        "top_age_hours": top.get("age_hours") if top else None,
    }


# ---------------------------------------------------------------- CLI
if __name__ == "__main__":
    import argparse
    import json

    ap = argparse.ArgumentParser(description="消息时效衰减计算")
    ap.add_argument("published_at", nargs="?", help="发布时间，如 2026-12-11T21:00:00Z")
    ap.add_argument("--kind", default=DEFAULT_KIND,
                    choices=list(HALF_LIFE_HOURS.keys()),
                    help="事件类型")
    ap.add_argument("--now", default=None, help="当前时间（默认 now）")
    ap.add_argument("--demo", action="store_true", help="跑一组演示")
    a = ap.parse_args()

    if a.demo:
        now = a.now or datetime.now(timezone.utc).isoformat()
        cases = [
            ("盘中 1 小时前", 1),
            ("盘中 3 小时前", 3),
            ("盘后 1 小时前", 1),
            ("昨天盘后（约 18 小时）", 18),
            ("前天（约 42 小时）", 42),
            ("一周前", 168),
        ]
        base = _to_dt(now) or datetime.now(timezone.utc)
        print(f"{'场景':<24}{'年龄h':>7}{'权重':>9}{'类型':>10}")
        print("-" * 52)
        for label, h in cases:
            ts = base - timedelta(hours=h)
            w = effective_weight(ts, base, "news")
            print(f"{label:<24}{h:>7}{w:>9.3f}{'news':>10}")
        print()
        print("同一条消息在不同类型下的权重（18 小时前）：")
        ts = base - timedelta(hours=18)
        for k in ("earnings", "guidance", "policy", "news", "flash"):
            print(f"  {k:<12}{effective_weight(ts, base, k):.3f}")
    elif a.published_at:
        w = effective_weight(a.published_at, a.now, a.kind)
        print(json.dumps({
            "published_at": a.published_at,
            "kind": a.kind,
            "weight": round(w, 3),
            "half_life_hours": HALF_LIFE_HOURS.get(a.kind),
            "advice": ("仍有效" if w >= 0.5 else
                       "已部分消化" if w >= 0.25 else "基本失效"),
        }, ensure_ascii=False, indent=2))
    else:
        ap.print_help()
