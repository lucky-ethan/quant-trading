#!/usr/bin/env python3
"""波段策略的同尺检验：海龟 / 截面动量轮动

和短线研究（short_edge_study.py）用同一把尺子：
  - 信号日收盘 → 次日开盘执行
  - 成本 = 2×10bp 双边 + 2×0.10×ATR 滑点（动量轮动用 2×10bp，无 ATR 滑点，标注更宽松）
  - 分标的、分年看稳定性；和买入持有 / SPY 对比
  - 通过门槛：n≥30 且 胜率≥55% 且 平均收益>0（仅对逐笔策略）

用法：
    python3 swing_edge_study.py --watchlist all
    python3 swing_edge_study.py --symbols NVDA.US AAPL.US --json
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

# --- 跨 skill 路径引导 ---
import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _bootstrap as _bs
_bs.ensure_paths("research", _Path(__file__).resolve().parent.parent)
# --- end ---

import numpy as np
import pandas as pd

import backtest as bt
import backtest_strategies as bs
import indicators as ind
from data_adapter import DataError, completed_bars, get_provider
from strategies import trend

OUT_DIR = Path.home() / "work" / "AI量化" / "策略研究"
COST_BP = 10
SLIP_ATR = 0.10


def _ret(a, b):
    return (a / b - 1) * 100 if b else float("nan")


def _summ(rets: list[float]) -> dict:
    if not rets:
        return {"n": 0}
    r = np.array(rets, dtype=float)
    return {"n": len(r), "win_rate": round(float((r > 0).mean()) * 100, 1),
            "mean": round(float(r.mean()), 2), "median": round(float(np.median(r)), 2),
            "worst": round(float(r.min()), 2)}


# ---------------------------------------------------------------- 海龟

def turtle_trades(df: pd.DataFrame, sym: str, cost_bp: float = COST_BP,
                  slip_atr: float = SLIP_ATR) -> list[dict]:
    """信号日收盘定信号 → 次日开盘进出。返回逐笔交易（扣成本）。"""
    e = ind.enrich(df)
    sig = trend.turtle_signals(df, symbol=sym)["signal"].values
    n = len(sig)
    trades = []
    inpos, entry, entry_i, atr0 = False, 0.0, 0, 0.0
    for i in range(n):
        if not inpos and sig[i] == 1:
            if i + 1 >= n:
                break
            entry, entry_i = float(e["open"].iloc[i + 1]), i + 1
            a = float(e["atr"].iloc[i]) if pd.notna(e["atr"].iloc[i]) else np.nan
            inpos, atr0 = True, a if np.isfinite(a) else entry * 0.02
        elif inpos and sig[i] == 0:
            exit_px = float(e["open"].iloc[i + 1]) if i + 1 < n else float(e["close"].iloc[i])
            cost_pct = 2 * cost_bp / 100 + 2 * slip_atr * (atr0 / entry * 100)
            trades.append({"symbol": sym, "entry_date": str(e.index[entry_i])[:10],
                           "exit_date": str(e.index[i + 1 if i + 1 < n else i])[:10],
                           "hold_days": i - entry_i, "entry": round(entry, 2),
                           "exit": round(exit_px, 2),
                           "ret": round((exit_px / entry - 1) * 100 - cost_pct, 2),
                           "year": str(e.index[entry_i])[:4]})
            inpos = False
    if inpos:
        exit_px = float(e["close"].iloc[-1])
        cost_pct = 2 * cost_bp / 100 + 2 * slip_atr * (atr0 / entry * 100)
        trades.append({"symbol": sym, "entry_date": str(e.index[entry_i])[:10],
                       "exit_date": "open", "hold_days": n - 1 - entry_i,
                       "entry": round(entry, 2), "exit": round(exit_px, 2),
                       "ret": round((exit_px / entry - 1) * 100 - cost_pct, 2),
                       "year": str(e.index[entry_i])[:4]})
    return trades


def turtle_study(symbols: list[str], provider) -> dict:
    per_sym, all_trades, hold_all = {}, [], []
    for sym in symbols:
        try:
            df = completed_bars(provider.kline(sym, "day", 1000))
        except DataError:
            continue
        tr = turtle_trades(df, sym)
        per_sym[sym] = _summ([t["ret"] for t in tr])
        all_trades += tr
        hold_all.append(_ret(float(df["close"].iloc[-1]), float(df["close"].iloc[0])))
    by_year = {}
    for t in all_trades:
        by_year.setdefault(t["year"], []).append(t["ret"])
    holds = [t["hold_days"] for t in all_trades]
    rets = np.array([t["ret"] for t in all_trades], dtype=float) if all_trades else np.array([])
    wins = rets[rets > 0]
    losses = rets[rets <= 0]
    pf = round(float(wins.sum() / abs(losses.sum())), 2) if len(losses) and losses.sum() != 0 else None
    exp = round(float(rets.mean()), 2) if len(rets) else None
    return {
        "pooled": _summ([t["ret"] for t in all_trades]),
        "profit_factor": pf,
        "expectancy_pct": exp,
        "avg_win": round(float(wins.mean()), 2) if len(wins) else None,
        "avg_loss": round(float(losses.mean()), 2) if len(losses) else None,
        "avg_hold_days": round(float(np.mean(holds)), 1) if holds else None,
        "median_hold_days": round(float(np.median(holds)), 1) if holds else None,
        "by_symbol": per_sym,
        "by_year": {y: _summ(v) for y, v in sorted(by_year.items())},
        "buyhold_mean_pct": round(float(np.mean(hold_all)), 1) if hold_all else None,
        "cost": {"cost_bp_each_side": COST_BP, "slip_atr": SLIP_ATR},
        "trades": len(all_trades),
    }


# ---------------------------------------------------------------- 动量轮动

def _yearly(eq: pd.Series, capital: float) -> dict:
    yr, prev = {}, capital
    for y in sorted(set(eq.index.year)):
        sub = eq[eq.index.year == y]
        if len(sub) == 0:
            continue
        yr[str(y)] = round((sub.iloc[-1] / prev - 1) * 100, 2)
        prev = sub.iloc[-1]
    return yr


def momentum_study(symbols: list[str], provider, top_n: int = 3,
                   lookback: int = 20, rebalance_days: int = 21,
                   with_slip: bool = True) -> dict:
    panel, atrs = {}, []
    for sym in symbols:
        try:
            df = completed_bars(provider.kline(sym, "day", 1000))
        except DataError:
            continue
        panel[sym] = df["close"]
        e = ind.enrich(df)
        atrs.append(float((e["atr"] / e["close"] * 100).dropna().median()))
    p = pd.DataFrame(panel).sort_index()
    avg_atr_pct = float(np.mean(atrs)) if atrs else 0.0
    # 每边滑点 = 0.10×ATR% → 换算成 bp：0.10×ATR% = 10×ATR% bp
    slip_bp = round(SLIP_ATR * avg_atr_pct * 100, 1) if with_slip else 0.0
    eff_cost = round(COST_BP + slip_bp, 1)
    r = bs.rotation(p, lookback=lookback, top_n=top_n, rebalance_days=rebalance_days,
                    capital=100_000, cost_bp=eff_cost, ma_filter=200)
    if "error" in r:
        return {"error": r["error"]}
    eq = r["equity"]
    yr = _yearly(eq, 100_000.0)
    tr = r["trades"]

    # 基准：等权买入持有（同一 panel 窗口）
    px0 = p.ffill().iloc[0].dropna()
    px1 = p.ffill().iloc[-1].reindex(px0.index)
    ew_total = round(float((px1 / px0 - 1).mean() * 100), 1)

    # 输入快照指纹 + 窗口稳健性（2026-12-30：复现性）
    # 1000 根日线是滚动窗口：每天跑起点都不同。固定日历锚之后结果只应因「少掉最早几笔」而小幅变化，
    # 把偏移 0/5/10/15 根的 CAGR/Sharpe 列出来，一眼看出结论是否依赖窗口。
    import hashlib
    data_hash = hashlib.sha1(p.round(4).to_csv().encode()).hexdigest()[:12]
    robust = []
    for k in (0, 5, 10, 15):
        sub = p.iloc[k:]
        if len(sub) < 260:
            continue
        rr = bs.rotation(sub, lookback=lookback, top_n=top_n, rebalance_days=rebalance_days,
                         capital=100_000, cost_bp=eff_cost, ma_filter=200)
        if "error" in rr:
            continue
        robust.append({"offset": k, "start": str(sub.index[0])[:10],
                       "cagr_pct": rr["metrics"].get("cagr_pct"),
                       "sharpe": rr["metrics"].get("sharpe"),
                       "max_drawdown_pct": rr["metrics"].get("max_drawdown_pct")})

    return {
        "metrics": r["metrics"],
        "by_year": yr,
        "trades_summary": _summ([t["ret_pct"] for t in tr]),
        "rebalances": r.get("rebalances", 0),
        "schedule": r.get("schedule"),
        "window": {"start": str(p.index[0])[:10], "end": str(p.index[-1])[:10], "bars": int(len(p))},
        "data_hash": data_hash,
        "robustness": robust,
        "benchmark": {"equal_weight_buyhold_pct": ew_total,
                      "start": str(p.index[0])[:10], "end": str(p.index[-1])[:10]},
        "assumptions": {"lookback": lookback, "top_n": top_n, "rebalance_days": rebalance_days,
                        "ma_filter": 200, "cost_bp_each_side": eff_cost,
                        "avg_atr_pct": round(avg_atr_pct, 2), "slip_bp_each_side": slip_bp,
                        "note": "成本含 0.10×ATR 滑点（按池子平均 ATR% 折算）"},
    }


# ---------------------------------------------------------------- 输出

def render(res: dict) -> str:
    L = ["# 波段策略同尺检验（海龟 / 动量轮动）", "",
         "> 尺子与短线研究一致：信号日收盘 → 次日开盘；成本 2×10bp + 2×0.10ATR 滑点；",
         "> 分标的/分年看稳定性。**样本 <30 只看方向，不下结论。**", ""]

    t = res.get("turtle")
    if t:
        p = t["pooled"]
        L += ["## 一、海龟（20 日突破 + ADX≥20 + 10 日低/2ATR 止损）", ""]
        L.append(f"合并：n={p.get('n')}，胜率 {p.get('win_rate')}%，平均 {p.get('mean')}%，中位 {p.get('median')}%，"
                 f"平均持仓 {t['avg_hold_days']} 交易日（中位 {t['median_hold_days']}）")
        L.append(f"同期买入持有均值：{t.get('buyhold_mean_pct')}%")
        L.append("")
        L.append("| 标的 | n | 胜率 | 平均 | 中位 | 最差 |")
        L.append("|---|---|---|---|---|---|")
        for s, v in t["by_symbol"].items():
            L.append(f"| {s} | {v.get('n', 0)} | {v.get('win_rate', '—')}% | {v.get('mean', '—')}% | "
                     f"{v.get('median', '—')}% | {v.get('worst', '—')}% |")
        L.append("")
        L.append("按年份：" + "；".join(f"{y} n={v['n']} 均{v.get('mean')}%" for y, v in t["by_year"].items()))
        L.append("")

    m = res.get("momentum")
    if m and "metrics" in m:
        mm = m["metrics"]
        L += ["## 二、截面动量轮动（20 日动量 / 前 3 / 21 日调仓 / MA200 过滤）", ""]
        L.append(f"总收益 {mm.get('total_return_pct')}% ｜ 年化 {mm.get('cagr_pct')}% ｜ 最大回撤 "
                 f"{mm.get('max_drawdown_pct')}% ｜ Sharpe {mm.get('sharpe')} ｜ 交易 {mm.get('trades')} 笔")
        L.append(f"逐笔胜率 {mm.get('win_rate_pct')}%，盈亏比 {mm.get('profit_factor')}，期望 {mm.get('expectancy_usd')}$")
        L.append("")
        L.append("按年：" + "；".join(f"{y} {v}%" for y, v in m["by_year"].items()))
        L.append("")
        bm = m.get("benchmark") or {}
        asm = m.get("assumptions") or {}
        L.append(f"基准：等权买入持有 {bm.get('equal_weight_buyhold_pct')}%（{bm.get('start')} → {bm.get('end')}）；"
                 f"成本口径：每边 {asm.get('cost_bp_each_side')}bp（含 ATR 滑点 {asm.get('slip_bp_each_side')}bp，"
                 f"池均 ATR {asm.get('avg_atr_pct')}%）")
        w = m.get("window") or {}
        L.append(f"调仓日程：{m.get('schedule')} ｜ 数据窗口 {w.get('start')} → {w.get('end')}（{w.get('bars')} 根）"
                 f" ｜ 面板指纹 `{m.get('data_hash')}`")
        rb = m.get("robustness") or []
        if rb:
            cg = [x["cagr_pct"] for x in rb if x.get("cagr_pct") is not None]
            sh = [x["sharpe"] for x in rb if x.get("sharpe") is not None]
            L.append(f"窗口稳健性（起点后移 {', '.join(str(x['offset']) for x in rb)} 根）："
                     f"年化 {min(cg):.2f}%–{max(cg):.2f}% ｜ Sharpe {min(sh):.2f}–{max(sh):.2f}")
        L.append("")

    # 门槛：胜率门槛只适用于均值回归；趋势类看期望/盈亏比/分年
    L += ["## 三、门槛检查", "",
          "### 胜率门槛（n≥30 且 胜率≥55% 且 平均>0）——只适用于均值回归类", "",
          "| 策略 | n | 胜率 | 平均 | 通过 |", "|---|---|---|---|---|"]
    if t:
        p = t["pooled"]
        ok = p.get("n", 0) >= 30 and p.get("win_rate", 0) >= 55 and p.get("mean", 0) > 0
        L.append(f"| 海龟 | {p.get('n', 0)} | {p.get('win_rate', '—')}% | {p.get('mean', '—')}% | {'✅' if ok else '❌'} |")
    if m and "metrics" in m:
        mm = m["metrics"]
        ok = mm.get("trades", 0) >= 30 and mm.get("win_rate_pct", 0) >= 55 and mm.get("cagr_pct", 0) > 0
        L.append(f"| 动量轮动 | {mm.get('trades', 0)} | {mm.get('win_rate_pct', '—')}% | 年化 {mm.get('cagr_pct', '—')}% | "
                 f"{'✅' if ok else '❌'} |")
    L += ["", "### 趋势类门槛（期望>0 且 盈亏比≥1.3 且 分年不塌）——趋势系统的正确尺子", ""]
    if t:
        L.append(f"- 海龟：每笔期望 {t.get('expectancy_pct')}% ｜ PF {t.get('profit_factor')} ｜ "
                 f"平均盈利 {t.get('avg_win')}% / 平均亏损 {t.get('avg_loss')}% ｜ "
                 f"vs 买入持有均值 {t.get('buyhold_mean_pct')}%")
    if m and "metrics" in m:
        mm = m["metrics"]
        _bm = (m.get("benchmark") or {}).get("equal_weight_buyhold_pct")
        L.append(f"- 动量轮动：年化 {mm.get('cagr_pct')}% ｜ PF {mm.get('profit_factor')} ｜ "
                 f"Sharpe {mm.get('sharpe')} ｜ 最大回撤 {mm.get('max_drawdown_pct')}% ｜ "
                 f"区间收益 {mm.get('total_return_pct')}%（同期等权买入持有 {_bm}%）")
    L += ["", "> 趋势系统的低胜率是**结构性的**（靠大盈利笔覆盖多次小亏），不能用 55% 胜率去卡它；"
          "反之，均值回归系统才看胜率。", ""]
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser(description="波段策略同尺检验")
    ap.add_argument("--symbols", nargs="*", default=None)
    ap.add_argument("--watchlist", default="all")
    ap.add_argument("--universe", default=None, choices=["watchlist", "sector", "core", "defensive", "all"],
                    help="用哪个池子（默认 watchlist）")
    ap.add_argument("--no-turtle", action="store_true", dest="no_turtle",
                    help="只跑动量轮动（宽池子时省时间）")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    p = get_provider()
    root = _bs.find_root(Path(__file__).resolve().parent.parent)
    uni_cfg = (root / "quant-workflow" / "config" / "universe.json") if root else None

    def _uni(name: str) -> list[str]:
        if args.symbols:
            return args.symbols
        if name == "watchlist":
            cfg = (root / "quant-workflow" / "config" / "watchlist.json") if root else None
            out = []
            if cfg and cfg.exists():
                data = json.loads(cfg.read_text(encoding="utf-8"))
                for g in (data.get("groups") or {}).values():
                    out += list((g.get("symbols") or {}).keys())
            return out
        if uni_cfg and uni_cfg.exists():
            data = json.loads(uni_cfg.read_text(encoding="utf-8"))
            if name == "sector":
                return list(data.get("sector", {}).keys())
            if name == "core":
                return list(data.get("core", []))
            if name == "defensive":
                return list(data.get("defensive", []))
            if name == "all":
                return list(dict.fromkeys(list(data.get("core", [])) + list(data.get("sector", {}).keys())
                                          + list(data.get("defensive", []))))
        return []

    res = {}
    if not args.no_turtle:
        res["turtle"] = turtle_study(_uni(args.universe or "watchlist"), p)
    res["momentum"] = momentum_study(_uni(args.universe or "watchlist"), p)
    res["universe"] = args.universe or "watchlist"
    md = render(res)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2, default=str))
    else:
        print(md)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    fp = OUT_DIR / f"波段策略检验-{res.get('universe', 'watchlist')}-{datetime.now():%Y%m%d}.md"
    fp.write_text(md, encoding="utf-8")
    print(f"\n已保存：{fp}")


if __name__ == "__main__":
    main()
