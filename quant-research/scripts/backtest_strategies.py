"""多战法回测：动量轮动 + 网格

两者都输出净值曲线与交易统计，可直接与买入持有对比。
"""

from __future__ import annotations


# --- 跨 skill 路径引导（勿删）---
import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _bootstrap as _bs
_bs.ensure_paths("research", _Path(__file__).resolve().parent.parent)
# --- end ---

from collections import deque

import numpy as np
import pandas as pd

import backtest as bt
import indicators as ind


# ---------------------------------------------------------------- 动量轮动

def rotation(panel: pd.DataFrame, lookback: int = 20, top_n: int = 3,
             rebalance_days: int = 21, capital: float = 100_000,
             cost_bp: float = 5.0, ma_filter: int = 200,
             anchor: str | None = "2000-01-03") -> dict:
    """截面动量轮动回测。

    panel: 行=日期，列=代码，值=收盘价（已对齐）
    规则：每 rebalance_days 调仓；选 lookback 日涨幅前 top_n，且价格在 MA200 上方；
          等权持有；掉出名单即卖出。

    调仓日程（2026-12-30 修复 · 复现性）：
      anchor 给日期字符串（默认 "2000-01-03"）→ **固定日历锚**：按全市场工作日计数
        `busday_count(anchor, dt) % rebalance_days` 调仓，相位与数据窗口起点无关。
      旧行为（anchor=None）：以 panel 起点 + warmup 为第 0 根，每 rebalance_days 根调一次。
        快照是 1000 根滚动窗口时，窗口起点每天滑 1 根 → 整个调仓日程换相位 →
        同池同参数下 sector 年化在 1.9%–10.7% 漂移（1.82% 与 7.22% 只是两组相位，非数据修订）。
    """
    panel = panel.sort_index().ffill().dropna(how="all")
    if len(panel) < max(lookback + 1, ma_filter or 0) + rebalance_days:
        return {"error": "数据不足"}

    dates = panel.index
    cash = capital
    shares: dict[str, float] = {}
    basis: dict[str, float] = {}
    opened: dict[str, object] = {}
    trades: list[dict] = []
    equity: list[float] = []
    last_reb = -10**9
    n_reb = 0
    warmup = max(lookback + 1, ma_filter or 0)

    for i, dt in enumerate(dates):
        px = panel.loc[dt].dropna()

        if anchor:
            phase = int(np.busday_count(anchor, pd.Timestamp(dt).date().isoformat())) % rebalance_days
            do_reb = (i >= warmup) and (phase == 0)
        else:
            do_reb = (i >= warmup) and ((i - last_reb) >= rebalance_days)

        if do_reb:
            hist = panel.iloc[: i + 1]
            score = (hist.iloc[-1] / hist.iloc[-1 - lookback] - 1).dropna()
            if ma_filter and len(hist) >= ma_filter:
                ma = hist.tail(ma_filter).mean()
                # 用 reindex 对齐：宽池子里有新股/停牌列，hist.iloc[-1] 与 score 的索引可能不一致
                last_px = hist.iloc[-1].reindex(score.index)
                score = score[last_px > ma.reindex(score.index)]
            picks = list(score.sort_values(ascending=False).head(top_n).index)

            total = cash + sum(sh * px.get(s, 0.0) for s, sh in shares.items() if s in px.index)
            target = total / len(picks) if picks else 0.0

            # 卖出不在名单内的
            for s in list(shares):
                if s not in picks and s in px.index:
                    val = shares[s] * px[s]
                    fee = val * cost_bp / 10_000
                    cash += val - fee
                    trades.append({"entry_time": opened.pop(s, dt), "exit_time": dt,
                                   "entry": round(basis[s], 2), "exit": round(float(px[s]), 2),
                                   "shares": round(shares[s], 2),
                                   "pnl": round((px[s] - basis[s]) * shares[s] - fee, 2),
                                   "ret_pct": round((px[s] / basis[s] - 1) * 100, 2)})
                    del shares[s]
                    del basis[s]

            # 买入 / 调整到目标
            for s in picks:
                if s not in px.index:
                    continue
                cur = shares.get(s, 0.0) * px[s]
                delta = target - cur
                if delta <= 0:
                    continue
                fee = delta * cost_bp / 10_000
                if cash < delta + fee:
                    continue
                cash -= delta + fee
                add = delta / px[s]
                old = shares.get(s, 0.0)
                new = old + add
                basis[s] = (basis.get(s, 0.0) * old + px[s] * add) / new if new else px[s]
                if old == 0:
                    opened[s] = dt
                shares[s] = new

            last_reb = i
            n_reb += 1

        equity.append(cash + sum(sh * px.get(s, 0.0) for s, sh in shares.items() if s in px.index))

    # 期末清仓
    last_px = panel.iloc[-1].dropna()
    for s in list(shares):
        if s in last_px.index:
            val = shares[s] * last_px[s]
            fee = val * cost_bp / 10_000
            cash += val - fee
            trades.append({"entry_time": opened.get(s, dates[-1]), "exit_time": dates[-1],
                           "entry": round(basis[s], 2), "exit": round(float(last_px[s]), 2),
                           "shares": round(shares[s], 2),
                           "pnl": round((last_px[s] - basis[s]) * shares[s] - fee, 2),
                           "ret_pct": round((last_px[s] / basis[s] - 1) * 100, 2)})
        del shares[s]
    if equity:
        equity[-1] = cash

    eq = pd.Series(equity, index=dates)
    return {"metrics": bt._metrics(eq, trades, capital), "equity": eq,
            "trades": trades, "rebalances": n_reb,
            "schedule": (f"fixed-calendar anchor={anchor} every {rebalance_days} busdays"
                         if anchor else f"window-start every {rebalance_days} bars (legacy)")}


# ---------------------------------------------------------------- 网格

def grid(df: pd.DataFrame, grids: int = 6, spacing_atr: float = 0.5,
         capital: float = 100_000, max_position_pct: float = 0.30,
         cost_bp: float = 5.0, stop_loss_pct: float = 0.15) -> dict:
    """ATR 网格回测：越跌越买、越涨越卖，含硬止损与成本。"""
    d = ind.enrich(df).dropna(subset=["atr"])
    if len(d) < 60:
        return {"error": "数据不足"}

    anchor = float(d["close"].iloc[0])
    atr0 = float(d["atr"].iloc[0])
    step = spacing_atr * atr0
    half = grids // 2
    levels = [anchor + step * k for k in range(-half, half + 1)]
    per_slot = capital * max_position_pct / max(half, 1)

    cash = capital
    lots: deque[tuple[float, float]] = deque()   # (price, qty)
    trades: list[dict] = []
    equity: list[float] = []
    hard_stop = anchor * (1 - stop_loss_pct)
    paused = False

    for ts, row in d.iterrows():
        px = float(row["close"])
        atr_v = float(row["atr"])
        adx_v = float(row["adx"]) if pd.notna(row["adx"]) else 0.0

        # 硬止损：清仓并停止
        if px < hard_stop and lots:
            for p0, q0 in lots:
                val = q0 * px
                fee = val * cost_bp / 10_000
                cash += val - fee
                trades.append({"entry_time": ts, "exit_time": ts, "entry": round(p0, 2),
                               "exit": round(px, 2), "shares": round(q0, 2),
                               "pnl": round((px - p0) * q0 - fee, 2),
                               "ret_pct": round((px / p0 - 1) * 100, 2)})
            lots.clear()
            paused = True

        # 熔断：ADX>50 视为单边趋势，停止买入
        buy_blocked = paused or adx_v > 50

        if not buy_blocked and cash >= per_slot:
            # 找低于当前锚点的最近一格
            below = [lv for lv in levels if lv < px - step * 0.5]
            held = sum(q for _, q in lots)
            if below and held * px < capital * max_position_pct:
                qty = per_slot / px
                fee = per_slot * cost_bp / 10_000
                if cash >= per_slot + fee:
                    cash -= per_slot + fee
                    lots.append((px, qty))

        # 卖出：价格高于最早一批成本至少一格
        if lots and px >= lots[0][0] + step:
            p0, q0 = lots.popleft()
            val = q0 * px
            fee = val * cost_bp / 10_000
            cash += val - fee
            trades.append({"entry_time": ts, "exit_time": ts, "entry": round(p0, 2),
                           "exit": round(px, 2), "shares": round(q0, 2),
                           "pnl": round((px - p0) * q0 - fee, 2),
                           "ret_pct": round((px / p0 - 1) * 100, 2)})

        equity.append(cash + sum(q * px for _, q in lots))

    # 期末清算
    last_px = float(d["close"].iloc[-1])
    for p0, q0 in lots:
        val = q0 * last_px
        fee = val * cost_bp / 10_000
        cash += val - fee
        trades.append({"entry_time": d.index[-1], "exit_time": d.index[-1],
                       "entry": round(p0, 2), "exit": round(last_px, 2),
                       "shares": round(q0, 2),
                       "pnl": round((last_px - p0) * q0 - fee, 2),
                       "ret_pct": round((last_px / p0 - 1) * 100, 2)})
    if equity:
        equity[-1] = cash

    eq = pd.Series(equity, index=d.index)
    return {"metrics": bt._metrics(eq, trades, capital), "equity": eq,
            "trades": trades, "levels": [round(x, 2) for x in levels],
            "hard_stop": round(hard_stop, 2)}


# ---------------------------------------------------------------- 对比表

def compare_all(results: dict[str, dict], capital: float = 100_000) -> pd.DataFrame:
    """把多个回测结果拼成一张对比表。"""
    rows = []
    for name, r in results.items():
        if not r or "error" in r:
            rows.append({"策略": name, "状态": r.get("error", "无结果") if r else "无结果"})
            continue
        m = r["metrics"]
        rows.append({
            "策略": name,
            "总收益%": m["total_return_pct"],
            "年化%": m["cagr_pct"],
            "最大回撤%": m["max_drawdown_pct"],
            "Sharpe": m["sharpe"],
            "交易数": m["trades"],
            "胜率%": m["win_rate_pct"],
            "盈亏比": m["profit_factor"],
            "收益/回撤": round(abs(m["total_return_pct"] / m["max_drawdown_pct"]), 2)
                        if m["max_drawdown_pct"] else None,
        })
    return pd.DataFrame(rows)
