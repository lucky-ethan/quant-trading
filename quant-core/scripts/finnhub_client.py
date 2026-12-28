#!/usr/bin/env python3
"""Finnhub 客户端（免费 API，仅美股）—— 分析师预期 / 内部人 / 财报 surprise / 公司概况

**职责边界**：取数 + 确定性整理，不做判断。判断交给模型（写进报告「预期与筹码」段）。

和 MCP 的关系
-------------
WorkBuddy 里的 `finnhub` MCP（@cyanheads/finnhub-mcp-server）给**对话中**的模型用；
本脚本直连 Finnhub REST，给 **scan.py / expectation.py 等脚本链路**用，两者读同一把 key。

Key 来源（不落仓库，均未设置时抛 FinnhubError）：
  1) 环境变量 FINNHUB_API_KEY
  2) 本机 WorkBuddy 配置 ~/.workbuddy/mcp.json → mcpServers.finnhub.env.FINNHUB_API_KEY

免费档边界（必须写进报告的数据边界）
------------------------------------
- 仅美股（.US）；国际代码（.HK / .SH / .TO 等）直接拒绝
- 60 次/分钟；429 时自动退避重试 1 次
- 分析师评级 `/stock/recommendation`：按月快照（滞后确认，不是实时观点）
- 内部人 `/stock/insider-transactions`：Form 4/5 逐笔（有申报滞后；含授予/行权/缴税等机械交易）
- 内部人情绪 `/stock/insider-sentiment`：月度 MSPR（-100~100），可能缺月
- 财报 `/stock/earnings`：**会计口径 Finnhub 未声明**（通常非 GAAP）；免费档只有 4 个季度
- 公司概况 `/stock/profile2` + `/stock/metric` + `/stock/peers`；`metric` 字段量大且偶有缺失

用法：
    python3 finnhub_client.py check                 # key / 连通性（只报状态，不打印 key）
    python3 finnhub_client.py quote NVDA
    python3 finnhub_client.py rec NVDA --limit 6    # 分析师评级按月
    python3 finnhub_client.py insider NVDA --days 90   # 内部人交易 + 月度情绪
    python3 finnhub_client.py earnings NVDA
    python3 finnhub_client.py company NVDA
    ... 任意命令加 --json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, timedelta
from pathlib import Path

BASE_URL = "https://finnhub.io/api/v1"
_MCP_JSON = "~/.workbuddy/mcp.json"

# 内部人交易代码（SEC Form 4 transactionCode）→ 含义（只做分类，不做判断）
INSIDER_CODES = {
    "P": "公开市场买入",
    "S": "公开市场卖出",
    "A": "授予/奖励",
    "M": "期权行权",
    "F": "缴税（代扣股份）",
    "G": "赠与",
    "C": "可转换证券转换",
    "D": "处置",
    "I": "继承/遗赠",
    "J": "其他",
    "W": "遗嘱/信托",
    "H": "注销",
    "E": "到期",
}


class FinnhubError(RuntimeError):
    """Finnhub 调用失败（未配置 key / 标的非美股 / 限流 / 接口不可用）。"""


# ---------------------------------------------------------------- 配置 / HTTP

def _key() -> str:
    env = (os.environ.get("FINNHUB_API_KEY") or "").strip()
    if env:
        return env
    try:
        p = Path(_MCP_JSON).expanduser()
        if p.exists():
            d = json.loads(p.read_text(encoding="utf-8"))
            srv = (d.get("mcpServers") or {}).get("finnhub") or {}
            k = str((srv.get("env") or {}).get("FINNHUB_API_KEY") or "").strip()
            if k:
                return k
    except Exception:  # noqa: BLE001
        pass
    raise FinnhubError(
        "未配置 FINNHUB_API_KEY：在 ~/.workbuddy/mcp.json 的 mcpServers.finnhub.env 里填，"
        "或 export FINNHUB_API_KEY=...")


def _norm_symbol(symbol: str) -> str:
    """NVDA.US → NVDA；拒绝非美股后缀。"""
    s = (symbol or "").strip().upper()
    if "." in s:
        code, suf = s.rsplit(".", 1)
        if suf != "US":
            raise FinnhubError(f"Finnhub 免费档仅支持美股，不支持 {symbol}（后缀 .{suf}）")
        s = code
    if not s or not all(ch.isalnum() or ch in ".-" for ch in s):
        raise FinnhubError(f"非法代码：{symbol!r}")
    return s


def _get(path: str, params: dict | None = None, timeout: int = 20, retries: int = 1):
    """GET {BASE_URL}{path}?…&token=…；401/403/429 给明确错误，其它瞬时错误重试一次。"""
    token = _key()
    q = dict(params or {})
    q["token"] = token
    url = f"{BASE_URL}{path}?{urllib.parse.urlencode(q)}"
    last: Exception | None = None
    for i in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers={"Accept": "application/json",
                                                       "User-Agent": "quant-research/1.0"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read().decode("utf-8", "replace")
            # 错误信息里不能带 token。url 已在 query string 里，这里只回 path
            return json.loads(raw)
        except urllib.error.HTTPError as e:
            body = ""
            try:
                body = e.read().decode("utf-8", "replace")[:200]
            except Exception:  # noqa: BLE001
                pass
            if e.code == 401:
                raise FinnhubError("401：FINNHUB_API_KEY 无效或已失效") from None
            if e.code == 403:
                if "not_us_or_paid" in body or "premium" in body.lower():
                    raise FinnhubError(f"403：标的非美股或该接口不在免费档（{path}）") from None
                raise FinnhubError(f"403：无权限访问 {path}") from None
            if e.code == 429:
                if i < retries:
                    time.sleep(1.2)
                    continue
                raise FinnhubError("429：超出免费档限流（60 次/分钟），稍后再试") from None
            last = e
            if i < retries:
                time.sleep(0.5)
        except FinnhubError:
            raise
        except Exception as e:  # noqa: BLE001
            last = e
            if i < retries:
                time.sleep(0.5)
    raise FinnhubError(f"请求失败 {path}：{type(last).__name__}: {str(last)[:120]}")


# ---------------------------------------------------------------- API

def quote(symbol: str) -> dict:
    """实时/最近报价：c=现价 d=涨跌 dp=涨跌% h/l/o=高/低/开 pc=前收 t=时间(epoch s)。"""
    s = _norm_symbol(symbol)
    d = _get("/quote", {"symbol": s})
    if not d or d.get("c") in (None, 0):
        raise FinnhubError(f"无报价数据：{s}")
    return {
        "symbol": s, "price": d.get("c"), "change": d.get("d"), "pct": d.get("dp"),
        "high": d.get("h"), "low": d.get("l"), "open": d.get("o"),
        "prev_close": d.get("pc"), "ts": d.get("t"),
    }


def recommendations(symbol: str, limit: int = 12) -> list[dict]:
    """分析师评级按月快照（最新在前）：strong_buy / buy / hold / sell / strong_sell 家数。"""
    s = _norm_symbol(symbol)
    rows = _get("/stock/recommendation", {"symbol": s}) or []
    out = [{
        "period": str(r.get("period") or ""),
        "strong_buy": int(r.get("strongBuy") or 0),
        "buy": int(r.get("buy") or 0),
        "hold": int(r.get("hold") or 0),
        "sell": int(r.get("sell") or 0),
        "strong_sell": int(r.get("strongSell") or 0),
    } for r in rows]
    out.sort(key=lambda r: r["period"], reverse=True)
    return out[:limit] if limit else out


def insider_transactions(symbol: str, days: int = 90, limit: int = 200) -> list[dict]:
    """内部人 Form 4/5 逐笔交易（默认近 90 天，按交易日期倒序）。"""
    s = _norm_symbol(symbol)
    to = date.today()
    frm = to - timedelta(days=days)
    d = _get("/stock/insider-transactions",
             {"symbol": s, "from": frm.isoformat(), "to": to.isoformat()}) or {}
    rows = []
    for r in (d.get("data") or []):
        try:
            ch = int(r.get("change") or 0)
        except (TypeError, ValueError):
            ch = 0
        price = r.get("transactionPrice")
        try:
            price = float(price) if price not in (None, "") else 0.0
        except (TypeError, ValueError):
            price = 0.0
        rows.append({
            "name": str(r.get("name") or ""),
            "code": str(r.get("transactionCode") or "").upper(),
            "code_meaning": INSIDER_CODES.get(str(r.get("transactionCode") or "").upper(), ""),
            "change": ch,                # 正=增持/获得，负=减持/处置
            "share": r.get("share"),
            "price": price,              # 0 = 未披露
            "trade_date": str(r.get("transactionDate") or ""),
            "filing_date": str(r.get("filingDate") or ""),
            "is_derivative": bool(r.get("isDerivative")),
        })
    rows.sort(key=lambda x: (x["trade_date"], x["filing_date"]), reverse=True)
    return rows[:limit] if limit else rows


def insider_sentiment(symbol: str, months: int = 12) -> list[dict]:
    """月度内部人情绪（MSPR -100~100；change=净增持股数），按年月升序；缺月不补 0。"""
    s = _norm_symbol(symbol)
    to = date.today()
    frm = (to.replace(day=1) - timedelta(days=31 * months)).replace(day=1)
    d = _get("/stock/insider-sentiment",
             {"symbol": s, "from": frm.isoformat(), "to": to.isoformat()}) or {}
    rows = []
    for r in (d.get("data") or []):
        try:
            rows.append({
                "year": int(r.get("year") or 0), "month": int(r.get("month") or 0),
                "change": int(r.get("change") or 0),
                "mspr": float(r.get("mspr") or 0),
            })
        except (TypeError, ValueError):
            continue
    rows.sort(key=lambda x: (x["year"], x["month"]))
    return rows


def earnings(symbol: str) -> list[dict]:
    """财报 actual vs estimate（免费档约 4 个季度，最新在前）。surprisePercent 为百分数。"""
    s = _norm_symbol(symbol)
    rows = _get("/stock/earnings", {"symbol": s}) or []
    out = []
    for r in rows:
        def _f(v):
            try:
                return float(v) if v not in (None, "") else None
            except (TypeError, ValueError):
                return None
        out.append({
            "period": str(r.get("period") or ""),
            "year": r.get("year"), "quarter": r.get("quarter"),
            "actual": _f(r.get("actual")), "estimate": _f(r.get("estimate")),
            "surprise": _f(r.get("surprise")), "surprise_pct": _f(r.get("surprisePercent")),
        })
    out.sort(key=lambda x: x["period"], reverse=True)
    return out


def company(symbol: str) -> dict:
    """公司概况：profile2 + 关键 metric + 同业（subIndustry）。"""
    s = _norm_symbol(symbol)
    prof = _get("/stock/profile2", {"symbol": s}) or {}
    m = (_get("/stock/metric", {"symbol": s, "metric": "all"}) or {}).get("metric") or {}
    try:
        peers = [p for p in (_get("/stock/peers", {"symbol": s}) or []) if p != s]
    except FinnhubError:
        peers = []
    # 去重保序
    seen, uniq = set(), []
    for p in peers:
        if p not in seen:
            seen.add(p)
            uniq.append(p)
    return {
        "symbol": s,
        "name": prof.get("name") or s,
        "industry": prof.get("finnhubIndustry") or "",
        "exchange": prof.get("exchange") or "",
        "country": prof.get("country") or "",
        "ipo": prof.get("ipo") or "",
        "market_cap_musd": prof.get("marketCapitalization"),
        "shares_out_m": prof.get("shareOutstanding"),
        "pe_ttm": m.get("peTTM"),
        "pb": m.get("pb") or m.get("pbAnnual"),
        "eps_ttm": m.get("epsTTM"),
        "high_52w": m.get("52WeekHigh"),
        "low_52w": m.get("52WeekLow"),
        "beta": m.get("beta"),
        "div_yield_pct": m.get("currentDividendYieldTTM") or m.get("dividendYieldIndicatedAnnual"),
        "net_margin_pct": m.get("netProfitMarginTTM"),
        "gross_margin_pct": m.get("grossMarginTTM"),
        "rev_growth_yoy_pct": m.get("revenueGrowthTTMYoy"),
        "roe_pct": m.get("roeTTM"),
        "peers": uniq[:12],
    }


# ---------------------------------------------------------------- 展示

def _fmt(v, nd=2):
    if v is None:
        return "n/a"
    try:
        return f"{float(v):,.{nd}f}"
    except (TypeError, ValueError):
        return str(v)


def format_rec(rows: list[dict], symbol: str = "") -> str:
    if not rows:
        return "（无分析师评级数据）"
    L = [f"📊 {symbol} 分析师评级（按月，新→旧）"]
    for r in rows:
        tot = r["strong_buy"] + r["buy"] + r["hold"] + r["sell"] + r["strong_sell"]
        L.append(f"  {r['period'][:7]}  强买 {r['strong_buy']:>3} / 买 {r['buy']:>3} / 持有 {r['hold']:>3}"
                 f" / 卖 {r['sell']:>3} / 强卖 {r['strong_sell']:>3}  （共 {tot} 家）")
    return "\n".join(L)


def format_insider(rows: list[dict], sent: list[dict], symbol: str = "") -> str:
    L = [f"👤 {symbol} 内部人交易（近 {len(rows)} 笔）"]
    if rows:
        for r in rows[:20]:
            px = f"@ ${r['price']:.2f}" if r["price"] else "@ 价格未披露"
            L.append(f"  [{r['trade_date']}] {r['code'] or '?':<2} {r['name'][:22]:22s} "
                     f"{r['change']:>+10,d} 股 {px}  （{r['code_meaning'] or '未知'}）")
        if len(rows) > 20:
            L.append(f"  … 其余 {len(rows) - 20} 笔见 --json")
    else:
        L.append("  （窗口内无记录）")
    if sent:
        L.append("  月度情绪 MSPR（-100~100）：" + " · ".join(
            f"{s['year']}-{s['month']:02d} {s['mspr']:+.1f}" for s in sent[-6:]))
    return "\n".join(L)


def format_earnings(rows: list[dict], symbol: str = "") -> str:
    if not rows:
        return "（无财报 surprise 数据）"
    L = [f"📈 {symbol} 财报 surprise（Finnhub，会计口径未声明）"]
    for r in rows:
        sp = f"{r['surprise_pct']:+.2f}%" if r["surprise_pct"] is not None else "n/a"
        L.append(f"  {r['period']}  actual {_fmt(r['actual'])} vs est {_fmt(r['estimate'])}"
                 f"  → surprise {sp}")
    return "\n".join(L)


def format_company(c: dict) -> str:
    L = [f"🏢 {c['name']} ({c['symbol']}) · {c['industry']} · {c['exchange']}",
         f"  市值 ${_fmt(c.get('market_cap_musd'), 0)}M ｜ 股本 {_fmt(c.get('shares_out_m'), 0)}M"
         f" ｜ IPO {c.get('ipo') or 'n/a'}",
         f"  PE(TTM) {_fmt(c.get('pe_ttm'), 1)} ｜ PB {_fmt(c.get('pb'), 1)} ｜ EPS(TTM) {_fmt(c.get('eps_ttm'))}"
         f" ｜ Beta {_fmt(c.get('beta'))} ｜ 股息率 {_fmt(c.get('div_yield_pct'))}%",
         f"  52周 {_fmt(c.get('low_52w'))} – {_fmt(c.get('high_52w'))} ｜ 净利率 {_fmt(c.get('net_margin_pct'))}%"
         f" ｜ 毛利率 {_fmt(c.get('gross_margin_pct'))}% ｜ 营收增速 {_fmt(c.get('rev_growth_yoy_pct'))}%"
         f" ｜ ROE {_fmt(c.get('roe_pct'))}%",
         "  同业：" + (", ".join(c.get("peers") or []) or "n/a")]
    return "\n".join(L)


# ---------------------------------------------------------------- CLI

def main() -> int:
    ap = argparse.ArgumentParser(description="Finnhub 客户端（分析师预期 / 内部人 / 财报 surprise / 公司概况）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check", help="key 与连通性检查（不打印 key）")
    p = sub.add_parser("quote"); p.add_argument("symbol")
    p = sub.add_parser("rec"); p.add_argument("symbol"); p.add_argument("--limit", type=int, default=12)
    p = sub.add_parser("insider"); p.add_argument("symbol"); p.add_argument("--days", type=int, default=90)
    p = sub.add_parser("earnings"); p.add_argument("symbol")
    p = sub.add_parser("company"); p.add_argument("symbol")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()

    try:
        if a.cmd == "check":
            _key()
            q = quote("AAPL")
            info = {"key": "已配置", "quote_ok": True,
                    "sample": {"symbol": q["symbol"], "price": q["price"]}}
            print(json.dumps(info, ensure_ascii=False) if a.json
                  else f"✅ Finnhub key 可用（AAPL 报价 ${_fmt(q['price'])}）")
            return 0
        if a.cmd == "quote":
            q = quote(a.symbol)
            if a.json:
                print(json.dumps(q, ensure_ascii=False, indent=2))
            else:
                print(f"{q['symbol']} ${_fmt(q['price'])} {q['pct']:+.2f}%  开 {_fmt(q['open'])} "
                      f"高 {_fmt(q['high'])} 低 {_fmt(q['low'])} 前收 {_fmt(q['prev_close'])}")
            return 0
        if a.cmd == "rec":
            rows = recommendations(a.symbol, a.limit)
            print(json.dumps(rows, ensure_ascii=False, indent=2) if a.json
                  else format_rec(rows, _norm_symbol(a.symbol)))
            return 0
        if a.cmd == "insider":
            tx = insider_transactions(a.symbol, a.days)
            st = insider_sentiment(a.symbol)
            if a.json:
                print(json.dumps({"symbol": _norm_symbol(a.symbol), "transactions": tx,
                                  "sentiment": st}, ensure_ascii=False, indent=2))
            else:
                print(format_insider(tx, st, _norm_symbol(a.symbol)))
            return 0
        if a.cmd == "earnings":
            rows = earnings(a.symbol)
            print(json.dumps(rows, ensure_ascii=False, indent=2) if a.json
                  else format_earnings(rows, _norm_symbol(a.symbol)))
            return 0
        if a.cmd == "company":
            c = company(a.symbol)
            print(json.dumps(c, ensure_ascii=False, indent=2) if a.json else format_company(c))
            return 0
        return 2
    except FinnhubError as e:
        print(f"❌ {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
