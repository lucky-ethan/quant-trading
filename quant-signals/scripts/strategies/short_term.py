"""短线战法（持有 1–5 个交易日）

定位：回答「未来 1–5 个交易日有没有统计上可做的形态」，不回答「值不值得长期持有」。
和 turtle 一样只给「条件命中 + 参考价位」，不给买/卖结论——结论由模型按
references/short-term-playbook.md 写。

两个 setup：
  A. pullback（超跌反弹 / 均值回归）
     - 长期趋势未破：收盘 > MA200
     - 短期超卖：RSI(2) < 10，或 收盘 < 布林下轨
     - 不接飞刀：当日跌幅 > -8%（避免踩雷式断崖）
     参考止损：收盘 − k×ATR；参考目标 1R / 2R；时间止损 3–5 日
  B. breakout（突破延续）
     - 收盘 > 前 20 日最高（不含当日）
     - 量比（当日量 / 20 日均量）≥ 1.2
     - ADX ≥ 18 且 收盘 > MA20
     参考止损：收盘 − k×ATR；参考目标 1R / 2R；时间止损 5 日

外加隔夜跳空统计（gap_stats）：追不追跳空、等不等回补，靠它而不是靠感觉。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

import indicators as ind

# 阈值口径说明（给模型做参照，不含结论）
REFERENCE = {
    "rsi2": "2 日 RSI。<10 短线超卖；>90 短线超买",
    "atr_pct": "ATR 占股价百分比。>5% 属高波动，短线止损要放宽或减仓",
    "vol_ratio": "当日成交量 / 20 日均量。≥1.2 视为有效放量（高波动票可放宽到 1.5）",
    "gap_fill": "跳空后 N 日内回补前收的比例。越高越不该追跳空",
    "horizon": "持有窗口 1–5 个交易日；超过必须重评，不允许「短线做成长线」",
}


def _last(df: pd.DataFrame) -> pd.DataFrame:
    e = ind.enrich(df)
    return e


def levels(df: pd.DataFrame, k_stop: float = 1.5) -> dict:
    """参考价位：止损 = 收盘 − k×ATR；目标 = 1R / 2R。"""
    e = _last(df)
    last = e.iloc[-1]
    close = float(last["close"])
    atr_v = float(last["atr"]) if pd.notna(last["atr"]) else float("nan")
    if not np.isfinite(atr_v) or atr_v <= 0:
        return {"close": close, "atr": None, "stop": None, "target_1r": None, "target_2r": None}
    stop = close - k_stop * atr_v
    risk = close - stop
    return {
        "close": round(close, 2),
        "atr": round(atr_v, 2),
        "atr_pct": round(atr_v / close * 100, 2),
        "stop": round(stop, 2),
        "stop_pct": round((stop / close - 1) * 100, 2),
        "target_1r": round(close + risk, 2),
        "target_2r": round(close + 2 * risk, 2),
        "k_stop": k_stop,
    }


def pullback_setup(df: pd.DataFrame, rsi_entry: float = 10.0,
                   trend_ma: int = 200, max_drop_pct: float = 8.0) -> dict:
    """超跌反弹条件：长期趋势未破 + 短期超卖 + 非断崖式下跌。"""
    e = _last(df)
    last = e.iloc[-1]
    close = float(last["close"])
    chg_pct = (close / float(e["close"].iloc[-2]) - 1) * 100 if len(e) > 1 else 0.0
    ma = float(last[f"ma{trend_ma}"]) if f"ma{trend_ma}" in e else np.nan
    rsi2v = float(last["rsi2"]) if pd.notna(last["rsi2"]) else np.nan
    bb_low = float(last["bb_low"]) if pd.notna(last["bb_low"]) else np.nan
    cond = {
        "长期趋势未破": bool(pd.notna(ma) and close > ma),
        "RSI2 超卖": bool(pd.notna(rsi2v) and rsi2v < rsi_entry),
        "跌破布林下轨": bool(pd.notna(bb_low) and close < bb_low),
        "非断崖下跌": bool(chg_pct > -max_drop_pct),
    }
    hit = (cond["长期趋势未破"] and cond["非断崖下跌"]
           and (cond["RSI2 超卖"] or cond["跌破布林下轨"]))
    return {
        "name": "pullback",
        "hit": bool(hit),
        "score": int(sum(cond.values())),
        "conditions": cond,
        "chg_pct": round(chg_pct, 2),
        "rsi2": None if pd.isna(rsi2v) else round(rsi2v, 1),
        "ma200": None if pd.isna(ma) else round(ma, 2),
    }


def breakout_setup(df: pd.DataFrame, lookback: int = 20, vol_ratio: float = 1.2,
                   adx_min: float = 18.0) -> dict:
    """突破延续条件：创 20 日新高 + 放量 + 趋势强度够 + 站上 MA20。"""
    e = _last(df)
    last = e.iloc[-1]
    close = float(last["close"])
    prev_high = float(last["dc_up20"]) if pd.notna(last["dc_up20"]) else np.nan
    vma = float(last["vol_ma20"]) if pd.notna(last["vol_ma20"]) else np.nan
    vr = float(last["volume"]) / vma if pd.notna(vma) and vma > 0 else np.nan
    adx_v = float(last["adx"]) if pd.notna(last["adx"]) else np.nan
    ma20 = float(last["ma20"]) if pd.notna(last["ma20"]) else np.nan
    cond = {
        "突破 20 日高": bool(pd.notna(prev_high) and close > prev_high),
        "放量": bool(pd.notna(vr) and vr >= vol_ratio),
        "ADX≥18": bool(pd.notna(adx_v) and adx_v >= adx_min),
        "站上 MA20": bool(pd.notna(ma20) and close > ma20),
    }
    hit = all(cond.values())
    return {
        "name": "breakout",
        "hit": bool(hit),
        "score": int(sum(cond.values())),
        "conditions": cond,
        "vol_ratio": None if pd.isna(vr) else round(vr, 2),
        "prev_high": None if pd.isna(prev_high) else round(prev_high, 2),
        "adx": None if pd.isna(adx_v) else round(adx_v, 1),
    }


def latest(df: pd.DataFrame, **kw) -> dict:
    """一次取齐短线事实：两个 setup + 价位 + 跳空统计。"""
    lv = levels(df)
    return {
        "close": lv["close"],
        "atr_pct": lv.get("atr_pct"),
        "pullback": pullback_setup(df, **{k: v for k, v in kw.items() if k in
                                          ("rsi_entry", "trend_ma", "max_drop_pct")}),
        "breakout": breakout_setup(df, **{k: v for k, v in kw.items() if k in
                                          ("lookback", "vol_ratio", "adx_min")}),
        "levels": lv,
    }


# ---------------------------------------------------------------- 回测（统计，非收益承诺）

def evaluate(df: pd.DataFrame, max_hold: int = 5, k_stop: float = 1.5,
             cost_bp: float = 10.0, vol_ratio: float = 1.2,
             adx_min: float = 18.0) -> dict:
    """两个 setup 的历史命中统计。

    口径（务必看清）：
      - 信号日 = 收盘命中条件；入场 = 次日开盘（避免用当日收盘价自我暗示）
      - 出场 = 持有 max_hold 日后收盘，或先触及止损价（用当日最低价）
      - 收益扣 cost_bp（单边，买卖合计按 2×cost_bp，简化为一次扣）
      返回：每次命中 → 入场/止损/结果；汇总 n/胜率/平均/中位/最差
    """
    e = ind.enrich(df)
    out = {}
    n = len(e)
    if n < 60:
        return {"note": "K 线不足 60 根"}
    for name in ("pullback", "breakout"):
        trades = []
        for i in range(50, n - 1):
            row = e.iloc[i]
            if name == "pullback":
                hit = (pd.notna(row["ma200"]) and row["close"] > row["ma200"]
                       and pd.notna(row["rsi2"]) and row["rsi2"] < 10
                       and (row["close"] / e["close"].iloc[i - 1] - 1) * 100 > -8)
            else:
                hit = (pd.notna(row["dc_up20"]) and row["close"] > row["dc_up20"]
                       and pd.notna(row["vol_ma20"]) and row["volume"] >= vol_ratio * row["vol_ma20"]
                       and pd.notna(row["adx"]) and row["adx"] >= adx_min
                       and pd.notna(row["ma20"]) and row["close"] > row["ma20"])
            if not hit:
                continue
            entry = float(e["open"].iloc[i + 1])
            atr_v = float(row["atr"]) if pd.notna(row["atr"]) else np.nan
            stop = entry - k_stop * atr_v if np.isfinite(atr_v) else np.nan
            end = min(i + 1 + max_hold, n - 1)
            window = e.iloc[i + 1:end + 1]
            stopped = False
            if np.isfinite(stop) and (window["low"].values <= stop).any():
                stopped = True
            exit_px = stop if stopped else float(e["close"].iloc[end])
            ret = (exit_px / entry - 1) * 100 - 2 * cost_bp / 100
            trades.append({"date": str(e.index[i])[:10], "entry": round(entry, 2),
                           "stop": None if pd.isna(stop) else round(stop, 2),
                           "stopped": bool(stopped), "ret_pct": round(ret, 2)})
        if not trades:
            out[name] = {"n": 0}
            continue
        rets = np.array([t["ret_pct"] for t in trades])
        out[name] = {
            "n": len(trades),
            "win_rate": round(float((rets > 0).mean()) * 100, 1),
            "avg_ret": round(float(rets.mean()), 2),
            "median_ret": round(float(np.median(rets)), 2),
            "worst": round(float(rets.min()), 2),
            "stop_rate": round(float(np.mean([t["stopped"] for t in trades])) * 100, 1),
            "max_hold": max_hold,
            "cost_bp": cost_bp,
            "trades": trades[-5:],
        }
    out["note"] = "信号日收盘命中 → 次日开盘入场；止损用当日最低价判定；扣 2×cost_bp"
    return out
