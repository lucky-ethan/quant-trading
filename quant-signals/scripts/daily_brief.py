#!/usr/bin/env python3
"""今日重要变化（Daily Brief）—— 日报里的「指标异动 + 新闻 + 影响标的」

背景（2027-01-01）：日报目前只有「核心标的信号表」——全是静态数值（grade=C、观察），
看不出「今天和昨天比变了什么」。交易日最该看的三件事没有一张表回答：
  1. 哪些标的指标发生了**异动**（放量、波动放大、跌破/站上均线、RSI 极端、创 N 日高/低）
  2. 有哪些**新闻**（多空方向 + 涉及哪些标的）
  3. 这些新闻/异动**影响谁**（映射到观察池里的具体标的）

做法（确定性，不预测）：
  - 异动：用 signals.jsonl 的上一快照 vs 今天 rows（或 rows 自带字段计算）比较
      * 涨跌 ≥ ±3% 或 ≥ ±1.5×ATR
      * 量比 ≥ 1.8（近 5 日均量）
      * 穿越 MA20（昨在下方今在上方，反之）
      * RSI ≥ 70 或 ≤ 30
  - 新闻：金十快讯（近 24h）按观察池的中文名/代码做关键词匹配 → 得到「影响标的」
      * 每条新闻带：时间、标题（截断）、匹配到的标的、方向词（利多/利空/中性，词表确定性）
  - 输出 Markdown 段（日报用）+ JSON

用法：
    python3 daily_brief.py                 # 用 scan_latest.json + 金十
    python3 daily_brief.py --json
    python3 daily_brief.py --no-news       # 只看指标异动
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from pathlib import Path

# --- 跨 skill 路径引导（勿删）---
import _bootstrap as _bs
_bs.ensure_paths("signals", Path(__file__).resolve().parent.parent)
# --- end ---

BASE = Path(__file__).resolve().parent.parent
WF_OUT = BASE.parent / "quant-workflow" / "output"
SIGNALS_LOG = WF_OUT / "signals.jsonl"
SCAN_LATEST = WF_OUT / "scan_latest.json"
WATCHLIST = BASE.parent / "quant-workflow" / "config" / "watchlist.json"

# 方向词表（确定性 → 只做提示，不做最终判断）
BULL_WORDS = ["上调", "超预期", "增长", "创新高", "回购", "增持", "获批", "中标",
              "签订", "加码", "rights", "beats", "upgrade", "buyback", "surge", "jump"]
BEAR_WORDS = ["下调", "不及预期", "下滑", "裁员", "处罚", "调查", "诉讼", "禁令",
              "出口管制", "召回", "downgrade", "misses", "cut", "investigation", "ban"]


def _load_watchlist_names() -> dict[str, str]:
    try:
        cfg = json.loads(WATCHLIST.read_text(encoding="utf-8"))
    except Exception:
        return {}
    out: dict[str, str] = {}
    for g in (cfg.get("groups") or {}).values():
        for sym, name in (g.get("symbols") or {}).items():
            out[sym] = name
    return out


# 中文常见词里会误命中英文缩写（如 "ANT" 出现在 "Danantara"），
# 这些 token 需要「独立词边界」才算命中；来源：实测误报（2027-01-01）
_WORD_BOUND = {"amd", "ant", "meta", "pald", "spcx"}


def _tickers(sym_to_name: dict[str, str]) -> list[tuple[str, list[str]]]:
    """(symbol, [匹配关键词])：中文名 + 代码去后缀 + 英文名。"""
    out = []
    for sym, name in sym_to_name.items():
        base = sym.split(".")[0]
        kws = [k for k in {name, base, str(name).lower()} if k and len(k) >= 2]
        out.append((sym, kws))
    return out


def _hit(kw: str, low: str) -> bool:
    """关键词命中：短英文缩写要求词边界，中文/长词直接子串匹配。"""
    k = kw.lower()
    if k.isascii() and len(k) <= 5:
        return bool(re.search(r"(?<![a-z])" + re.escape(k) + r"(?![a-z])", low))
    return k in low


def _direction(text: str) -> str:
    t = text.lower()
    b = sum(1 for w in BULL_WORDS if w.lower() in t)
    s = sum(1 for w in BEAR_WORDS if w.lower() in t)
    if b > s:
        return "利多"
    if s > b:
        return "利空"
    return "中性"


# ---------------------------------------------------------------- 指标异动

def detect_moves(rows: list[dict], prev_rows: dict[str, dict] | None = None,
                 thresholds: dict | None = None) -> list[dict]:
    """从今天的 rows 找出「异动」。

    rows: scan 结果（含 symbol/close/chg_pct/rsi14/ma20/ma50/atr）
    prev_rows: {symbol: 昨天那行}（可缺；缺时只做阈值判断，不做穿越判断）
    """
    # 阈值：涨跌幅绝对值 ≥3%，或 ≥1 倍 ATR（当日波动相对自身常态异常），RSI 极端
    th = {"chg_pct": 3.0, "atr_mult": 1.0, "rsi_hi": 70, "rsi_lo": 30,
          "vol_ratio": 1.8}
    th.update(thresholds or {})
    out = []
    for r in rows:
        sym = r.get("symbol")
        if not sym or r.get("error"):
            continue
        close = r.get("close")
        if close is None:
            continue
        chg = r.get("chg_pct")
        atr = r.get("atr")
        atr_pct = (atr / close * 100) if atr and close else None
        tags: list[str] = []

        if chg is not None and abs(chg) >= th["chg_pct"]:
            tags.append(f"涨跌 {chg:+.1f}% ≥±{th['chg_pct']:.0f}%")
        if chg is not None and atr_pct and abs(chg) >= th["atr_mult"] * atr_pct:
            tags.append(f"|涨跌| {abs(chg):.1f}% ≥ 1×ATR（ATR {atr_pct:.1f}%）")
        vr = r.get("volume_ratio")
        if vr is not None and vr >= th["vol_ratio"]:
            tags.append(f"量比 {vr:.1f}（≥{th['vol_ratio']}）")
        rsi = r.get("rsi14")
        if rsi is not None and rsi >= th["rsi_hi"]:
            tags.append(f"RSI {rsi:.0f} 超买")
        elif rsi is not None and rsi <= th["rsi_lo"]:
            tags.append(f"RSI {rsi:.0f} 超卖")
        ma20 = r.get("ma20")
        if prev_rows and sym in prev_rows and prev_rows[sym].get("close") is not None and ma20:
            pc = prev_rows[sym]["close"]
            if pc < ma20 <= close:
                tags.append("收盘上穿 MA20")
            elif pc > ma20 >= close:
                tags.append("收盘下破 MA20")
        if tags:
            out.append({"symbol": sym, "close": close, "chg_pct": chg,
                        "atr_pct": round(atr_pct, 1) if atr_pct else None,
                        "rsi14": rsi, "tags": tags})
    return out


def prev_snapshot(signals_log: Path, today: str | None = None) -> dict[str, dict]:
    """从 signals.jsonl 取最近一次「非当日」的快照 → {symbol: row}。"""
    if not signals_log.exists():
        return {}
    today = today or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    recs = []
    for line in signals_log.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            r = json.loads(line)
        except Exception:
            continue
        ts = str(r.get("ts") or "")[:10]
        if ts and ts < today:
            recs.append(r)
    if not recs:
        return {}
    last_day = max(str(r.get("ts") or "")[:10] for r in recs)
    return {r["symbol"]: r for r in recs if str(r.get("ts") or "")[:10] == last_day}


# ---------------------------------------------------------------- 新闻

def news_items(hours: int = 24, limit: int = 300) -> list[dict]:
    """金十快讯（近 N 小时）。"""
    try:
        import jin10_client as j10
    except Exception:
        return []
    if not j10.available():
        return []
    try:
        items = j10.list_flash().get("items") or []
    except Exception:
        try:
            items = j10.search_flash("", limit=limit)
        except Exception:
            return []
    now = datetime.now(timezone.utc)
    out = []
    for it in items:
        t = str(it.get("time") or "")
        try:
            dt = datetime.fromisoformat(t.replace("Z", "+00:00"))
        except Exception:
            continue
        if now - dt > timedelta(hours=hours):
            continue
        txt = " ".join(str(it.get("content") or it.get("title") or "").split())
        if not txt:
            continue
        out.append({"time": t, "content": txt})
    out.sort(key=lambda x: x["time"], reverse=True)
    return out[:limit]


def map_news(news: list[dict], sym_to_name: dict[str, str]) -> list[dict]:
    """新闻 → 影响标的（关键词匹配）。"""
    tick = _tickers(sym_to_name)
    out = []
    for it in news:
        txt = it["content"]
        low = txt.lower()
        hit = []
        for sym, kws in tick:
            if any(_hit(k, low) for k in kws):
                hit.append(sym)
        if not hit:
            continue
        out.append({
            "time": it["time"],
            "title": txt[:90],
            "direction": _direction(txt),
            "symbols": hit,
        })
    return out


# ---------------------------------------------------------------- 渲染

def render(brief: dict) -> str:
    L = []
    moves = brief.get("moves") or []
    if moves:
        L.append("| 标的 | 收盘 | 当日 | 异动 |")
        L.append("|---|---|---|---|")
        for m in moves[:12]:
            L.append(f"| {m['symbol']} | {m.get('close')} | {m.get('chg_pct'):+.1f}% | "
                     f"{'；'.join(m['tags'])} |")
    else:
        L.append("（今日无指标异动）")

    macro = brief.get("macro") or []
    if macro:
        L += ["", "**宏观日历（美国 ★≥3，金十）：**", "",
              "| 时间 | 星级 | 事件 | 实际 | 预期 | 前值 | 影响 |",
              "|---|---|---|---|---|---|---|"]
        for m in macro[:10]:
            act = m.get("actual") if not m.get("pending") else "待公布"
            L.append(f"| {m['time'][5:16]} | {'★'*m['star']} | {m['title'][:28]} | "
                     f"{act if act not in (None, '', 'None') else '—'} | "
                     f"{m.get('consensus') or '—'} | {m.get('previous') or '—'} | {m.get('affect') or '—'} |")
        _pending = [m["title"] for m in macro if m.get("pending")]
        if _pending:
            L += ["", "待公布：" + "；".join(t[:24] for t in _pending[:3])]

    events = brief.get("events") or []
    if events:
        L += ["", "**事件提醒（来自 scan 事件闸门）：**", ""]
        for e in events[:10]:
            mark = "🚫禁止新开" if e.get("block_new") else ("📰新闻密集" if e.get("burst") else "⚠️关注")
            # 每条 reasons 去重并截短；最多 3 条，避免行太长
            seen = []
            for r in e["reasons"]:
                r = r.split(" → ")[0][:60]
                r = r.replace("新闻密集：新闻密集：", "新闻密集：")
                if r not in seen:
                    seen.append(r)
            label = "📰密集" if e.get("burst") else ("🚫禁止新开" if e.get("block_new") else "⚠️关注")
            L.append(f"- **{e['symbol']}** {label}：" + "；".join(seen[:3]))

    news = brief.get("news") or []
    if news:
        L += ["", "| 时间 | 新闻（摘要） | 方向 | 影响标的 |", "|---|---|---|---|"]
        for n in news[:10]:
            t = str(n.get("time") or "")[5:16].replace("T", " ")
            L.append(f"| {t} | {n['title']} | {n['direction']} | {', '.join(n['symbols'])} |")
    elif brief.get("news_available"):
        L += ["", "（近 24h 无与观察池直接相关的新闻）"]
    else:
        L += ["", "（新闻源不可用，仅列指标异动）"]
    return "\n".join(L)


def collect_events(rows: list[dict]) -> list[dict]:
    """把 scan 已算好的 event_reasons 收成「事件提醒」（新闻密集 / 指数事件 / 财报临近）。

    2027-01-01 新增：这批信息在 scan 里已经算好（events.check），但 daily_brief 之前没用。
    """
    out = []
    for r in rows or []:
        if r.get("error"):
            continue
        reasons = r.get("event_reasons") or []
        if not reasons:
            continue
        out.append({"symbol": r.get("symbol"),
                    "burst": bool(r.get("event_news_burst")),
                    "block_new": bool(r.get("event_block_new")),
                    "reasons": reasons[:3]})
    return out


def filter_calendar(items: list[dict], now: datetime | None = None,
                    days_back: int = 3, days_ahead: int = 4) -> list[dict]:
    """纯函数：从金十 calendar 条目筛「美国 ★≥3、窗口内、非库存/拍卖」事件（可离线测试）。

    时间基准：金十 pub_time 是北京时间（naive 字符串），now 统一取 Asia/Shanghai 的 naive 时间，
    避免在 UTC 机器上把「今天」算错（2027-01-02 修）。
    """
    if now is None:
        now = datetime.now(ZoneInfo("Asia/Shanghai")).replace(tzinfo=None)
    lo = now - timedelta(days=days_back)
    hi = now + timedelta(days=days_ahead)
    out = []
    for it in items or []:
        t = str(it.get("title") or "")
        if not t.startswith("美国"):
            continue
        star = int(it.get("star") or 0)
        if star < 3:
            continue
        pt = str(it.get("pub_time") or "")
        try:
            dt = datetime.strptime(pt[:16], "%Y-%m-%d %H:%M")
        except ValueError:
            continue
        if dt < lo or dt > hi:
            continue
        out.append({
            "time": pt, "star": star, "title": t,
            "actual": it.get("actual"), "consensus": it.get("consensus"),
            "previous": it.get("previous"), "affect": it.get("affect_txt"),
            "pending": it.get("actual") in (None, "", "None"),
        })
    # 只保留「对股市定价有意义」的类别：通胀/就业/央行/GDP/PMI/消费/零售；
    # 去掉 EIA/API 库存、钻井、国债拍卖这类（噪音，占行数）
    noise = re.compile(r"EIA|API|库存|钻井|拍卖|得标|投标|外国央行持有")
    keep = [x for x in out if not noise.search(x["title"])]
    keep.sort(key=lambda x: x["time"])
    return keep[:12]


def macro_calendar(days_back: int = 3, days_ahead: int = 4) -> list[dict]:
    """金十财经日历里的「美国 ★≥3」宏观事件（已公布 + 待公布）。

    2027-01-01 新增：日报需要「今天有没有 CPI/FOMC/非农」这类大盘级事件时间线；
    数据源：jin10_client.list_calendar()（本周，含过去与未来）。
    """
    try:
        import jin10_client as j10
        items = j10.list_calendar()
    except Exception:
        return []
    return filter_calendar(items, days_back=days_back, days_ahead=days_ahead)


def build(hours: int = 24, with_news: bool = True) -> dict:
    names = _load_watchlist_names()
    rows, prev = [], {}
    try:
        snap = json.loads(SCAN_LATEST.read_text(encoding="utf-8"))
        rows = snap.get("rows") or []
    except Exception:
        rows = []
    prev = prev_snapshot(SIGNALS_LOG)
    moves = detect_moves(rows, prev_rows=prev)
    events = collect_events(rows)
    macro = macro_calendar()
    raw_news = news_items(hours=hours) if with_news else None
    news = map_news(raw_news, names) if raw_news else []
    return {"moves": moves, "events": events, "macro": macro, "news": news,
            "n_rows": len(rows),
            "news_available": raw_news is not None,
            "as_of": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")}


def main() -> int:
    ap = argparse.ArgumentParser(description="今日重要变化（指标异动 + 新闻 + 影响标的）")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--hours", type=int, default=24)
    ap.add_argument("--no-news", action="store_true")
    a = ap.parse_args()
    b = build(hours=a.hours, with_news=not a.no_news)
    if a.json:
        print(json.dumps(b, ensure_ascii=False, indent=2, default=str))
    else:
        print(render(b))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
