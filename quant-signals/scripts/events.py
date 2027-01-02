"""事件与消息面闸门（Events Gate）

只做「否决」，不做「加分」——这是设计原则：
  - 财报临近 → 强制降级（不新开仓）
  - 红旗新闻 → 降级
  - 舆情/事件利好 → 最多恢复到中性，绝不越过趋势评级

数据源：Longbridge finance-calendar / news（已登录 CLI）

用法：
    python3 events.py --symbols NVDA.US AAPL.US
    from events import check
    r = check(["NVDA.US"])
"""

from __future__ import annotations


# --- 跨 skill 路径引导（勿删）---
import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _bootstrap as _bs
_bs.ensure_paths("signals", _Path(__file__).resolve().parent.parent)
# --- end ---

import argparse
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from data_adapter import DataError, get_provider

BASE = Path(__file__).resolve().parent.parent
FLAGS = BASE / "config" / "news_flags.json"
CACHE = BASE / "output" / "events_cache.json"

DEFAULT_FLAGS = {
    "severe": [
        "10-Q", "10-K", "延迟提交", "delayed filing", "late filing",
        "SEC investigation", "SEC probe", "subpoena", "传票",
        "restatement", "重述", "accounting irregularit", "财务造假",
        "resign", "辞职", "ousted", "被免职", "forced out", "被迫离开",
        "antitrust", "反垄断", "break up", "分拆", "broken up",
        "class action", "集体诉讼", "lawsuit", "起诉",
        "bankruptcy", "破产", "going concern", "持续经营"
    ],
    "moderate": [
        "guidance cut", "下调指引", "cuts forecast", "warns",
        "downgrade", "下调评级", "misses estimates", "不及预期",
        "layoff", "裁员", "recall", "召回", "strike", "罢工",
        "delay", "延期", "halt", "暂停", "export curb", "出口管制",
        "hearing", "听证", "congress", "国会", "probe", "调查"
    ],
}

# 指数/宽基 ETF：个股级别的红旗（治理、诉讼、财报）不适用，避免假阳性
INDEX_ETFS = {
    "SPY.US", "QQQ.US", "IWM.US", "DIA.US", "VOO.US", "VTI.US",
    "SPXL.US", "TQQQ.US", "SQQQ.US", "SOXL.US", "SOXS.US"
}
# 对指数 ETF 只保留系统性关键词
INDEX_KEYWORDS = [
    "fed", "fomc", "rate cut", "rate hike", "cpi", "inflation",
    "recession", "federal reserve", "treasury", "yield"
]

SEVERE_PENALTY = 2      # 降两级
MODERATE_PENALTY = 1    # 降一级
GRADES = ["A", "B", "C", "D"]


# ---------------------------------------------------------------- 配置

def load_flags() -> dict:
    if FLAGS.exists():
        try:
            return {**DEFAULT_FLAGS, **json.loads(FLAGS.read_text(encoding="utf-8"))}
        except Exception:
            pass
    else:
        if not FLAGS.parent.exists():
            FLAGS.parent.mkdir(parents=True, exist_ok=True)
        FLAGS.write_text(json.dumps(DEFAULT_FLAGS, ensure_ascii=False, indent=2),
                         encoding="utf-8")
    return dict(DEFAULT_FLAGS)


# ---------------------------------------------------------------- 财报日历

def earnings_calendar(days_ahead: int = 30) -> dict[str, dict]:
    """返回 {symbol: {date, session, content}}，只保留未来 N 天。"""
    p = get_provider()
    out: dict[str, dict] = {}
    try:
        raw = p._run(["finance-calendar", "report", "--filter", "watchlist", "--market", "US"])
    except (DataError, AttributeError):
        try:
            raw = p._run(["finance-calendar", "report", "--market", "US"])
        except DataError:
            return {}

    today = datetime.now(ZoneInfo("America/New_York")).date()
    limit = today + timedelta(days=days_ahead)

    for block in (raw.get("list") or []):
        for info in (block.get("infos") or []):
            sym = info.get("symbol")
            ds = str(info.get("date", ""))
            m = re.match(r"(\d{4})[.\-/](\d{2})[.\-/](\d{2})", ds)
            if not (sym and m):
                continue
            try:
                d = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3))).date()
            except ValueError:
                continue
            if today <= d <= limit:
                prev = out.get(sym)
                if not prev or d < prev["date"]:
                    out[sym] = {
                        "date": d,
                        "days_until": (d - today).days,
                        "session": info.get("date_type", ""),
                        "content": info.get("content", ""),
                        "name": info.get("counter_name", ""),
                    }
    return out


# ---------------------------------------------------------------- 新闻红旗

def _source_tier(title: str) -> int:
    """轻量来源分级（完整版在 verify.py，这里避免循环依赖）。"""
    low = title.lower()
    t1 = ("reuters", "bloomberg", "wsj", "cnbc", "financial times", "nikkei", "associated press")
    t2 = ("benzinga", "marketwatch", "seekingalpha", "yahoo finance", "barron", "morningstar")
    if any(k in low for k in t1):
        return 1
    if any(k in low for k in t2):
        return 2
    t4 = ("twitter", "reddit", "stocktwits")
    if any(k in low for k in t4):
        return 4
    return 3


def _match(text: str, words: list[str]) -> list[str]:
    """关键词匹配。

    2026-12-20 修复：原来是纯子串匹配，产生大量误报——
      - "congress" 命中 "Congresswoman Shares Her Portfolio"（议员八卦，与公司无关）
      - "downgrade" 命中 "Wells Fargo Bullish on Broadcom…Downgrades [另一家]"
      - "probe" 命中 "Foxconn helps probe into theft of Nvidia chips"（这是查第三方）
    现在英文词要求词边界（前后不能是字母），中文仍按子串。
    仍然无法判断「主语是不是这家公司」——那一步交给模型，见 references/analysis-framework.md。
    """
    low = text.lower()
    hits = []
    for w in words:
        wl = w.lower().strip()
        if not wl:
            continue
        if wl.isascii():
            if re.search(r"(?<![a-z0-9])" + re.escape(wl) + r"(?![a-z0-9])", low):
                hits.append(w)
        elif wl in low:
            hits.append(w)
    return hits


def news_burst(items: list[dict], now: datetime | None = None) -> dict:
    """新闻密度统计（确定性）：近 24h / 48h 条数 vs 之前日均基线。

    2026-12-20 新增。起因：ANT 的「预训练禁令 → MITNC 代码级封锁」和
    「招股书承诺支出 9009 亿」都不在标题关键词表里，靠词表永远漏；
    但它们的共同特征是「新闻突然密集」——48h 内 30+ 条 vs 此前日均个位数。
    这里只报事实（条数/倍率），是否「必须读」由调用方按 burst 决定。
    """
    now = now or datetime.now(timezone.utc)
    ts = []
    for it in items:
        t = _to_dt(it.get("published_at") or it.get("time"))
        if t is not None:
            ts.append(t)
    recent_24 = sum(1 for t in ts if now - t <= timedelta(hours=24))
    recent_48 = sum(1 for t in ts if now - t <= timedelta(hours=48))
    older = [t for t in ts if now - t > timedelta(hours=48)]
    if len(older) >= 2:
        span_days = max(1.0, (max(older) - min(older)).total_seconds() / 86400 + 1)
        baseline = len(older) / span_days
    else:
        baseline = 0.0
    threshold = max(8.0, baseline * 4.0)     # 48h 内 ≥ 8 条，且 ≥ 日均的 2 倍
    return {
        "recent_24h": recent_24,
        "recent_48h": recent_48,
        "baseline_per_day": round(baseline, 1),
        "threshold": round(threshold, 1),
        "burst": bool(recent_48 >= threshold),
        "count": len(ts),
    }


def scan_news(symbol: str, count: int = 40, days: int = 7) -> dict:
    """扫描近期新闻，返回命中的红旗词。

    指数 ETF 特殊处理：新闻标题里出现个股名字（如 Nvidia 听证会）不算它的风险，
    只匹配系统性宏观关键词，否则会天天误报。
    """
    p = get_provider()
    flags = load_flags()
    is_index = symbol in INDEX_ETFS
    try:
        items = p.news(symbol, count=count)
    except DataError:
        return {"symbol": symbol, "error": "新闻获取失败", "severe": [], "moderate": [],
                "burst": {"burst": False, "recent_48h": 0, "baseline_per_day": 0.0}}

    cutoff = datetime.now(ZoneInfo("UTC")) - timedelta(days=days)
    severe_hits: list[dict] = []
    moderate_hits: list[dict] = []
    index_hits: list[dict] = []

    for it in items:
        title = str(it.get("title") or "")
        pub = str(it.get("published_at") or it.get("time") or "")
        try:
            ts = datetime.fromisoformat(pub.replace("Z", "+00:00"))
            if ts < cutoff:
                continue
        except Exception:
            pass

        if is_index:
            # 指数只看宏观/系统性，不看个股新闻
            if _match(title, INDEX_KEYWORDS):
                moderate_hits.append({"title": title[:110], "words": ["宏观"], "at": pub[:16]})
            continue

        s = _match(title, flags.get("severe", []))
        m = _match(title, flags.get("moderate", []))
        ie = _match(title, flags.get("index_event", []))
        # 时效衰减：隔夜后消息作用显著下降（夜盘已消化）
        try:
            w = effective_weight(pub, kind=classify_kind(title))
        except Exception:
            w = 1.0
        if s:
            tier = _source_tier(title)
            severe_hits.append({"title": title[:110], "words": s, "at": pub[:16],
                                "tier": tier, "weight": round(w, 3)})
        elif m:
            tier = _source_tier(title)
            moderate_hits.append({"title": title[:110], "words": m, "at": pub[:16],
                                  "tier": tier, "weight": round(w, 3)})
        if ie:
            index_hits.append({"title": title[:110], "words": ie, "at": pub[:16]})

    # 时效过滤：权重 < 0.30 视为「已被市场消化」，不再作为降级依据
    DECAY_FLOOR = 0.30
    stale = [h for h in severe_hits + moderate_hits
             if h.get("weight", 1.0) < DECAY_FLOOR]
    severe_hits = [h for h in severe_hits if h.get("weight", 1.0) >= DECAY_FLOOR]
    moderate_hits = [h for h in moderate_hits if h.get("weight", 1.0) >= DECAY_FLOOR]

    # 2026-12-20 修正「严重度倒挂」：
    # 原来 severe 要「tier≤2 来源」或「2 条独立来源」才生效，但新闻接口没有来源字段
    # （只有 id/title/url/published_at），tier 从标题文本猜 → 永远=3 → 单条 severe 永远不触发；
    # 而 moderate 单条任意来源就直接罚 1 级。等于轻证据重罚、重证据不罚。
    # 现在：severe 单条即生效（罚 2 级）；moderate 需 ≥2 条才生效（罚 1 级），单条只记录不降级。
    severe_active = severe_hits
    moderate_active = moderate_hits if len(moderate_hits) >= 2 else []
    burst = news_burst(items)

    return {
        "symbol": symbol,
        "is_index": is_index,
        "burst": burst,
        "severe": severe_active[:5],
        "severe_unconfirmed": [],
        "moderate": moderate_active[:5],
        "moderate_all": moderate_hits[:5],
        "severe_count": len(severe_active),
        "severe_unconfirmed_count": 0,
        "moderate_count": len(moderate_active),
        "moderate_single_count": len(moderate_hits) - len(moderate_active),
        "index_events": index_hits[:5],
        "index_event_count": len(index_hits),
        "stale_count": len(stale),
        "stale_titles": [h["title"][:60] for h in stale[:3]],
    }


# ---------------------------------------------------------------- 综合

def downgrade(grade: str, levels: int) -> str:
    if grade not in GRADES:
        return grade
    i = min(GRADES.index(grade) + levels, len(GRADES) - 1)
    return GRADES[i]


def check(symbols: list[str], days_ahead: int = 30,
          earnings_block_days: int = 2) -> dict:
    """对一组标的做事件检查，返回每个标的的降级建议。"""
    cal = earnings_calendar(days_ahead=days_ahead)
    out = {}
    for sym in symbols:
        news = scan_news(sym)
        reasons: list[str] = []
        penalty = 0

        # 财报临近
        earn = cal.get(sym)
        if earn and earn["days_until"] <= earnings_block_days:
            penalty = max(penalty, 2)
            reasons.append(
                f"财报 {earn['days_until']} 天后（{earn['date']} {earn['session']}）→ 禁止开新仓")
        elif earn:
            reasons.append(f"财报 {earn['days_until']} 天后（{earn['date']}）")

        # 红旗新闻（指数 ETF 不做新闻降级：宏观新闻是常态，会天天误报）
        if news.get("is_index"):
            pass
        elif news.get("severe_count", 0) > 0:
            penalty = max(penalty, SEVERE_PENALTY)
            reasons.append(f"红旗新闻 {news['severe_count']} 条："
                           + "；".join(h["title"][:46] for h in news["severe"][:2]))
        elif news.get("moderate_count", 0) > 0:
            penalty = max(penalty, MODERATE_PENALTY)
            reasons.append(f"关注级新闻 {news['moderate_count']} 条："
                           + "；".join(h["title"][:40] for h in news["moderate"][:2]))
        elif news.get("moderate_single_count", 0) > 0:
            reasons.append(f"关注级新闻 {news['moderate_single_count']} 条（单条不降级，需≥2条）")
        elif news.get("error"):
            reasons.append(news["error"])

        # 新闻密集：不降级（密度≠利空），但强制人工/模型通读正文
        # （2026-12-20 新增：ANT 两条爆炸新闻都不在词表里，靠密度发现）
        _b = news.get("burst") or {}
        if _b.get("burst"):
            reasons.append(
                f"新闻密集：近48h {_b['recent_48h']} 条（基线 {_b['baseline_per_day']}/日）"
                f" → 必须运行 news_audit.py 通读正文")

        # 指数事件（纳入/再平衡/被动买盘）：只提示不降级 —— 方向要看「买盘是否已用完」
        # （2026-12-21 新增：ANT 入纳指 12-21 生效，187 亿被动买盘在 12-18 收盘买完）
        if news.get("index_event_count", 0) > 0:
            reasons.append(
                f"指数事件 {news['index_event_count']} 条（纳入/再平衡/被动买盘）"
                f" → 核对权重、被动规模($bn)、生效日；区分「短期已定价」与「长期中性偏多」")

        out[sym] = {
            "earnings": earn,
            "news": news,
            "penalty": penalty,
            "reasons": reasons,
            "block_new": penalty >= 2,
        }
    return out


# 2027-01-02 新增：同一方向的事件只降一次（取最严），不连乘/连降。
# 12-31 复盘：grade 被 regime 定一次、再被多个事件（新闻密集+财报临近+指数事件）各降 1-2 级，
# 最终 grade 是谁也说不清。现在 select_events() 按「方向」挑出最严的一条，apply 只作用一次。
_DIR_BY_REASON = [
    ("财报", "earnings"), ("新闻密集", "news"), ("指数", "index"),
    ("停牌", "halt"), ("跳空", "gap"), ("公告", "filing"),
]


def _infer_direction(reasons: list[str], raw_key: str) -> str:
    """把 event dict 的键/理由映射成事件方向（earnings / news / index / other…）。"""
    for kw, d in _DIR_BY_REASON:
        if any(kw in str(r) for r in reasons or []):
            return d
    return str(raw_key or "other")


class _EventList(list):
    """既像 list（direction/penalty/reasons 列表）又像 dict（按方向取最严）。"""
    def __init__(self, seq=None):
        super().__init__(seq or [])

    def get(self, k, default=None):
        if k == "events":
            return list(self)
        return default

    def items(self):
        return [(i, x) for i, x in enumerate(self)]


def select_events(ev) -> list[dict]:
    """从事件集合里挑「同一方向取最严」的代表事件。

    输入可以是 dict{方向: {penalty, reasons}} 或 list[{penalty, reasons}]。
    输出按 penalty 降序（同 penalty 保留先出现的），每项带 direction/penalty/reasons。
    """
    out = []
    if isinstance(ev, dict):
        for k, v in (ev or {}).items():
            if isinstance(v, dict) and int(v.get("penalty") or 0) > 0:
                d = {"direction": _infer_direction(v.get("reasons") or [], k),
                     "penalty": int(v["penalty"]), **v}
                out.append(d)
    else:
        for i, v in enumerate(ev or []):
            if isinstance(v, dict) and int(v.get("penalty") or 0) > 0:
                d = {"direction": _infer_direction(v.get("reasons") or [], "ev%d" % i),
                     "penalty": int(v["penalty"]), **v}
                out.append(d)
    out.sort(key=lambda x: -x["penalty"])
    return out


def apply(grade: str, ev: dict) -> tuple[str, str]:
    """把事件结果作用到评级上。返回 (新评级, 说明)。"""
    p = ev.get("penalty", 0)
    if p <= 0:
        return grade, ""
    new = downgrade(grade, p)
    note = "；".join(ev.get("reasons", []))[:160]
    return new, (f"{grade}→{new}（事件降级）：{note}" if new != grade else note)


def apply_all(grade: str, events: list[dict]) -> tuple[str, str]:
    """多个事件 → 同方向取最严，只降一次（返回新评级、理由链）。"""
    picked = select_events(events or [])
    if not picked:
        return grade, ""
    worst = picked[0]
    new, note = apply(grade, worst)
    reasons = []
    for e in picked[:3]:
        r = "；".join(e.get("reasons", []))[:80]
        reasons.append(f"[{e['direction']}] {r}")
    return new, (f"{grade}→{new}（事件降级 {worst['penalty']} 级）：" + " ｜ ".join(reasons))


# ---------------------------------------------------------------- CLI

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", nargs="+", required=True)
    ap.add_argument("--days-ahead", type=int, default=30, dest="days_ahead")
    ap.add_argument("--block-days", type=int, default=2, dest="block_days")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    res = check(args.symbols, args.days_ahead, args.block_days)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2, default=str))
        return

    for sym, ev in res.items():
        flag = "🚫" if ev["block_new"] else ("⚠️" if ev["penalty"] else "✅")
        print(f"\n{flag} {sym}（降级 {ev['penalty']} 级）")
        for r in ev["reasons"] or ["无异常"]:
            print(f"   · {r}")




# ================================================================
# 消息时效衰减（原 decay.py 并入）
# ================================================================
# 消息影响随时间指数衰减，且跨夜会加速（夜盘已 price in）。
# 三个因子叠加：自然指数衰减 × 跨夜惩罚 × 跨周末惩罚
# ================================================================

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


if __name__ == "__main__":
    main()
