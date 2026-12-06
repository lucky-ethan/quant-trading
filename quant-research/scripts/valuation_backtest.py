"""估值分位回测

数据来源：`industry-valuation` 的 history 字段
  每个同业公司有 60 条月度 PE/PB/PS（2022-01 至今，约 5 年）

核心思路：
  不用 valuation-rank（只有最近 25 天，无法回测），
  而是用自身 60 个月历史 PE 序列**自算分位**。

策略：
  - PE 分位 < 低位阈值（默认 30%）且空仓 → 买入
  - PE 分位 > 高位阈值（默认 70%）且持仓 → 卖出
  - 月度调仓，T+1 开盘成交（月频下用月末收盘价近似）

诚实说明：
  60 个月 = 60 个数据点，样本很小。
  任何结论都只能作为「方向参考」，不能作为「统计显著的证据」。

用法：
    python3 valuation_backtest.py --symbol NVDA.US
    python3 valuation_backtest.py --symbol NVDA.US --low 20 --high 80
    python3 valuation_backtest.py --symbol 600519.SH --market-pe
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_sys = sys
_sys.path.insert(0, str(Path(__file__).resolve().parent))
import _bootstrap as _bs  # noqa: E402
_bs.ensure_paths("research", Path(__file__).resolve().parent.parent)

from datetime import datetime  # noqa: E402

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from data_adapter import DataError, get_provider  # noqa: E402

BASE = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------- 数据

def fetch_valuation_history(symbol: str) -> pd.DataFrame:
    """取月度 PE/PB/PS 与市值序列。

    返回 DataFrame：index=日期，列=pe/pb/ps/market_value/price
    """
    p = get_provider()
    try:
        raw = p._run(["industry-valuation", symbol])
    except (DataError, AttributeError) as e:
        raise RuntimeError(f"取数失败：{str(e)[:60]}")

    items = raw.get("list") or []
    target = next((it for it in items
                   if (it.get("symbol") or "").upper() == symbol.upper()), None)
    if target is None and items:
        target = items[0]
    if not target:
        raise RuntimeError("未找到该标的的估值序列")

    hist = target.get("history") or []
    if not hist:
        raise RuntimeError("history 为空")

    rows = []
    for h in hist:
        try:
            ts = int(h.get("date"))
        except (TypeError, ValueError):
            continue
        rows.append({
            "date": datetime.fromtimestamp(ts).date(),
            "pe": _f(h.get("pe")),
            "pb": _f(h.get("pb")),
            "ps": _f(h.get("ps")),
        })

    df = pd.DataFrame(rows).dropna(subset=["date"]).sort_values("date")
    df = df.set_index("date")
    # 剔除 PE <= 0（亏损年份 PE 无意义）
    df = df[(df["pe"].isna()) | (df["pe"] > 0)]
    return df


def _f(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def fetch_price_history(symbol: str, start: str, end: str) -> pd.Series:
    """取日线收盘价。

    注意：Longbridge 单次 kline 上限约 900 根（≈3.5 年），
    再长会返回 301607 错误。这里取 900 根，回测区间由价格覆盖范围决定。
    """
    p = get_provider()
    for n in (900, 600, 300):
        try:
            df = p.kline(symbol, "day", n)
            if df is None or df.empty:
                continue
            s = df["close"].copy()
            s.index = pd.to_datetime(s.index).date
            return s
        except DataError:
            continue
    return pd.Series(dtype=float)


# ---------------------------------------------------------------- 回测

def rolling_percentile(series: pd.Series, window: int = 24) -> pd.Series:
    """滚动分位（当前值在过去 window 期中的百分位）。

    window=24 即用过去 2 年数据判断当前位置。
    """
    out = []
    vals = series.to_numpy(dtype=float)
    for i in range(len(vals)):
        if i < window - 1:
            out.append(np.nan)
            continue
        seg = vals[i - window + 1:i + 1]
        seg = seg[~np.isnan(seg)]
        cur = vals[i]
        if np.isnan(cur) or len(seg) < window // 2:
            out.append(np.nan)
        else:
            out.append(float((seg <= cur).mean() * 100))
    return pd.Series(out, index=series.index)


def backtest(symbol: str, low: float = 30, high: float = 70,
             window: int = 24, metric: str = "pe") -> dict:
    """估值分位策略回测。

    low/high: 分位阈值（低于 low 买，高于 high 卖）
    window:   计算分位用的回看月数
    metric:   用哪个估值指标（pe/pb/ps）
    """
    vdf = fetch_valuation_history(symbol)
    if vdf.empty:
        return {"symbol": symbol, "error": "估值数据为空"}

    series = vdf[metric].astype(float)
    pct = rolling_percentile(series, window)
    df = vdf.copy()
    df["pctile"] = pct

    # 价格
    px = fetch_price_history(symbol, str(df.index[0]), str(df.index[-1]))
    if px.empty:
        return {"symbol": symbol, "error": "价格数据为空"}

    # 估值日是月初，可能不是交易日 → 取该日期之后最近一个交易日的收盘
    px_dates = np.array(sorted(px.index))
    px_vals = np.array([px[d] for d in px_dates])
    prices = []
    for d in df.index:
        idx = np.searchsorted(px_dates, d)
        if idx >= len(px_dates):
            prices.append(np.nan)
        else:
            prices.append(float(px_vals[idx]))
    df["price"] = prices
    df = df.dropna(subset=["price"])

    # 只保留价格能覆盖到的区间（估值序列可能早于 kline 上限）
    if df.empty:
        return {"symbol": symbol, "error": "估值与价格无重叠区间"}

    if len(df) < window + 6:
        return {"symbol": symbol, "error":
                f"有效样本不足（{len(df)} 期，需 ≥{window + 6}）"}

    # 逐月模拟
    pos = 0
    equity = 1.0
    trades = []
    entry_px = None
    entry_date = None
    curve = []

    for i in range(len(df)):
        d = df.index[i]
        p_cur = float(df["price"].iloc[i])
        q = df["pctile"].iloc[i]

        if pos == 0 and not np.isnan(q) and q <= low:
            pos = 1
            entry_px = p_cur
            entry_date = d
        elif pos == 1 and not np.isnan(q) and q >= high:
            ret = p_cur / entry_px - 1
            trades.append({"entry": str(entry_date), "exit": str(d),
                           "ret_pct": round(ret * 100, 2)})
            equity *= (1 + ret)
            pos = 0
            entry_px = None

        if pos == 1 and entry_px:
            cur_val = equity * (p_cur / entry_px)
            curve.append({"date": str(d), "equity": round(cur_val, 4)})
        else:
            curve.append({"date": str(d), "equity": round(equity, 4)})

    # 未平仓按最后价结算
    if pos == 1 and entry_px:
        p_cur = float(df["price"].iloc[-1])
        ret = p_cur / entry_px - 1
        trades.append({"entry": str(entry_date), "exit": str(df.index[-1]) + "(未平)",
                       "ret_pct": round(ret * 100, 2)})
        equity *= (1 + ret)
        pos = 0

    # 买入持有
    bh = float(df["price"].iloc[-1]) / float(df["price"].iloc[0])

    # 时间加权：把总收益折算成年化
    days = (pd.Timestamp(df.index[-1]) - pd.Timestamp(df.index[0])).days
    years = max(days / 365.25, 0.1)
    strat_cagr = (equity ** (1 / years) - 1) * 100 if equity > 0 else -100
    bh_cagr = (bh ** (1 / years) - 1) * 100

    wins = [t for t in trades if t["ret_pct"] > 0]
    return {
        "symbol": symbol,
        "metric": metric.upper(),
        "rule": f"{metric.upper()} 分位 ≤{low:.0f}% 买入，≥{high:.0f}% 卖出（回看 {window} 月）",
        "period": f"{df.index[0]} ~ {df.index[-1]}",
        "months": len(df),
        "trades": len(trades),
        "win_rate_pct": round(len(wins) / len(trades) * 100, 1) if trades else None,
        "strategy_total_pct": round((equity - 1) * 100, 2),
        "buyhold_total_pct": round((bh - 1) * 100, 2),
        "excess_pct": round((equity - bh) * 100, 2),
        "strategy_cagr_pct": round(strat_cagr, 2),
        "buyhold_cagr_pct": round(bh_cagr, 2),
        "years": round(years, 2),
        "sample_warning": ("样本仅 %d 个月，统计意义有限，只能作为方向参考"
                           % len(df)) if len(df) < 60 else "",
        "trade_list": trades[-10:],
        "equity_curve": curve[-12:],
        "valid": equity > bh,
    }


# ---------------------------------------------------------------- 输出

def render(r: dict) -> str:
    if "error" in r:
        return f"⚠️ {r['symbol']}：{r['error']}"

    lines = [f"## {r['symbol']} 估值分位回测", "",
             f"**规则**：{r['rule']}",
             f"**区间**：{r['period']}（{r['months']} 个月，{r['years']} 年）", ""]

    lines += ["| 项目 | 估值分位策略 | 买入持有 |",
              "|---|---|---|",
              f"| 累计收益 | {r['strategy_total_pct']:+.2f}% | {r['buyhold_total_pct']:+.2f}% |",
              f"| 年化收益 | {r['strategy_cagr_pct']:+.2f}% | {r['buyhold_cagr_pct']:+.2f}% |",
              f"| 超额收益 | **{r['excess_pct']:+.2f}%** | — |",
              f"| 交易次数 | {r['trades']} | — |",
              f"| 胜率 | {r['win_rate_pct'] if r['win_rate_pct'] is not None else '—'}% | — |"]

    if r["trade_list"]:
        lines += ["", "**最近交易**", "", "| 买入 | 卖出 | 收益 |", "|---|---|---|"]
        for t in r["trade_list"]:
            lines.append(f"| {t['entry']} | {t['exit']} | {t['ret_pct']:+.2f}% |")

    lines += [""]
    if r["valid"]:
        lines.append(f"> ✅ 策略跑赢买入持有 **{r['excess_pct']:+.2f}%**")
    else:
        lines.append(f"> ❌ 策略跑输买入持有 **{r['excess_pct']:+.2f}%**")

    if r["sample_warning"]:
        lines.append(f"> ⚠️ {r['sample_warning']}")

    lines += ["", "> 未计交易成本。月频调仓，成本影响相对较小但不为零。"]
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbol", required=True)
    ap.add_argument("--low", type=float, default=30, help="买入分位阈值")
    ap.add_argument("--high", type=float, default=70, help="卖出分位阈值")
    ap.add_argument("--window", type=int, default=24, help="算分位的回看月数")
    ap.add_argument("--metric", default="pe", choices=["pe", "pb", "ps"])
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    r = backtest(args.symbol, args.low, args.high, args.window, args.metric)
    print(json.dumps(r, ensure_ascii=False, indent=2) if args.json else render(r))


if __name__ == "__main__":
    main()
