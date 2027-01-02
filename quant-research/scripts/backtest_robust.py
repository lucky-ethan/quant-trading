#!/usr/bin/env python3
"""回测健壮性检验（2027-01-02）：DSR / 有成本-无成本双报 / 多种子 ± std

用法：
    python3 backtest_robust.py --symbol QQQ.US --years 4 --trials 12
    python3 backtest_robust.py --symbol SPY.US --seeds 5 --json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
import _bootstrap as _bs
_bs.ensure_paths("research", _HERE.parent.parent)

import pandas as pd

import backtest as bt


def main() -> int:
    from data_adapter import completed_bars, get_provider
    from strategies import trend

    ap = argparse.ArgumentParser(description="回测健壮性检验")
    ap.add_argument("--symbol", default="QQQ.US")
    ap.add_argument("--years", type=int, default=4)
    ap.add_argument("--capital", type=float, default=100_000)
    ap.add_argument("--sizing", default="full", choices=["risk", "full"])
    ap.add_argument("--trials", type=int, default=1)
    ap.add_argument("--seeds", type=int, default=0)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()

    df = completed_bars(get_provider().kline(a.symbol, "day", min(a.years * 252 + 50, 1000)))
    if len(df) < 200:
        print("样本不足 (<200 根)")
        return 1
    sig = trend.turtle_signals(df)["signal"]
    r = bt.run(df, sig, capital=a.capital, sizing=a.sizing)
    out = {
        "symbol": a.symbol, "bars": len(df),
        "period": [str(df.index[0].date()), str(df.index[-1].date())],
        "dsr": bt.deflated_sharpe(r["equity"].pct_change().dropna(), n_trials=a.trials),
        "dual_cost": bt.dual_cost(df, sig, capital=a.capital, sizing=a.sizing),
    }
    out["mae_mfe"] = bt.stop_too_tight(r["trades"])
    if a.seeds > 0:
        seeds = tuple(range(1, a.seeds + 1))
        out["multi_seed"] = bt.multi_seed_backtest(
            df, lambda d, sd: pd.Series(0.0, index=d.index), seeds=seeds,
            capital=a.capital, sizing=a.sizing)
        out["multi_seed"]["note"] = "常量 0 仓信号仅用于验证多种子管线；见 multi_seed_backtest"
    if a.json:
        print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
    else:
        d = out["dsr"]
        print(f"DSR（trials={a.trials}）：年化 SR {d['sr_ann']}，E[max] 基准 {d.get('e_max_sr_ann')}，"
              f"p={d['p_value']} → {d['verdict']}")
        dc = out["dual_cost"]
        print(f"双成本：有成本 CAGR {dc['with_cost']['cagr_pct']}% vs 无成本 {dc['no_cost']['cagr_pct']}%"
              f"（成本拖累 {dc['cost_drag']['cagr_pct']}pt）")
        print(f"MAE/MFE：{out['mae_mfe']['verdict']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
