"""简易回测引擎

特点：
  - 信号在 T 日收盘生成，T+1 开盘成交（避免未来函数）
  - ATR 风险仓位（单笔风险固定为总资金 risk_pct）
  - 计入单边成本 cost_bp
  - 输出 CAGR / 最大回撤 / Sharpe / 胜率 / 盈亏比 / 期望值
"""

from __future__ import annotations


# --- 跨 skill 路径引导（勿删）---
import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _bootstrap as _bs
_bs.ensure_paths("research", _Path(__file__).resolve().parent.parent)
# --- end ---

import numpy as np
import pandas as pd

import indicators as ind


def run(df: pd.DataFrame, signal: pd.Series, capital: float = 100_000,
        risk_pct: float = 0.01, atr_k: float = 2.0, cost_bp: float | None = 5.0,
        max_position_pct: float = 0.95, sizing: str = "risk",
        symbol: str | None = None, market_rules: bool = True) -> dict:
    """sizing:
         "risk" — ATR 风险仓位（单笔亏 risk_pct，仓位随波动变化）
         "full" — 每次开仓用满 max_position_pct 的资金（用于与买入持有同口径比较）

    symbol 传入时自动应用市场规则：
      - cost_bp=None → 按市场自动计算（含佣金/印花税/滑点）
      - 手数取整（A股 100 股、港股每手不一）
    """
    # 市场成本与手数
    auto_cost = cost_bp is None
    lot = 1
    if symbol and market_rules:
        try:
            from markets import lot_size, total_cost_bp
            lot = lot_size(symbol)
            if auto_cost:
                cost_bp = total_cost_bp(symbol)
        except Exception:
            pass
    if cost_bp is None:
        cost_bp = 5.0

    def _round_qty(q: float) -> float:
        if lot <= 1:
            return q
        return float(int(q // lot) * lot)

    d = ind.enrich(df)
    sig = signal.reindex(d.index).fillna(0).astype(int)
    atr_s = d["atr"]

    cash = capital
    shares = 0.0
    entry_px = 0.0
    entry_atr = 0.0
    equity_curve = []
    trades = []
    prev_sig = 0

    for i in range(len(d)):
        ts = d.index[i]
        px_open = float(d["open"].iloc[i])
        px_close = float(d["close"].iloc[i])
        target = int(sig.iloc[i - 1]) if i > 0 else 0   # 用前一日信号，今日开盘执行

        # 平仓
        if prev_sig == 1 and target == 0 and shares > 0:
            proceeds = shares * px_open * (1 - cost_bp / 10_000)
            cash += proceeds
            pnl = (px_open - entry_px) * shares - cost_bp / 10_000 * (entry_px + px_open) * shares / 2
            trades.append({"entry_time": entry_time, "exit_time": ts,
                           "entry": round(entry_px, 2), "exit": round(px_open, 2),
                           "shares": round(shares, 2), "pnl": round(pnl, 2),
                           "ret_pct": round((px_open / entry_px - 1) * 100, 2)})
            shares = 0.0

        # 开仓
        if prev_sig == 0 and target == 1 and shares == 0:
            a = float(atr_s.iloc[i - 1]) if i > 0 and pd.notna(atr_s.iloc[i - 1]) else px_open * 0.02
            stop_dist = max(atr_k * a, px_open * 0.005)
            if sizing == "full":
                qty = cash * max_position_pct / px_open
            else:
                risk_amount = capital * risk_pct
                qty = risk_amount / stop_dist
                qty = min(qty, cash * max_position_pct / px_open)
            qty = _round_qty(qty)
            if qty > 0:
                cost = qty * px_open * cost_bp / 10_000
                cash -= qty * px_open + cost
                shares = qty
                entry_px = px_open
                entry_atr = a
                entry_time = ts

        equity_curve.append(cash + shares * px_close)
        prev_sig = target

    # 期末平仓
    if shares > 0:
        last_px = float(d["close"].iloc[-1])
        cash += shares * last_px * (1 - cost_bp / 10_000)
        trades.append({"entry_time": entry_time, "exit_time": d.index[-1],
                       "entry": round(entry_px, 2), "exit": round(last_px, 2),
                       "shares": round(shares, 2),
                       "pnl": round((last_px - entry_px) * shares, 2),
                       "ret_pct": round((last_px / entry_px - 1) * 100, 2)})
        shares = 0.0
        equity_curve[-1] = cash

    eq = pd.Series(equity_curve, index=d.index)
    return {"metrics": _metrics(eq, trades, capital), "equity": eq, "trades": trades}


def _metrics(eq: pd.Series, trades: list[dict], capital: float) -> dict:
    if len(eq) < 2:
        return {"error": "样本不足"}
    ret = eq.pct_change().dropna()
    total = eq.iloc[-1] / capital - 1
    days = max((eq.index[-1] - eq.index[0]).days, 1)
    cagr = (eq.iloc[-1] / capital) ** (365 / days) - 1 if eq.iloc[-1] > 0 else -1
    dd = (eq / eq.cummax() - 1).min()
    sharpe = float(ret.mean() / ret.std() * np.sqrt(252)) if ret.std() > 0 else 0.0

    pnls = [t["pnl"] for t in trades]
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p <= 0]
    win_rate = len(wins) / len(pnls) if pnls else 0
    gross_win = sum(wins)
    gross_loss = abs(sum(losses))
    pf = gross_win / gross_loss if gross_loss > 0 else float("inf")
    avg_win = np.mean(wins) if wins else 0
    avg_loss = abs(np.mean(losses)) if losses else 0
    expectancy = win_rate * avg_win - (1 - win_rate) * avg_loss

    return {
        "total_return_pct": round(total * 100, 2),
        "cagr_pct": round(cagr * 100, 2),
        "max_drawdown_pct": round(dd * 100, 2),
        "sharpe": round(sharpe, 2),
        "trades": len(pnls),
        "win_rate_pct": round(win_rate * 100, 1),
        "profit_factor": round(pf, 2) if pf != float("inf") else None,
        "avg_win": round(avg_win, 2),
        "avg_loss": round(avg_loss, 2),
        "expectancy_usd": round(expectancy, 2),
        "final_equity": round(float(eq.iloc[-1]), 2),
    }


def buy_hold(df: pd.DataFrame, capital: float = 100_000,
             cost_bp: float = 5.0) -> dict:
    """买入持有基准：首日开盘买入，期末收盘卖出。"""
    d = ind.enrich(df)
    entry = float(d["open"].iloc[0])
    last = float(d["close"].iloc[-1])
    shares = capital * (1 - cost_bp / 10_000) / entry
    eq = shares * d["close"]
    trade = {"entry_time": d.index[0], "exit_time": d.index[-1],
             "entry": round(entry, 2), "exit": round(last, 2),
             "shares": round(shares, 2),
             "pnl": round((last - entry) * shares, 2),
             "ret_pct": round((last / entry - 1) * 100, 2)}
    return {"metrics": _metrics(eq, [trade], capital), "equity": eq, "trades": [trade]}


def compare(strat: dict, bench: dict) -> dict:
    """策略 vs 基准：超额收益、年化 alpha、beta、跟踪误差、信息比。"""
    sm, bm = strat["metrics"], bench["metrics"]
    if "error" in sm or "error" in bm:
        return {"error": "样本不足，无法对比"}

    se, be = strat["equity"], bench["equity"]
    idx = se.index.intersection(be.index)
    rs = se.reindex(idx).pct_change().dropna()
    rb = be.reindex(idx).pct_change().dropna()
    j = rs.index.intersection(rb.index)
    rs, rb = rs.loc[j], rb.loc[j]

    beta = None
    if len(rb) > 2 and np.var(rb, ddof=1) > 0:
        beta = float(np.cov(rs, rb, ddof=1)[0, 1] / np.var(rb, ddof=1))

    diff = rs - rb
    te = float(diff.std() * np.sqrt(252)) if len(diff) > 2 else None
    ir = float(diff.mean() * 252 / te) if te and te > 0 else None

    return {
        "strategy_return_pct": sm["total_return_pct"],
        "benchmark_return_pct": bm["total_return_pct"],
        "excess_return_pct": round(sm["total_return_pct"] - bm["total_return_pct"], 2),
        "strategy_cagr_pct": sm["cagr_pct"],
        "benchmark_cagr_pct": bm["cagr_pct"],
        "alpha_cagr_pct": round(sm["cagr_pct"] - bm["cagr_pct"], 2),
        "beta": round(beta, 2) if beta is not None else None,
        "tracking_error_pct": round(te * 100, 2) if te else None,
        "information_ratio": round(ir, 2) if ir is not None else None,
        "max_drawdown_strategy_pct": sm["max_drawdown_pct"],
        "max_drawdown_benchmark_pct": bm["max_drawdown_pct"],
        "verdict": ("跑赢基准" if sm["total_return_pct"] > bm["total_return_pct"] else "跑输基准"),
    }


def main():
    import argparse
    import json

    from data_adapter import completed_bars, get_provider
    from strategies import trend

    ap = argparse.ArgumentParser()
    ap.add_argument("--symbol", default="QQQ.US")
    ap.add_argument("--strategy", default="trend", choices=["trend"])
    ap.add_argument("--years", type=int, default=5)
    ap.add_argument("--capital", type=float, default=100_000)
    ap.add_argument("--sizing", default="risk", choices=["risk", "full"],
                    help="risk=1%%风险仓位（默认）；full=满仓，用于与买入持有同口径对比")
    args = ap.parse_args()

    p = get_provider()
    # Longbridge 单次 kline 上限约 1000 根（约 4 年日线），超出会报 301607
    count = min(int(args.years * 252) + 50, 1000)
    df = completed_bars(p.kline(args.symbol, "day", count))
    if len(df) < args.years * 252 * 0.8:
        print(f"⚠️ 实际只取到 {len(df)} 根（约 {len(df)/252:.1f} 年），"
              f"受数据接口上限限制", file=__import__("sys").stderr)

    if args.strategy == "trend":
        s = trend.turtle_signals(df)["signal"]
    else:
        raise SystemExit("暂只支持 trend")

    res = run(df, s, capital=args.capital, sizing=args.sizing)
    bench = buy_hold(df, capital=args.capital)
    out = {"symbol": args.symbol, "strategy": args.strategy, "sizing": args.sizing,
           "bars": len(df), "period": [str(df.index[0].date()), str(df.index[-1].date())],
           "metrics": res["metrics"],
           "buy_hold": bench["metrics"],
           "vs_buy_hold": compare(res, bench)}
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
