"""战法 3：网格 / 均值回归（ATR 间距 + 布林带边界）"""
from __future__ import annotations

import numpy as np
import pandas as pd

import indicators as ind


def grid_levels(anchor: float, grids: int = 6, spacing_pct: float | None = None,
                spacing_atr: float | None = None, atr_v: float | None = None) -> list[float]:
    """生成网格价位（围绕 anchor 上下对称）。"""
    if spacing_pct is None:
        if spacing_atr is not None and atr_v:
            spacing_pct = spacing_atr * atr_v / anchor
        else:
            spacing_pct = 0.02
    step = anchor * spacing_pct
    half = grids // 2
    return [round(anchor + step * k, 2) for k in range(-half, half + 1)]


def bollinger_grid(df: pd.DataFrame, grids: int = 6) -> dict:
    """用布林带上下轨做动态网格边界（解决固定区间被突破的问题）。"""
    d = ind.enrich(df)
    last = d.iloc[-1]
    lo, hi = float(last["bb_low"]), float(last["bb_up"])
    if not (np.isfinite(lo) and np.isfinite(hi)) or hi <= lo:
        return {"levels": [], "low": None, "high": None}
    step = (hi - lo) / grids
    return {
        "low": round(lo, 2),
        "high": round(hi, 2),
        "mid": round(float(last["bb_mid"]), 2),
        "levels": [round(lo + step * k, 2) for k in range(grids + 1)],
    }


def simulate_grid(df: pd.DataFrame, grids: int = 6, spacing_atr: float = 0.5,
                  capital: float = 100_000, max_position_pct: float = 0.3,
                  stop_loss_pct: float = 0.15) -> dict:
    """网格回测（简化撮合）。

    以首日收盘为锚，ATR 定间距，越跌越买、越涨越卖；
    总仓位上限 max_position_pct，跌破锚点 stop_loss_pct 强制止损（防破网）。
    """
    d = ind.enrich(df).dropna(subset=["atr"])
    if len(d) < 30:
        return {"error": "数据不足"}

    anchor = float(d["close"].iloc[0])
    atr0 = float(d["atr"].iloc[0])
    levels = grid_levels(anchor, grids, spacing_atr=spacing_atr, atr_v=atr0)
    per_slot = capital * max_position_pct / max(len(levels) // 2, 1)

    cash = capital
    shares = 0.0
    fills = []
    hard_stop = anchor * (1 - stop_loss_pct)

    for ts, row in d.iterrows():
        px = float(row["close"])
        if px < hard_stop:
            if shares > 0:
                cash += shares * px
                fills.append({"time": ts, "side": "STOP", "price": px, "shares": shares})
                shares = 0.0
            break

        # 跌破某一格 → 买入
        for lv in levels:
            if lv < anchor and px <= lv and cash >= per_slot:
                qty = per_slot / px
                cash -= qty * px
                shares += qty
                fills.append({"time": ts, "side": "BUY", "price": px, "shares": round(qty, 2)})
                anchor = lv  # 锚点下移，等待反弹一格卖出
                break

        # 反弹一格 → 卖出
        for lv in levels:
            if lv > anchor and px >= lv and shares > 0:
                qty = min(shares, per_slot / px)
                cash += qty * px
                shares -= qty
                fills.append({"time": ts, "side": "SELL", "price": px, "shares": round(qty, 2)})
                anchor = lv
                break

    equity = cash + shares * float(d["close"].iloc[-1])
    return {
        "trades": len(fills),
        "final_equity": round(equity, 2),
        "return_pct": round((equity / capital - 1) * 100, 2),
        "fills": fills[-10:],
        "levels": levels,
        "stop_loss": round(hard_stop, 2),
    }


def grid_guard(df: pd.DataFrame, vix: float | None = None,
               regime: str | None = None) -> dict:
    """网格熔断判断：趋势过强、市况非震荡、或系统性风险时禁止开网格。"""
    d = ind.enrich(df)
    last = d.iloc[-1]
    adx_v = float(last["adx"]) if pd.notna(last["adx"]) else 0.0
    reasons = []
    blocked = False
    if regime is not None and regime not in ("RANGE", "NEUTRAL"):
        blocked = True
        reasons.append(f"市况为 {regime}，非震荡市，网格会被破网")
    if adx_v > 50:
        blocked = True
        reasons.append(f"ADX={adx_v:.1f}>50，单边趋势")
    elif adx_v > 40:
        reasons.append(f"ADX={adx_v:.1f} 偏高，仅可小仓位且必须设硬止损")
    if vix is not None and vix > 30:
        blocked = True
        reasons.append(f"VIX={vix:.1f}>30，系统性风险")
    return {"grid_allowed": not blocked, "adx": round(adx_v, 2),
            "reason": "；".join(reasons) or "允许网格"}
