#!/usr/bin/env python3
"""短线扫描（持有 1–5 个交易日）：超跌反弹 / 突破延续 / 跳空统计

和 scan.py（波段/中线）的区别：
  - 止损用 1.5×ATR（波段是 2×ATR），时间止损 3–5 个交易日
  - 不被「趋势向下」一票否决（short_route 只否决 CRISIS），但下跌趋势里仓位乘数 0.5
  - 输出是「条件命中 + 参考价位」，结论由模型按 references/short-term-playbook.md 写

用法：
    python3 short_scan.py --watchlist ai_semis
    python3 short_scan.py --symbols NVDA.US AMD.US
    python3 short_scan.py --watchlist all --backtest     # 附 4 年历史命中统计
    python3 short_scan.py --watchlist all --json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# --- 跨 skill 路径引导（勿删）---
_sys = sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _bootstrap as _bs
_bs.ensure_paths("workflow", _Path(__file__).resolve().parent.parent)
# --- end ---

import pandas as pd

import scan
import regime as rg
from data_adapter import DataError, completed_bars, get_provider
from strategies import short_term as st

BASE = _Path(__file__).resolve().parent.parent


def analyze(provider, symbol: str, with_backtest: bool = False) -> dict:
    df = completed_bars(provider.kline(symbol, "day", 500))
    r = st.latest(df)
    out = {
        "symbol": symbol,
        "close": r["close"],
        "atr_pct": r["atr_pct"],
        "rsi2": r["pullback"]["rsi2"],
        "pullback_hit": r["pullback"]["hit"],
        "pullback_score": r["pullback"]["score"],
        "breakout_hit": r["breakout"]["hit"],
        "breakout_score": r["breakout"]["score"],
        "levels": r["levels"],
        "gap": st_gap(df),
    }
    if with_backtest:
        out["backtest"] = st.evaluate(df)
    return out


def st_gap(df) -> dict:
    import indicators as ind
    return ind.gap_stats(df.tail(253))


def main():
    ap = argparse.ArgumentParser(description="短线扫描（1–5 日）")
    ap.add_argument("--symbols", nargs="*", default=None)
    ap.add_argument("--watchlist", default="all",
                    help="watchlist 分组名，或 all；与 --symbols 二选一")
    ap.add_argument("--market", default="US", choices=["US", "CN", "HK"])
    ap.add_argument("--backtest", action="store_true", help="附历史命中统计（较慢）")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    p = get_provider()
    if args.symbols:
        symbols = args.symbols
    else:
        symbols, _ = scan.load_watchlist(args.watchlist)
        if not symbols:
            symbols = scan.load_universe("core")

    mkt = scan.market_context(p, args.market)
    route = rg.short_route(mkt["regime"])

    rows = []
    for s in symbols:
        try:
            rows.append(analyze(p, s, args.backtest))
        except DataError as e:
            rows.append({"symbol": s, "error": str(e)[:80]})

    if args.json:
        print(json.dumps({"market": mkt, "short_route": route, "rows": rows},
                         ensure_ascii=False, indent=2, default=str))
        return

    print(f"[市况] {mkt['regime']} (置信度 {mkt['confidence']})")
    print(f"[短线路由] allowed={route['allowed']} 方向={route['bias']} "
          f"仓位乘数={route['size_mult']} —— {route['note']}")

    hdr = (f"{'symbol':9s} {'close':>8s} {'rsi2':>5s} {'atr%':>5s} "
           f"{'p_score':>7s} {'b_score':>7s} {'hit':>4s} {'stop':>8s} {'1R':>8s} {'2R':>8s}")
    print("\n" + hdr)
    for r in rows:
        if r.get("error"):
            print(f"{r['symbol']:9s} ERROR {r['error']}")
            continue
        lv = r["levels"]
        hit = ("P" if r["pullback_hit"] else "-") + ("B" if r["breakout_hit"] else "-")
        print(f"{r['symbol']:9s} {r['close']:>8.2f} {str(r['rsi2']):>5s} {str(r['atr_pct']):>5s} "
              f"{r['pullback_score']:>7d} {r['breakout_score']:>7d} {hit:>4s} "
              f"{str(lv.get('stop')):>8s} {str(lv.get('target_1r')):>8s} {str(lv.get('target_2r')):>8s}")

    print("\n[跳空统计] 最近 252 个交易日（回补 = 跳空后 3 日内回到前收）")
    for r in rows:
        if r.get("error"):
            continue
        g = r["gap"]
        if not g or not g.get("n"):
            continue
        print(f"  {r['symbol']:9s} 跳空+ {g['gap_up_n']:>3d} 次 回补率 {g['gap_up_fill_rate']} | "
              f"跳空- {g['gap_down_n']:>3d} 次 回补率 {g['gap_down_fill_rate']} | "
              f"平均跳空幅度 {g['mean_abs_gap_pct']}%")

    if args.backtest:
        print("\n[历史命中统计] 信号日收盘命中 → 次日开盘入场；5 日持有；止损 1.5ATR；扣 2×10bp")
        for r in rows:
            if r.get("error"):
                continue
            b = r["backtest"]
            for name in ("pullback", "breakout"):
                e = b.get(name, {})
                if not e or not e.get("n"):
                    continue
                print(f"  {r['symbol']:9s} {name:9s} n={e['n']:>3d} 胜率 {e['win_rate']:>5.1f}% "
                      f"平均 {e['avg_ret']:>6.2f}% 中位 {e['median_ret']:>6.2f}% 最差 {e['worst']:>6.2f}% "
                      f"止损率 {e['stop_rate']:>5.1f}%")
        print("  注：n<20 的统计只作观察，不足以当规律（见 references/analogy-method.md）")

    print("\n[数据边界] 短线只用日线（收盘裁定）+ 1.5ATR 止损；未含盘口/分钟级逐笔；"
          "无法核实的事件类新闻请人工复核标题原文。")
    print("不构成投资建议。")


if __name__ == "__main__":
    main()
