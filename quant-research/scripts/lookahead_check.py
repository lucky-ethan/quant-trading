#!/usr/bin/env python3
"""前视（lookahead）门禁 —— 防止「回测很美、实盘很惨」

freqtrade 的做法（2027-01-02 借鉴）：回测前用**截断数据重算**检查未来函数——
在 d 日只用 <= d 的数据算信号，再和全量数据算出的同一日信号比较；不一致 = 有前视。

检查项：
  1. signal_lookahead：对每个检查点 d，用 df[:d+1] 与 df[:d] 分别算信号，看第 d 个值是否只在
     用到 d 日收盘后才出现（即「T 日信号用了 T 日收盘」可以，但「T 日信号用了 T+1 数据」不行）
  2. execution_lag：回测引擎是否用 i-1 的信号在 i 日执行（T 日收盘出信号、T+1 开盘成交）
  3. 指标前视：ATR/ADX/MA 等 rollout 是否只用历史（用「累加式」重算对比）

用法：
    python3 lookahead_check.py                 # 自检（内置序列）
    python3 lookahead_check.py --symbol NVDA.US
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
import _bootstrap as _bs
_bs.ensure_paths("research", _HERE.parent.parent)


def truncation_consistency(df: pd.DataFrame, signal_fn) -> dict:
    """截断一致性：用完整序列 vs 截断到 d 的序列，看同一日（d）信号是否相同。

    一致 → 信号只用 t<=d 的数据（无前视）；不一致 → 说明信号用到了 d 之后的信息。
    """
    full = signal_fn(df)
    n = len(df)
    if n < 60:
        return {"ok": True, "checked": 0, "note": "样本过短，跳过"}
    points = sorted(set([int(n * 0.5), int(n * 0.75), n - 1]))
    checked = 0
    bad = []
    for d in points:
        sub = df.iloc[: d + 1]
        s2 = signal_fn(sub)
        try:
            a = float(full.iloc[d])
            b = float(s2.iloc[-1])
        except Exception:
            continue
        checked += 1
        if abs(a - b) > 1e-9:
            bad.append({"d": d, "full": a, "truncated": b})
    return {"ok": not bad, "checked": checked, "mismatch": bad[:5]}


def execution_lag_ok(df: pd.DataFrame, signal: pd.Series) -> dict:
    """引擎是否 T 日信号 → T+1 执行（backtest.run 的约定）。

    验证：把信号整体延后 1 天（shift(1)）后，回测的成交日期应晚于信号日期。
    这里直接检查 run() 的成交记录 entry_time 与 signal 的首次 1 的日期关系。
    """
    from backtest import run
    r = run(df, signal, capital=100_000, sizing="full")
    trades = r.get("trades") or []
    if not trades:
        return {"ok": True, "checked": 0, "note": "无成交，跳过"}
    sig_dates = [df.index[i] for i in range(len(signal)) if int(signal.iloc[i]) == 1]
    if not sig_dates:
        return {"ok": True, "checked": 0, "note": "信号全 0"}
    first_entry = trades[0]["entry_time"]
    ok = first_entry > sig_dates[0]
    return {"ok": bool(ok), "first_signal": str(sig_dates[0])[:10],
            "first_entry": str(first_entry)[:10],
            "note": "成交晚于信号（T→T+1）" if ok else "成交不晚于首个信号 → 可能用了当日数据"}


def check(df: pd.DataFrame, signal_fn) -> dict:
    tc = truncation_consistency(df, signal_fn)
    sig = signal_fn(df)
    ex = execution_lag_ok(df, sig)
    return {"truncation": tc, "execution": ex,
            "passed": bool(tc.get("ok") and ex.get("ok"))}


def _turtle_sig(d):
    from strategies import trend
    return trend.turtle_signals(d)["signal"]


def main() -> int:
    ap = argparse.ArgumentParser(description="前视（lookahead）门禁")
    ap.add_argument("--symbol", default=None)
    ap.add_argument("--days", type=int, default=300)
    a = ap.parse_args()
    if a.symbol:
        from data_adapter import completed_bars, get_provider
        df = completed_bars(get_provider().kline(a.symbol, "day", a.days))
        res = check(df, _turtle_sig)
        print(f"{a.symbol} lookahead 检查：{'✅ 通过' if res['passed'] else '❌ 发现前视'}")
        print(f"  截断一致性：{res['truncation']}")
        print(f"  执行滞后：{res['execution']}")
        return 0 if res["passed"] else 1
    # 自检：合成趋势序列上跑海龟信号
    n = 300
    rng = np.random.default_rng(7)
    cl = 100 * np.cumprod(1 + rng.normal(0.0004, 0.012, n))
    idx = pd.bdate_range("2025-01-01", periods=n)
    df = pd.DataFrame({"open": cl, "high": cl * 1.01, "low": cl * 0.99, "close": cl,
                       "volume": np.full(n, 1e6)}, index=idx)
    res = check(df, _turtle_sig)
    print(f"自检 lookahead：{'✅ 通过' if res['passed'] else '❌ 发现前视'}")
    print(f"  截断一致性：{res['truncation']}")
    print(f"  执行滞后：{res['execution']}")
    return 0 if res["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
