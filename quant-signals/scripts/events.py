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
from datetime import datetime, timedelta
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
    low = text.lower()
    return [w for w in words if w.lower() in low]


def scan_news(symbol: str, count: int = 20, days: int = 7) -> dict:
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
        return {"symbol": symbol, "error": "新闻获取失败", "severe": [], "moderate": []}

    cutoff = datetime.now(ZoneInfo("UTC")) - timedelta(days=days)
    severe_hits: list[dict] = []
    moderate_hits: list[dict] = []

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
        # 时效衰减：隔夜后消息作用显著下降（夜盘已消化）
        try:
            import decay as _decay
            w = _decay.effective_weight(pub, kind=_decay.classify_kind(title))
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

    # 时效过滤：权重 < 0.30 视为「已被市场消化」，不再作为降级依据
    DECAY_FLOOR = 0.30
    stale = [h for h in severe_hits + moderate_hits
             if h.get("weight", 1.0) < DECAY_FLOOR]
    severe_hits = [h for h in severe_hits if h.get("weight", 1.0) >= DECAY_FLOOR]
    moderate_hits = [h for h in moderate_hits if h.get("weight", 1.0) >= DECAY_FLOOR]

    # 可信度加权：三级/四级来源的红旗需要至少 2 条独立来源才升级为"确认红旗"
    confirmed = [h for h in severe_hits if h.get("tier", 3) <= 2]
    unconfirmed = [h for h in severe_hits if h.get("tier", 3) > 2]
    if not confirmed and len(unconfirmed) >= 2:
        confirmed = unconfirmed        # 多家低可信来源 → 视为确认

    return {
        "symbol": symbol,
        "is_index": is_index,
        "severe": (confirmed or [])[:5],
        "severe_unconfirmed": ([] if confirmed else unconfirmed)[:5],
        "moderate": moderate_hits[:5],
        "severe_count": len(confirmed or []),
        "severe_unconfirmed_count": 0 if confirmed else len(unconfirmed),
        "moderate_count": len(moderate_hits),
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
        elif news.get("error"):
            reasons.append(news["error"])

        out[sym] = {
            "earnings": earn,
            "news": news,
            "penalty": penalty,
            "reasons": reasons,
            "block_new": penalty >= 2,
        }
    return out


def apply(grade: str, ev: dict) -> tuple[str, str]:
    """把事件结果作用到评级上。返回 (新评级, 说明)。"""
    p = ev.get("penalty", 0)
    if p <= 0:
        return grade, ""
    new = downgrade(grade, p)
    note = "；".join(ev.get("reasons", []))[:160]
    return new, (f"{grade}→{new}（事件降级）：{note}" if new != grade else note)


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


if __name__ == "__main__":
    main()
