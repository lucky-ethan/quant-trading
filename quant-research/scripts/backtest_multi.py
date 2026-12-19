"""四战法同口径回测对比

用法：
    python3 backtest_multi.py --symbol QQQ.US --years 4
    python3 backtest_multi.py --mode momentum --universe sector
    python3 backtest_multi.py --symbol QQQ.US --sweep        # 加参数敏感性

输出：控制台对比表 + output/backtest_compare_*.md
"""

from __future__ import annotations


# --- 跨 skill 路径引导（勿删）---
import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _bootstrap as _bs
_bs.ensure_paths("research", _Path(__file__).resolve().parent.parent)
# --- end ---

import argparse
from datetime import datetime
from pathlib import Path

import pandas as pd

import backtest as bt
import backtest_strategies as bs
import indicators as ind
from data_adapter import DataError, completed_bars, get_provider
from strategies import trend
from universe import load_universe

BASE = Path(__file__).resolve().parent.parent
OUT = BASE / "output"


def equal_weight(panel: pd.DataFrame, capital: float, cost_bp: float = 5.0) -> dict:
    """等权买入持有基准（用于动量轮动的公平对照）。"""
    p = panel.ffill().dropna(how="all")
    p = p.dropna(axis=1, thresh=int(len(p) * 0.9))
    if p.empty:
        return {"error": "无有效标的"}
    norm = p / p.iloc[0]
    eq = norm.mean(axis=1) * capital * (1 - cost_bp / 10_000)
    trade = {"entry_time": eq.index[0], "exit_time": eq.index[-1],
             "entry": 1.0, "exit": round(float(eq.iloc[-1] / capital), 4),
             "shares": 1, "pnl": round(float(eq.iloc[-1] - capital), 2),
             "ret_pct": round(float(eq.iloc[-1] / capital - 1) * 100, 2)}
    return {"metrics": bt._metrics(eq, [trade], capital), "equity": eq, "trades": [trade]}


def run_single(provider, symbol: str, years: int, capital: float) -> dict:
    count = min(int(years * 252) + 50, 1000)
    df = completed_bars(provider.kline(symbol, "day", count))
    sig = trend.turtle_signals(df)["signal"]

    results = {
        "海龟(1%风险)": bt.run(df, sig, capital=capital, sizing="risk"),
        "海龟(满仓)": bt.run(df, sig, capital=capital, sizing="full"),
        "网格(ATR)": bs.grid(df, grids=6, spacing_atr=0.5, capital=capital),
        "买入持有": bt.buy_hold(df, capital=capital),
    }

    # SPY 作为市场基准
    try:
        spy = completed_bars(provider.kline("SPY.US", "day", count))
        spy = spy.reindex(df.index).ffill().dropna()
        if len(spy) > 60:
            results["SPY买入持有"] = bt.buy_hold(spy, capital=capital)
    except DataError:
        pass

    # 基准对比（以买入持有为基准）
    bench = results["买入持有"]
    comps = {}
    for k, v in results.items():
        if k == "买入持有" or "error" in v:
            continue
        comps[k] = bt.compare(v, bench)

    return {"symbol": symbol, "period": [str(df.index[0].date()), str(df.index[-1].date())],
            "bars": len(df), "results": results, "compare": comps}


def run_momentum(provider, universe: str, capital: float, lookback: int = 20,
                 top_n: int = 3, rebalance_days: int = 21) -> dict:
    closes = {}
    for s in load_universe(universe):
        try:
            closes[s] = completed_bars(provider.kline(s, "day", 1000))["close"]
        except DataError:
            continue
    panel = pd.DataFrame(closes).dropna(how="all")
    if panel.empty:
        return {"error": "无可用标的"}

    rot = bs.rotation(panel, lookback=lookback, top_n=top_n,
                      rebalance_days=rebalance_days, capital=capital)
    ew = equal_weight(panel, capital)
    results = {"动量轮动": rot, "等权买入持有": ew}
    comps = {"动量轮动": bt.compare(rot, ew)} if "error" not in rot and "error" not in ew else {}

    return {"universe": universe, "symbols": len(closes),
            "period": [str(panel.index[0].date()), str(panel.index[-1].date())],
            "results": results, "compare": comps}


def sweep_turtle(provider, symbol: str, years: int, capital: float) -> pd.DataFrame:
    """海龟参数敏感性：entry × exit 组合。"""
    count = min(int(years * 252) + 50, 1000)
    df = completed_bars(provider.kline(symbol, "day", count))
    bench = bt.buy_hold(df, capital=capital)
    rows = []
    for entry in (20, 40, 55):
        for exit_n in (10, 20):
            if exit_n >= entry:
                continue
            sig = trend.turtle_signals(df, entry=entry, exit_n=exit_n)["signal"]
            r = bt.run(df, sig, capital=capital, sizing="full")
            m = r["metrics"]
            c = bt.compare(r, bench)
            rows.append({
                "参数": f"{entry}/{exit_n}",
                "总收益%": m["total_return_pct"],
                "年化%": m["cagr_pct"],
                "回撤%": m["max_drawdown_pct"],
                "交易数": m["trades"],
                "超额%": c["excess_return_pct"],
                "beta": c["beta"],
            })
    return pd.DataFrame(rows)


def _md_table(df: pd.DataFrame) -> str:
    """轻量 Markdown 表格（避免依赖 tabulate）。"""
    if df is None or df.empty:
        return "（无数据）"
    cols = list(df.columns)
    lines = ["| " + " | ".join(map(str, cols)) + " |",
             "|" + "|".join(["---"] * len(cols)) + "|"]
    for _, r in df.iterrows():
        cells = []
        for c in cols:
            v = r[c]
            cells.append("" if pd.isna(v) else str(v))
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def to_markdown(title: str, main: pd.DataFrame, comps: dict, extra: pd.DataFrame | None = None) -> str:
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    lines = [f"# {title}", "", f"> 生成：{now}｜数据源 Longbridge｜成本 5bp 单边", "", "## 战法对比", "",
             _md_table(main), ""]
    if comps:
        lines += ["## 相对基准（买入持有）", "", "| 策略 | 超额% | 年化alpha% | beta | 信息比 | 结论 |",
                  "|---|---|---|---|---|---|"]
        for k, v in comps.items():
            if "error" in v:
                lines.append(f"| {k} | — | — | — | — | {v['error']} |")
                continue
            lines.append(f"| {k} | {v['excess_return_pct']} | {v['alpha_cagr_pct']} | "
                         f"{v['beta']} | {v['information_ratio']} | {v['verdict']} |")
        lines.append("")
    if extra is not None and not extra.empty:
        lines += ["## 参数敏感性（海龟，满仓口径）", "", _md_table(extra), ""]
    lines += ["> 回测不代表未来收益；样本期与参数选择会影响结论，请结合 walk-forward 验证。", ""]
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbol", default="QQQ.US")
    ap.add_argument("--mode", default="single", choices=["single", "momentum"])
    ap.add_argument("--universe", default="sector", choices=["core", "sector", "defensive"])
    ap.add_argument("--years", type=int, default=4)
    ap.add_argument("--capital", type=float, default=100_000)
    ap.add_argument("--sweep", action="store_true", help="附海龟参数敏感性")
    args = ap.parse_args()

    p = get_provider()

    if args.mode == "momentum":
        data = run_momentum(p, args.universe, args.capital)
        if "error" in data:
            raise SystemExit(data["error"])
        title = f"动量轮动回测 · {args.universe} · {data['period'][0]} ~ {data['period'][1]}"
        main_df = bs.compare_all(data["results"], args.capital)
        extra = None
    else:
        data = run_single(p, args.symbol, args.years, args.capital)
        title = f"{args.symbol} 战法对比 · {data['period'][0]} ~ {data['period'][1]}（{data['bars']} 根）"
        main_df = bs.compare_all(data["results"], args.capital)
        extra = sweep_turtle(p, args.symbol, args.years, args.capital) if args.sweep else None

    print("\n" + main_df.to_string(index=False) + "\n")

    if data.get("compare"):
        print("相对基准：")
        for k, v in data["compare"].items():
            if "error" in v:
                print(f"  {k}: {v['error']}")
                continue
            print(f"  {k}: 超额 {v['excess_return_pct']:+.2f}% | alpha {v['alpha_cagr_pct']:+.2f}%"
                  f" | beta {v['beta']} | IR {v['information_ratio']}")

    if extra is not None and not extra.empty:
        print("\n参数敏感性（海龟，满仓）：")
        print(extra.to_string(index=False))

    if not OUT.exists():
        OUT.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    tag = "momentum" if args.mode == "momentum" else args.symbol.replace(".", "")
    md = OUT / f"backtest_compare_{tag}_{stamp}.md"
    md.write_text(to_markdown(title, main_df, data.get("compare", {}), extra), encoding="utf-8")
    print(f"\n已保存：{md}")


if __name__ == "__main__":
    main()
