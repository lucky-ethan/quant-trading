#!/usr/bin/env python3
"""事件日价位表（Event Levels）—— 结构位 / ATR / σ 生成分层触发，不用手写绝对价

背景（2026-12-23）：
  ANT 12-21 入纳指。原计划把入场写成「收盘 <145」，但 12-18 涨幅一半其实是 146.28
  （137.50→155.07 的中点），且当天是 9:30–10:30 砸到 136.66、收盘拉回 148.50 的 V 型
  → 日线确认永远等不到，主计划（2027-01-15 150/135 价差）完全没触发。
本脚本把「结构位 / ATR / IV σ」一次性算出来，供事件日分层入场用；**不做方向判断**。

用法：
    python3 event_levels.py --symbol ANT.US --event-date 2026-12-21 --iv 0.839
    python3 event_levels.py --symbol NVDA.US --event-date 2026-12-22
    from event_levels import levels
"""

from __future__ import annotations


# --- 跨 skill 路径引导（勿删）---
import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _bootstrap as _bs
_bs.ensure_paths("signals", _Path(__file__).resolve().parent.parent)
# --- end ---

import argparse
import json

import numpy as np
import pandas as pd

import indicators as ind
from data_adapter import DataError, completed_bars, get_provider


def _dates(df: pd.DataFrame) -> list[str]:
    return [str(x)[:10] for x in df.index]


def _slice_before(df: pd.DataFrame, event_date: str | None) -> pd.DataFrame:
    """取事件日之前（不含事件当日）的已完成日线；event_date 为空 = 全部。"""
    if not event_date:
        return df
    ds = _dates(df)
    mask = [d < event_date for d in ds]
    return df[mask]


def _short_levels(mid: float, atr_level: float, low: float, high: float) -> dict:
    """三档做空触发：50% 回撤 / −1×ATR / 前低，按从高到低排序（L1 最先触发）。"""
    raw = [(round(mid, 2), "回撤50%"), (round(atr_level, 2), "−1×ATR"), (round(low, 2), "前低")]
    s = sorted(raw, key=lambda x: -x[0])
    return {
        "l1": s[0][0], "l1_src": s[0][1],
        "l2": s[1][0], "l2_src": s[1][1],
        "l3": s[2][0], "l3_src": s[2][1],
        "invalidate": round(high, 2),          # 收盘 > T-1 高点 → 看空失效
        "no_chase": round(atr_level, 2),        # 开盘跳空低于此（< −1ATR），不追
    }


def levels(df: pd.DataFrame, event_date: str | None = None,
           iv: float | None = None) -> dict:
    """基于 T-1（事件前一交易日）收盘算出事件日价位表。

    返回：
      prev_close / prev_high / prev_low / atr / atr_pct / rv20 / iv /
      sigma1_pct / sigma1 / mid（前一日振幅 50% 回撤）/
      short: {l1,l2,l3,invalidate,no_chase}   —— 做空/买 Put 的分层触发（越跌越确认）
      long:  {u1,u2,invalidate,no_chase}      —— 做多/买 Call：突破前高
    """
    sub = _slice_before(df, event_date)
    if len(sub) < 20:
        return {"error": f"事件日前的日线不足 20 根（{len(sub)}）"}

    prev = sub.iloc[-1]
    prev2 = sub.iloc[-2]
    close = float(prev["close"])
    high = float(prev["high"])
    low = float(prev["low"])
    close2 = float(prev2["close"])

    atr = float(ind.adx(sub, 14)["atr"].iloc[-1])
    rv = sub["close"].astype(float)
    ret = np.log(rv / rv.shift(1)).dropna()
    rv20 = float(ret.tail(20).std() * np.sqrt(252)) if len(ret) >= 20 else None
    iv_use = float(iv) if iv is not None else (rv20 if rv20 else 0.0)
    # 1 个交易日（≈1/252 年）的 1σ 幅度
    sigma1 = close * iv_use * np.sqrt(1 / 252) if iv_use else None
    mid = (close + close2) / 2.0          # 前一日振幅的 50% 回撤

    return {
        "prev_date": str(sub.index[-1])[:10],
        "prev_close": round(close, 2),
        "prev_high": round(high, 2),
        "prev_low": round(low, 2),
        "prev2_close": round(close2, 2),
        "atr": round(atr, 2),
        "atr_pct": round(atr / close * 100, 2) if close else None,
        "rv20": round(rv20 * 100, 1) if rv20 else None,
        "iv_used": round(iv_use * 100, 1) if iv_use else None,
        "sigma1_pct": round(sigma1 / close * 100, 2) if sigma1 else None,
        "sigma1": round(sigma1, 2) if sigma1 else None,
        "mid": round(mid, 2),
        # 做空 / 买 Put：越跌越确认 → 三档触发按「从高到低」排序（保证 L1 > L2 > L3）
        # 注意：ATR 是 Wilder 平滑，若前一日暴涨幅度 > 1ATR，则 −1ATR 可能高于 50% 回撤位；
        # 所以不能写死顺序，必须排序。
        "short": _short_levels(mid, close - atr, low, high),
        # 做多 / 买 Call：突破前高追多
        "long": {
            "u1": round(high, 2),                  # 突破 T-1 高点 → 进 1/3
            "u2": round(close + atr, 2),           # +1×ATR → 加 1/3
            "invalidate": round(mid, 2),           # 收盘跌破 50% 回撤 → 失效
            "no_chase": round(close + atr, 2),     # 跳空 > +1×ATR 不追
        },
    }


def format_levels(r: dict, symbol: str = "") -> str:
    if "error" in r:
        return f"事件日价位表 · {symbol}：{r['error']}"
    L = [f"事件日价位表 · {symbol}（T-1 = {r['prev_date']}）",
         f"  T-1：收 {r['prev_close']} ｜ 高 {r['prev_high']} ｜ 低 {r['prev_low']}"
         f" ｜ 前收 {r['prev2_close']}",
         f"  波动：ATR {r['atr']}（{r['atr_pct']}%）｜ 20日RV {r['rv20']}%"
         f" ｜ 用 IV {r['iv_used']}% → 1日 1σ ±{r['sigma1_pct']}%（±{r['sigma1']}）"
         f" ｜ 50% 回撤 {r['mid']}",
         "  ── 做空 / 买 Put：分层触发（不用手写整数价）──",
         f"    L1 {r['short']['l1_src']} {r['short']['l1']}（进 1/3）",
         f"    L2 {r['short']['l2_src']} {r['short']['l2']}（加 1/3）",
         f"    L3 {r['short']['l3_src']} {r['short']['l3']}（加 1/3）",
         f"    证伪：收盘 > {r['short']['invalidate']}（T-1 高点）",
         f"    不追：开盘跳空 < {r['short']['no_chase']}（< −1×ATR）先等回抽，或放弃",
         "  ── 做多 / 买 Call：突破前高 ──",
         f"    U1 突破前高 {r['long']['u1']}（进 1/3）｜ U2 +1×ATR {r['long']['u2']}（加 1/3）",
         f"    证伪：收盘 < {r['long']['invalidate']}（50% 回撤）｜ 不追：开盘跳空 > {r['long']['no_chase']}",
         "  ↑ 价位为确定性计算；方向、是否已定价、形态（V 型/趋势）由模型判断。"]
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser(description="事件日价位表（结构位/ATR/σ → 分层触发）")
    ap.add_argument("--symbol", required=True)
    ap.add_argument("--event-date", default=None, dest="event_date",
                    help="事件日 YYYY-MM-DD（取它之前的最后一根日线作 T-1）；缺省=最后一根")
    ap.add_argument("--iv", type=float, default=None, help="年化 IV（如 0.839）；缺省用 20日RV")
    ap.add_argument("--count", type=int, default=300)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()

    try:
        df = completed_bars(get_provider().kline(a.symbol, "day", a.count))
    except DataError as e:
        print(f"取数失败：{e}")
        return 1
    r = levels(df, a.event_date, a.iv)
    if a.json:
        print(json.dumps(r, ensure_ascii=False, indent=2))
    else:
        print(format_levels(r, a.symbol))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
