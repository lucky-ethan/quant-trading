"""Walk-forward 滚动验证

把历史切成「训练段 → 测试段」滚动前进：
  - 训练段：在参数网格里挑最优（按收益/回撤）
  - 测试段：用挑出的参数跑外样本，不许再调
最后汇总所有测试段的表现，与同期买入持有对比。

这一步用来回答："参数是选出来的，还是碰巧的？"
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
import json
from datetime import datetime
from pathlib import Path

import pandas as pd

import backtest as bt
from data_adapter import completed_bars, get_provider
from strategies import trend

BASE = Path(__file__).resolve().parent.parent
OUT = BASE / "output"


def windows(n: int, train: int, test: int, step: int):
    """生成 (train_start, test_start, test_end) 下标。"""
    start = 0
    while start + train + test <= n:
        yield start, start + train, start + train + test
        start += step


def _score(m: dict) -> float:
    """训练段打分：收益/回撤（回撤为 0 时退化用收益）。"""
    dd = abs(m.get("max_drawdown_pct") or 0)
    ret = m.get("total_return_pct") or 0
    return ret / dd if dd > 0 else ret


def walk_forward(df: pd.DataFrame, grid: list[tuple[int, int]],
                 train: int = 400, test: int = 125, step: int = 125,
                 capital: float = 100_000, sizing: str = "full") -> dict:
    n = len(df)
    if n < train + test:
        return {"error": f"数据不足：{n} 根 < train {train} + test {test}"}

    # 预先算好每个参数组的信号（整段算，切片使用，避免 warmup 缺失）
    sigs = {f"{e}/{x}": trend.turtle_signals(df, entry=e, exit_n=x)["signal"] for e, x in grid}

    rows = []
    oos_strat = 1.0
    oos_bench = 1.0

    for a, b, c in windows(n, train, test, step):
        tr_df, tr_sig = df.iloc[a:b], {k: v.iloc[a:b] for k, v in sigs.items()}
        te_df = df.iloc[b:c]

        # 训练段选参
        best, best_score, best_m = None, -1e9, None
        for k, s in tr_sig.items():
            m = bt.run(tr_df, s, capital=capital, sizing=sizing)["metrics"]
            sc = _score(m)
            if sc > best_score:
                best, best_score, best_m = k, sc, m

        # 测试段（外样本）
        te_sig = sigs[best].iloc[b:c]
        te = bt.run(te_df, te_sig, capital=capital, sizing=sizing)
        bench = bt.buy_hold(te_df, capital=capital)

        r_s = te["metrics"]["total_return_pct"]
        r_b = bench["metrics"]["total_return_pct"]
        oos_strat *= (1 + r_s / 100)
        oos_bench *= (1 + r_b / 100)

        rows.append({
            "训练段": f"{tr_df.index[0].date()}~{tr_df.index[-1].date()}",
            "测试段": f"{te_df.index[0].date()}~{te_df.index[-1].date()}",
            "选中参数": best,
            "训练收益%": best_m["total_return_pct"],
            "训练回撤%": best_m["max_drawdown_pct"],
            "测试收益%": r_s,
            "测试回撤%": te["metrics"]["max_drawdown_pct"],
            "基准收益%": r_b,
            "超额%": round(r_s - r_b, 2),
        })

    oos_s = (oos_strat - 1) * 100
    oos_b = (oos_bench - 1) * 100
    is_avg = sum(r["训练收益%"] for r in rows) / len(rows)
    wfe = (oos_s / is_avg * 100) if is_avg else None

    return {
        "folds": len(rows),
        "detail": pd.DataFrame(rows),
        "oos_return_pct": round(oos_s, 2),
        "oos_benchmark_pct": round(oos_b, 2),
        "oos_excess_pct": round(oos_s - oos_b, 2),
        "is_avg_return_pct": round(is_avg, 2),
        "walk_forward_efficiency_pct": round(wfe, 1) if wfe is not None else None,
        "verdict": ("外样本仍有效" if oos_s > oos_b else "外样本跑输基准"),
    }


def _md(df: pd.DataFrame) -> str:
    cols = list(df.columns)
    lines = ["| " + " | ".join(map(str, cols)) + " |",
             "|" + "|".join(["---"] * len(cols)) + "|"]
    for _, r in df.iterrows():
        lines.append("| " + " | ".join("" if pd.isna(r[c]) else str(r[c]) for c in cols) + " |")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbol", default="QQQ.US")
    ap.add_argument("--train", type=int, default=400, help="训练段 K 线数（400≈1.6年）")
    ap.add_argument("--test", type=int, default=125, help="测试段 K 线数（125≈半年）")
    ap.add_argument("--step", type=int, default=125)
    ap.add_argument("--capital", type=float, default=100_000)
    ap.add_argument("--sizing", default="full", choices=["risk", "full"])
    args = ap.parse_args()

    p = get_provider()
    df = completed_bars(p.kline(args.symbol, "day", 1000))
    grid = [(20, 10), (40, 10), (40, 20), (55, 10), (55, 20)]

    res = walk_forward(df, grid, train=args.train, test=args.test,
                       step=args.step, capital=args.capital, sizing=args.sizing)
    if "error" in res:
        raise SystemExit(res["error"])

    print(f"\n{args.symbol} walk-forward｜{df.index[0].date()} ~ {df.index[-1].date()}｜"
          f"{res['folds']} 折｜仓位 {args.sizing}\n")
    print(res["detail"].to_string(index=False))
    print(f"\n外样本累计：策略 {res['oos_return_pct']:+.2f}% vs 基准 {res['oos_benchmark_pct']:+.2f}%"
          f"（超额 {res['oos_excess_pct']:+.2f}%）")
    print(f"训练段均值 {res['is_avg_return_pct']:+.2f}%｜Walk-Forward 效率 "
          f"{res['walk_forward_efficiency_pct']}%｜{res['verdict']}")

    if not OUT.exists():
        OUT.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    md = OUT / f"walkforward_{args.symbol.replace('.', '')}_{stamp}.md"
    md.write_text(
        f"# {args.symbol} Walk-Forward\n\n"
        f"> {datetime.now():%Y-%m-%d %H:%M}｜{res['folds']} 折｜train {args.train} / test {args.test}｜仓位 {args.sizing}\n\n"
        + _md(res["detail"])
        + f"\n\n- 外样本累计：策略 {res['oos_return_pct']:+.2f}%，基准 {res['oos_benchmark_pct']:+.2f}%，"
          f"超额 {res['oos_excess_pct']:+.2f}%\n"
        f"- Walk-Forward 效率：{res['walk_forward_efficiency_pct']}%（OOS/IS，<50% 说明过拟合）\n"
        f"- 结论：{res['verdict']}\n",
        encoding="utf-8")
    print(f"\n已保存：{md}")


if __name__ == "__main__":
    main()
