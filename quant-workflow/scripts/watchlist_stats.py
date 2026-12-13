#!/usr/bin/env python3
"""观察池历史特征统计

对 config/watchlist.json 里的标的做一次性历史体检：
- 多周期涨跌（5/20/60/120/250 日）
- 年化波动率、最大回撤
- 与 QQQ 及 NVDA 的相关系数
- 当前 regime、ADX、距均线偏离

用途：沉淀「这些标的各自长什么样」的经验，作为趋势判断的基线。
不是预测，是建立参照系——知道当前波动算正常还是异常。

用法：
    python3 watchlist_stats.py                    # 全部
    python3 watchlist_stats.py --group ai_semis   # 只跑一组
    python3 watchlist_stats.py --json             # 机器可读
    python3 watchlist_stats.py > stats.md         # 存成报告
"""

from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

# --- 跨 skill 路径引导 ---
_sys = sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _bootstrap as _bs
_bs.ensure_paths("workflow", _Path(__file__).resolve().parent.parent)
# --- end ---

import numpy as np
import pandas as pd

import indicators as ind
import regime as rg
from data_adapter import DataError, completed_bars, get_provider

BASE = _Path(__file__).resolve().parent.parent
CFG = BASE / "config" / "watchlist.json"

BENCH = "QQQ.US"
PEER = "NVDA.US"


def load_watchlist(group: str = "all") -> dict[str, str]:
    """返回 {symbol: 中文名}"""
    cfg = json.loads(CFG.read_text(encoding="utf-8"))
    out: dict[str, str] = {}
    for gname, g in (cfg.get("groups") or {}).items():
        if group != "all" and gname != group:
            continue
        for sym, cn in (g.get("symbols") or {}).items():
            out[sym] = cn
    return out


def _ret(close: pd.Series, n: int) -> float | None:
    if len(close) <= n:
        return None
    return round((close.iloc[-1] / close.iloc[-1 - n] - 1) * 100, 1)


def _max_dd(close: pd.Series, window: int = 250) -> float | None:
    s = close.tail(window)
    if len(s) < 20:
        return None
    peak = s.cummax()
    return round(float((s / peak - 1).min() * 100), 1)


def _ann_vol(close: pd.Series, window: int = 250) -> float | None:
    r = close.tail(window).pct_change().dropna()
    if len(r) < 20:
        return None
    return round(float(r.std() * np.sqrt(252) * 100), 1)


def analyze_one(provider, symbol: str, bench_close: pd.Series | None,
                peer_close: pd.Series | None) -> dict:
    try:
        df = completed_bars(provider.kline(symbol, "day", 300))
    except DataError as e:
        return {"symbol": symbol, "error": str(e)[:80]}
    if len(df) < 60:
        return {"symbol": symbol, "error": "K线不足"}

    e = ind.enrich(df)
    close = e["close"]
    c = float(close.iloc[-1])
    r = rg.detect(df)

    def g(col):
        v = e[col].iloc[-1]
        return float(v) if pd.notna(v) else None

    out = {
        "symbol": symbol,
        "close": round(c, 2),
        "regime": r["regime"],
        "adx": round(g("adx"), 1) if g("adx") is not None else None,
        "rsi": round(g("rsi14"), 1) if g("rsi14") is not None else None,
        "ma20_dev": round((c / g("ma20") - 1) * 100, 1) if g("ma20") else None,
        "ma50_dev": round((c / g("ma50") - 1) * 100, 1) if g("ma50") else None,
        "r5": _ret(close, 5), "r20": _ret(close, 20),
        "r60": _ret(close, 60), "r120": _ret(close, 120),
        "r250": _ret(close, 250),
        "ann_vol": _ann_vol(close),
        "max_dd": _max_dd(close),
    }

    def corr_with(other):
        if other is None:
            return None
        a, b = close.pct_change().dropna(), other.pct_change().dropna()
        j = pd.concat([a, b], axis=1, join="inner").dropna()
        if len(j) < 60:
            return None
        return round(float(j.iloc[:, 0].corr(j.iloc[:, 1])), 2)

    out["corr_qqq"] = corr_with(bench_close)
    out["corr_nvda"] = None if symbol == PEER else corr_with(peer_close)
    return out


def _fmt(v, width: int = 6, suffix: str = "") -> str:
    if v is None:
        return "—".rjust(width)
    return f"{v:>{width - len(suffix)}}{suffix}"


def main():
    ap = argparse.ArgumentParser(description="观察池历史特征统计")
    ap.add_argument("--group", default="all")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args()

    wl = load_watchlist(a.group)
    if not wl:
        print(f"未找到分组: {a.group}", file=sys.stderr)
        return 2

    p = get_provider()

    def _close(sym):
        try:
            return completed_bars(p.kline(sym, "day", 300))["close"]
        except Exception:
            return None

    with ThreadPoolExecutor(max_workers=3) as ex:
        fb, fp = ex.submit(_close, BENCH), ex.submit(_close, PEER)
        bench_close, peer_close = fb.result(), fp.result()

    print(f"[统计] {len(wl)} 个标的（基准 {BENCH}，同业 {PEER}）…", flush=True)

    rows = []
    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        futs = {ex.submit(analyze_one, p, s, bench_close, peer_close): s for s in wl}
        for f in futs:
            try:
                rows.append(f.result())
            except Exception as ex2:
                rows.append({"symbol": futs[f], "error": str(ex2)[:80]})

    order = {s: i for i, s in enumerate(wl)}
    rows.sort(key=lambda r: order.get(r.get("symbol"), 999))

    if a.json:
        print(json.dumps({"bench": BENCH, "rows": rows}, ensure_ascii=False, indent=2))
        return 0

    hdr = (f"{'标的':<10}{'名称':<8}{'收盘':>10}{'regime':>12}{'ADX':>6}{'RSI':>6}"
           f"{'距MA20':>9}{'距MA50':>9}{'5日':>8}{'20日':>8}{'60日':>8}{'250日':>9}"
           f"{'年化波动':>10}{'最大回撤':>10}")
    print("\n" + hdr)
    print("-" * len(hdr))
    for r in rows:
        nm = wl.get(r["symbol"], "")
        if r.get("error"):
            print(f"{r['symbol']:<10}{nm:<8}  ❌ {r['error']}")
            continue
        print(f"{r['symbol']:<10}{nm:<8}{r['close']:>10.2f}{r['regime']:>12}"
              f"{_fmt(r['adx'])}{_fmt(r['rsi'])}"
              f"{_fmt(r['ma20_dev'], 9)}{_fmt(r['ma50_dev'], 9)}"
              f"{_fmt(r['r5'], 8)}{_fmt(r['r20'], 8)}{_fmt(r['r60'], 8)}{_fmt(r['r250'], 9)}"
              f"{_fmt(r['ann_vol'], 10)}{_fmt(r['max_dd'], 10)}")

    print(f"\n{'相关性（日收益，近 250 日）':<34}{'vs QQQ':>10}{'vs NVDA':>10}")
    print("-" * 54)
    for r in rows:
        if r.get("error"):
            continue
        cq = f"{r['corr_qqq']:.2f}" if r.get("corr_qqq") is not None else "—"
        cn = f"{r['corr_nvda']:.2f}" if r.get("corr_nvda") is not None else "—"
        print(f"  {wl.get(r['symbol'], ''):<8}{r['symbol']:<18}{cq:>10}{cn:>10}")

    print(f"\n{'分组':<16}{'平均60日':>12}{'平均年化波动':>14}{'平均回撤':>12}")
    print("-" * 54)
    cfg = json.loads(CFG.read_text(encoding="utf-8"))
    for gname, g in (cfg.get("groups") or {}).items():
        if a.group != "all" and gname != a.group:
            continue
        syms = set((g.get("symbols") or {}).keys())
        sub = [r for r in rows if r.get("symbol") in syms and not r.get("error")]
        if not sub:
            continue

        def avg(key):
            vs = [r[key] for r in sub if r.get(key) is not None]
            return sum(vs) / len(vs) if vs else None

        print(f"  {g.get('label', gname):<14}"
              f"{_fmt(avg('r60'), 12, '%')}{_fmt(avg('ann_vol'), 14, '%')}"
              f"{_fmt(avg('max_dd'), 12, '%')}")

    print("\n提示：这些标的在 AI 主题下高度相关，不可当作独立标的分散化。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
