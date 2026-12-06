"""战法 1：海龟趋势跟踪（唐奇安通道 + ATR 止损）"""
from __future__ import annotations

import pandas as pd

import indicators as ind


def turtle_signals(df: pd.DataFrame, entry: int = 20, exit_n: int = 10,
                   atr_n: int = 20, use_adx_filter: bool = True,
                   adx_min: float = 20.0, symbol: str | None = None,
                   market_rules: bool = True) -> pd.DataFrame:
    """生成海龟信号。

    返回列：signal(1持仓/0空仓), entry_px, stop, atr, reason, blocked
    规则：
      - 入场：收盘 > 过去 entry 日最高（不含当日）
      - 出场：收盘 < 过去 exit_n 日最低，或跌破 entry_px - 2*ATR
      - ADX 过滤：ADX < adx_min 时不开新仓（避免震荡市反复止损）

    市场约束（symbol 传入且 market_rules=True 时生效）：
      - A股：涨停当日不产生买入信号（涨停买不到），跌停当日不允许卖出
      - 手数取整
    """
    d = ind.enrich(df)
    up = d["high"].shift(1).rolling(entry, min_periods=entry).max()
    dn = d["low"].shift(1).rolling(exit_n, min_periods=exit_n).min()
    a = d["atr"]

    # 预计算涨跌停（仅 A股需要）
    use_limits = False
    if symbol and market_rules:
        try:
            from markets import limit_pct
            use_limits = limit_pct(symbol) is not None
        except Exception:
            use_limits = False

    prev_close = d["close"].shift(1)

    pos = 0
    entry_px = float("nan")
    stop = float("nan")
    rows = []

    for i in range(len(d)):
        c = float(d["close"].iloc[i])
        atr_v = float(a.iloc[i]) if pd.notna(a.iloc[i]) else float("nan")
        adx_v = float(d["adx"].iloc[i]) if pd.notna(d["adx"].iloc[i]) else 0.0
        reason = ""
        blocked = ""

        # 涨跌停状态
        at_limit_up = at_limit_down = False
        if use_limits and i > 0 and pd.notna(prev_close.iloc[i]):
            from markets import is_limit_down, is_limit_up
            pc = float(prev_close.iloc[i])
            at_limit_up = is_limit_up(symbol, c, pc)
            at_limit_down = is_limit_down(symbol, c, pc)

        if pos == 0:
            if pd.notna(up.iloc[i]) and c > up.iloc[i] and (not use_adx_filter or adx_v >= adx_min):
                if at_limit_up:
                    blocked = "涨停无法买入"
                    reason = f"突破 {up.iloc[i]:.2f} 但已涨停，买不到"
                else:
                    pos = 1
                    entry_px = c
                    stop = c - 2 * atr_v if pd.notna(atr_v) else c * 0.95
                    reason = f"突破 {entry} 日高点 {up.iloc[i]:.2f}（ADX={adx_v:.1f}）"
        else:
            hit_exit = pd.notna(dn.iloc[i]) and c < dn.iloc[i]
            hit_stop = pd.notna(stop) and c < stop
            if hit_exit or hit_stop:
                if at_limit_down:
                    blocked = "跌停无法卖出"
                    reason = "触发离场但跌停，卖不掉（T+1 叠加风险）"
                else:
                    pos = 0
                    reason = f"{'跌破 %d 日低点' % exit_n if hit_exit else '触发 2ATR 止损'} @ {c:.2f}"
                    entry_px = float("nan")
                    stop = float("nan")

        rows.append({
            "signal": pos,
            "entry_px": entry_px,
            "stop": stop,
            "atr": atr_v,
            "reason": reason,
            "blocked": blocked,
        })

    out = pd.DataFrame(rows, index=d.index)
    out["close"] = d["close"]
    return out


def position_size(equity: float, price: float, atr_v: float,
                  risk_pct: float = 0.01, k: float = 2.0) -> dict:
    """ATR 仓位法：2ATR 止损时正好亏 risk_pct。"""
    if not atr_v or atr_v <= 0:
        return {"shares": 0, "stop": None, "risk_amount": 0.0}
    stop_dist = k * atr_v
    risk_amount = equity * risk_pct
    shares = int(risk_amount / stop_dist)
    return {
        "shares": shares,
        "stop": round(price - stop_dist, 2),
        "risk_amount": round(risk_amount, 2),
        "position_value": round(shares * price, 2),
        "position_pct": round(shares * price / equity * 100, 1) if equity else 0,
    }


def latest_signal(df: pd.DataFrame, **kwargs) -> dict:
    s = turtle_signals(df, **kwargs).iloc[-1]
    return {
        "strategy": "turtle",
        "in_position": int(s["signal"]) == 1,
        "close": float(s["close"]),
        "stop": None if pd.isna(s["stop"]) else round(float(s["stop"]), 2),
        "atr": None if pd.isna(s["atr"]) else round(float(s["atr"]), 2),
        "reason": s["reason"] or "无新信号",
    }
