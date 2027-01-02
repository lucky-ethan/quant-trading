#!/usr/bin/env python3
"""持有纪律：「什么也不做」的数学（2027-01-02）

回答两个反复出现的问题：
  1. 为什么我们测的策略（海龟 / 动量轮动 / 短线）大多跑输「等权买入持有」？
  2. 「不动」到底值多少钱？—— 如果错过一年里最好的 N 天，年化会掉到多少？

口径：用同一段日线（近 ~4 年，1000 根），算：
  - 买入持有：总收益 / 年化 / 最大回撤
  - 错过最好的 N 个交易日（N=5/10/20/30）：把那些天从收益序列里删掉后重算
  - 错过最差的 N 个交易日（对称呈现——不能只讲有利的一半）
  - 最好 10 天贡献了多少百分点
数据：Longbridge（降级链自动兜底）；默认 SPY.US / QQQ.US。
输出：打印 Markdown + 存到 ~/work/AI量化/策略研究/持有纪律-YYYYMMDD.md

用法：
    python3 holding_discipline.py
    python3 holding_discipline.py --symbols SPY.US QQQ.US --json
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

# --- 跨 skill 路径引导（勿删）---
import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _bootstrap as _bs
_bs.ensure_paths("research", _Path(__file__).resolve().parent.parent)
# --- end ---

import numpy as np
import pandas as pd

import backtest as bt
from data_adapter import completed_bars, get_provider

OUT_DIR = Path.home() / "work" / "AI量化" / "策略研究"


def _comp(rets: pd.Series) -> float:
    """复利总收益（小数）：prod(1+r) − 1。"""
    return float(np.prod(1.0 + rets.to_numpy(dtype=float)) - 1.0)


def _cagr(total: float, days: int) -> float | None:
    if days < 30 or total <= -1:
        return None
    return (1.0 + total) ** (365.25 / days) - 1.0


def miss_days_stats(closes: pd.Series, ks: tuple[int, ...] = (5, 10, 20, 30)) -> dict:
    """纯函数：买入持有 vs 错过最好/最差 N 天（按日历天数保持区间不变）。"""
    c = pd.Series(closes).astype(float).dropna()
    if len(c) < 30:
        return {"error": "样本不足"}
    rets = c.pct_change().dropna()
    try:
        days = max((pd.Timestamp(c.index[-1]) - pd.Timestamp(c.index[0])).days, 1)
    except Exception:  # noqa: BLE001
        days = len(rets)
    base_total = _comp(rets)
    out: dict = {
        "n_days": int(len(rets)),
        "start": str(c.index[0])[:10], "end": str(c.index[-1])[:10],
        "calendar_days": int(days),
        "base_total_pct": round(base_total * 100, 1),
        "base_cagr_pct": round(_cagr(base_total, days) * 100, 2) if _cagr(base_total, days) is not None else None,
        "best": {}, "worst": {}, "best_share_pp": {},
    }
    order = rets.sort_values(ascending=False)
    for k in ks:
        if k >= len(rets):
            continue
        drop_best = order.index[:k]
        tot_b = _comp(rets.drop(drop_best))
        cg_b = _cagr(tot_b, days)
        out["best"][str(k)] = {"total_pct": round(tot_b * 100, 1),
                               "cagr_pct": round(cg_b * 100, 2) if cg_b is not None else None,
                               "diff_pp": round((tot_b - base_total) * 100, 1)}
        drop_worst = rets.sort_values().index[:k]
        tot_w = _comp(rets.drop(drop_worst))
        cg_w = _cagr(tot_w, days)
        out["worst"][str(k)] = {"total_pct": round(tot_w * 100, 1),
                                "cagr_pct": round(cg_w * 100, 2) if cg_w is not None else None,
                                "diff_pp": round((tot_w - base_total) * 100, 1)}
    k10 = 10 if len(rets) > 10 else len(rets) - 1
    if k10 > 0:
        without10 = _comp(rets.drop(order.index[:k10]))
        out["best_share_pp"] = {"k": k10, "pp_of_total": round((base_total - without10) * 100, 1)}
    return out


def analyze_symbol(symbol: str, count: int = 1000) -> dict:
    p = get_provider()
    df = completed_bars(p.kline(symbol, "day", count))
    closes = df["close"]
    st = miss_days_stats(closes)
    if "error" in st:
        return {"symbol": symbol, **st}
    # 最大回撤（价格序列，不做再平衡）
    eq = closes / closes.iloc[0]
    mdd = float((eq / eq.cummax() - 1).min() * 100)
    st.update({"symbol": symbol, "max_drawdown_pct": round(mdd, 1)})
    # 单日涨跌分布
    rets = closes.pct_change().dropna()
    st["pos_days_pct"] = round(float((rets > 0).mean() * 100), 1)
    st["best_day_pct"] = round(float(rets.max() * 100), 2)
    st["worst_day_pct"] = round(float(rets.min() * 100), 2)
    return st


def render(results: list[dict]) -> str:
    L = ["# 持有纪律：「什么也不做」的数学", "",
         f"> 生成：{datetime.now():%Y-%m-%d %H:%M} ｜ 数据：日线（近 ~4 年，1000 根）｜ 脚本：`quant-research/scripts/holding_discipline.py`",
         "> 目的：给「择时 / 换手」设一个必须击败的基准；同时诚实呈现「错过最好 N 天」与「躲过最差 N 天」两面。", ""]
    for r in results:
        if "error" in r:
            L += [f"## {r['symbol']}", "", f"（{r['error']}）", ""]
            continue
        L += [f"## {r['symbol']}（{r['start']} → {r['end']}，{r['n_days']} 个交易日）", ""]
        L.append(f"- 买入持有：**总收益 {r['base_total_pct']}%** ｜ 年化 {r['base_cagr_pct']}% ｜ "
                 f"最大回撤 {r['max_drawdown_pct']}% ｜ 上涨日占比 {r['pos_days_pct']}%")
        L.append(f"- 单日最好 {r['best_day_pct']}% / 最差 {r['worst_day_pct']}%")
        L += ["", "| 错过 | 总收益 | 年化 | 相对持有 | 躲过 | 总收益 | 年化 | 相对持有 |",
              "|---|---|---|---|---|---|---|---|"]
        keys = sorted(set(r["best"]) & set(r["worst"]), key=lambda x: int(x))
        for k in keys:
            b, w = r["best"][k], r["worst"][k]
            L.append(f"| 最好 {k} 天 | {b['total_pct']}% | {b['cagr_pct']}% | {b['diff_pp']:+.1f}pp | "
                     f"最差 {k} 天 | {w['total_pct']}% | {w['cagr_pct']}% | {w['diff_pp']:+.1f}pp |")
        bs = r.get("best_share_pp") or {}
        if bs:
            L.append("")
            L.append(f"**收益集中度**：最好 {bs['k']} 天贡献了总收益的 {bs['pp_of_total']} 个百分点"
                     f"（占 {r['base_total_pct']}% 的 {round(bs['pp_of_total'] / r['base_total_pct'] * 100, 1) if r['base_total_pct'] else 0}%）。")
        L.append("")
    L += ["## 怎么用这条纪律", "",
          "1. **任何择时/轮动策略的及格线 = 同池等权买入持有**（不是 SPY）。跑输它就是负分，别用「正期望」自我安慰。",
          "2. **大部分收益集中在少数几天**：错过最好的 10 天代价巨大 → 但反过来躲过最差 10 天也巨大 → "
          "择时是在这两者之间下注，没有只赚不赔的那一面。",
          "3. **默认动作应该是「持有」**：只有在观点卡/证据台账明确给出 ≥ 持有 的理由时才换手；"
          "框架目前的实测结论（动量轮动 4 池、海龟、短线 4 信号）全部跑输持有 → 默认仓位不因「有信号」而离开持有。",
          ""]
    return "\n".join(L)


def main() -> int:
    ap = argparse.ArgumentParser(description="持有纪律：「错过最好 N 天」研究")
    ap.add_argument("--symbols", nargs="*", default=["SPY.US", "QQQ.US"])
    ap.add_argument("--count", type=int, default=1000)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--no-save", action="store_true")
    a = ap.parse_args()
    results = []
    for s in a.symbols:
        try:
            results.append(analyze_symbol(s, a.count))
        except Exception as e:  # noqa: BLE001
            results.append({"symbol": s, "error": f"{type(e).__name__}: {str(e)[:100]}"})
    if a.json:
        print(json.dumps(results, ensure_ascii=False, indent=2, default=str))
    else:
        md = render(results)
        print(md)
        if not a.no_save:
            OUT_DIR.mkdir(parents=True, exist_ok=True)
            fp = OUT_DIR / f"持有纪律-{datetime.now():%Y%m%d}.md"
            fp.write_text(md, encoding="utf-8")
            print(f"\n已保存：{fp}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
