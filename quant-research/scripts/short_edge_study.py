#!/usr/bin/env python3
"""短线优势研究（P0）：先测量，再决定接入哪个 setup

回答三个问题（全部用观察池 4 年日线，不猜）：
  1. **PEAD**：财报 surprise（实际 EPS vs 预期）× 发布后 1/3/5 日超额（相对 SPY）
     数据：Longbridge finance-calendar report（含 actual_eps / estimate_eps，可回溯多个季度）
  2. **超跌反弹 pullback / 突破 breakout**：按「独立事件」去重后的 5 日收益（ATR 滑点成本）
  3. **缺口 gap**：跳空后 3 日回补率、跳空当日开盘→收盘、之后 1/3 日延续

用法：
    python3 short_edge_study.py --watchlist all --years 4
    python3 short_edge_study.py --symbols NVDA.US AVGO.US --years 3 --json
    python3 short_edge_study.py --no-pead        # 跳过财报（财报接口慢）

⚠️ 结论只代表 4 年样本的统计，且样本常 <30；不是「能赚钱」的承诺。
"""
from __future__ import annotations

import argparse
import json
import re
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

import indicators as ind
from data_adapter import DataError, completed_bars, get_provider
from strategies import short_term as stm

OUT_DIR = Path.home() / "work" / "AI量化" / "策略研究"
WINDOWS = (1, 3, 5)
COST_BP = 10            # 单边 10bp
SLIP_ATR = 0.10         # 滑点 = 0.10 × ATR（按 ATR% 计，不用固定 10bp）


# ---------------------------------------------------------------- 公共

def _ret(a: float, b: float) -> float:
    return (a / b - 1) * 100 if b else float("nan")


def _summ(rets: list[float]) -> dict:
    if not rets:
        return {"n": 0}
    r = np.array(rets, dtype=float)
    return {"n": len(r), "win_rate": round(float((r > 0).mean()) * 100, 1),
            "mean": round(float(r.mean()), 2), "median": round(float(np.median(r)), 2),
            "worst": round(float(r.min()), 2)}


def _parse_ymd(s: str) -> str | None:
    m = re.match(r"(\d{4})[.\-/](\d{2})[.\-/](\d{2})", str(s))
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)}" if m else None


def _index_date(idx, d: str) -> int:
    return [str(x)[:10] for x in idx].index(d)


# ---------------------------------------------------------------- ① PEAD

def fetch_earnings(provider, sym: str, start: str, end: str) -> list[dict]:
    """历史财报事件（含 actual/estimate EPS）。"""
    try:
        raw = provider._run(["finance-calendar", "report", "--symbol", sym,
                             "--start", start, "--end", end])
    except Exception:
        return []
    out = []
    for block in (raw.get("list") or []):
        for info in (block.get("infos") or []):
            if info.get("symbol") not in (None, sym):
                continue
            d = _parse_ymd(info.get("date", ""))
            if not d:
                continue
            kv = {x.get("type"): x.get("value") for x in (info.get("data_kv") or [])}
            try:
                est = float(kv.get("estimate_eps"))
                act = float(kv.get("actual_eps"))
            except (TypeError, ValueError):
                continue
            surprise = (act - est) / abs(est) * 100 if est else float("nan")
            out.append({"symbol": sym, "date": d, "session": str(info.get("date_type", "")),
                        "eps_est": est, "eps_act": act, "surprise_pct": round(surprise, 2),
                        "est_rev": kv.get("estimate_revenue"), "act_rev": kv.get("actual_revenue")})
    return out


def pead_study(symbols: list[str], provider, years: int, spy: pd.DataFrame) -> dict:
    end = datetime.now().strftime("%Y-%m-%d")
    start = f"{datetime.now().year - years}-01-01"
    events = []
    spy_c = {str(x)[:10]: float(c) for x, c in zip(spy.index, spy["close"])}
    for sym in symbols:
        evs = fetch_earnings(provider, sym, start, end)
        if not evs:
            continue
        df = completed_bars(provider.kline(sym, "day", 1000))
        dates = [str(x)[:10] for x in df.index]
        for e in evs:
            session = e["session"].lower()
            # Post → 反应日 = 财报日之后的第一个交易日；Pre/Before → 当天
            try:
                if "post" in session or "after" in session:
                    idx0 = next(i for i, d in enumerate(dates) if d > e["date"])
                else:
                    idx0 = next(i for i, d in enumerate(dates) if d >= e["date"])
            except StopIteration:
                continue
            if idx0 < 1 or idx0 + max(WINDOWS) - 1 >= len(df):
                continue
            base_d = dates[idx0 - 1]
            base_px = float(df["close"].iloc[idx0 - 1])
            spy_base = spy_c.get(base_d)
            rec = {**e, "t0": dates[idx0]}
            for w in WINDOWS:
                px = float(df["close"].iloc[idx0 + w - 1])
                rec[f"ret{w}"] = round(_ret(px, base_px), 2)
                sd = dates[idx0 + w - 1]
                sp = spy_c.get(sd)
                rec[f"ex{w}"] = round(_ret(px, base_px) - _ret(sp, spy_base), 2) if (sp and spy_base) else None
            events.append(rec)

    def bucket(s: float) -> str:
        if s != s:      # nan
            return "unknown"
        return "beat" if s >= 2 else ("miss" if s <= -2 else "inline")

    groups: dict[str, list[dict]] = {}
    for e in events:
        groups.setdefault(bucket(e["surprise_pct"]), []).append(e)

    res = {"events": len(events), "by_surprise": {}}
    for g, evs in groups.items():
        row = {"n": len(evs)}
        for w in WINDOWS:
            row[f"ret{w}"] = _summ([e[f"ret{w}"] for e in evs if e.get(f"ret{w}") is not None])
            row[f"ex{w}"] = _summ([e[f"ex{w}"] for e in evs if e.get(f"ex{w}") is not None])
        res["by_surprise"][g] = row

    # 按标的看 beat 的 5 日超额（样本是否稳定）
    by_sym = {}
    for e in events:
        if bucket(e["surprise_pct"]) != "beat":
            continue
        by_sym.setdefault(e["symbol"], []).append(e.get("ex5"))
    res["beat_by_symbol"] = {s: _summ([x for x in v if x is not None]) for s, v in by_sym.items()}
    res["samples"] = [{k: e[k] for k in ("symbol", "date", "t0", "surprise_pct", "ret1", "ex1", "ex5")}
                      for e in events[-40:]]
    return res


# ---------------------------------------------------------------- ② pullback / breakout（去重 + 滑点）

def setup_trades(df: pd.DataFrame, name: str, max_hold: int = 5, k_stop: float = 1.5,
                 dedupe_days: int = 5, slip_atr: float = SLIP_ATR,
                 cost_bp: float = COST_BP) -> list[dict]:
    e = ind.enrich(df)
    n = len(e)
    trades, last_hit = [], -10 ** 9
    for i in range(50, n - 1):
        row = e.iloc[i]
        if name == "pullback":
            hit = (pd.notna(row["ma200"]) and row["close"] > row["ma200"]
                   and pd.notna(row["rsi2"]) and row["rsi2"] < 10
                   and (row["close"] / e["close"].iloc[i - 1] - 1) * 100 > -8)
        else:
            hit = (pd.notna(row["dc_up20"]) and row["close"] > row["dc_up20"]
                   and pd.notna(row["vol_ma20"]) and row["volume"] >= 1.2 * row["vol_ma20"]
                   and pd.notna(row["adx"]) and row["adx"] >= 18
                   and pd.notna(row["ma20"]) and row["close"] > row["ma20"])
        if not hit:
            continue
        if i - last_hit < dedupe_days:      # 同一段行情的连续命中 → 只算一次
            continue
        last_hit = i
        atr_v = float(row["atr"]) if pd.notna(row["atr"]) else np.nan
        entry = float(e["open"].iloc[i + 1])
        stop = entry - k_stop * atr_v if np.isfinite(atr_v) else np.nan
        end = min(i + 1 + max_hold, n - 1)
        window = e.iloc[i + 1:end + 1]
        stopped = bool(np.isfinite(stop) and (window["low"].values <= stop).any())
        exit_px = stop if stopped else float(e["close"].iloc[end])
        slip_pct = slip_atr * (atr_v / entry * 100) if np.isfinite(atr_v) else 0.0
        cost_pct = 2 * cost_bp / 100 + 2 * slip_pct      # 单边成本 + 单边滑点，买卖各一次
        ret = (exit_px / entry - 1) * 100 - cost_pct
        trades.append({"date": str(e.index[i])[:10], "year": str(e.index[i])[:4],
                       "entry": round(entry, 2), "stopped": stopped, "ret": round(ret, 2),
                       "cost_pct": round(cost_pct, 3)})
    return trades


def setup_study(symbols: list[str], provider, years: int) -> dict:
    out = {}
    for name in ("pullback", "breakout"):
        per_sym, all_trades = {}, []
        for sym in symbols:
            try:
                df = completed_bars(provider.kline(sym, "day", 1000))
            except DataError:
                continue
            tr = setup_trades(df, name, dedupe_days=5)
            per_sym[sym] = _summ([t["ret"] for t in tr])
            all_trades += tr
        by_year = {}
        for t in all_trades:
            by_year.setdefault(t["year"], []).append(t["ret"])
        out[name] = {"pooled": _summ([t["ret"] for t in all_trades]),
                     "by_symbol": per_sym,
                     "by_year": {y: _summ(v) for y, v in sorted(by_year.items())},
                     "n_stop": sum(1 for t in all_trades if t["stopped"]),
                     "n_total": len(all_trades),
                     "assumptions": {"dedupe_days": 5, "max_hold": 5, "k_stop": 1.5,
                                     "cost_bp_each_side": COST_BP, "slip_atr": SLIP_ATR}}
    return out


# ---------------------------------------------------------------- ③ gap 研究

def gap_study(symbols: list[str], provider, min_gap: float = 0.5) -> dict:
    up, down = [], []
    for sym in symbols:
        try:
            df = completed_bars(provider.kline(sym, "day", 1000))
        except DataError:
            continue
        n = len(df)
        for i in range(1, n - 2):
            prev_c = float(df["close"].iloc[i - 1])
            o = float(df["open"].iloc[i])
            gap = (o / prev_c - 1) * 100
            if abs(gap) < min_gap:
                continue
            fill = False
            for k in range(i, min(i + 3, n)):
                if gap > 0 and float(df["low"].iloc[k]) <= prev_c:
                    fill = True
                if gap < 0 and float(df["high"].iloc[k]) >= prev_c:
                    fill = True
            intraday = _ret(float(df["close"].iloc[i]), o)            # 开盘→收盘
            fwd1 = _ret(float(df["close"].iloc[i + 1]), float(df["close"].iloc[i]))
            fwd3 = _ret(float(df["close"].iloc[min(i + 3, n - 1)]), float(df["close"].iloc[i]))
            rec = {"symbol": sym, "date": str(df.index[i])[:10], "gap": round(gap, 2),
                   "fill3": fill, "intraday": round(intraday, 2),
                   "fwd1": round(fwd1, 2), "fwd3": round(fwd3, 2)}
            (up if gap > 0 else down).append(rec)

    def agg(rows):
        if not rows:
            return {"n": 0}
        return {"n": len(rows),
                "fill3_rate": round(sum(r["fill3"] for r in rows) / len(rows) * 100, 1),
                "intraday": _summ([r["intraday"] for r in rows]),
                "fwd1": _summ([r["fwd1"] for r in rows]),
                "fwd3": _summ([r["fwd3"] for r in rows])}
    return {"gap_up": agg(up), "gap_down": agg(down), "min_gap_pct": min_gap}


# ---------------------------------------------------------------- 输出

def render(res: dict) -> str:
    L = ["# 短线优势研究（P0）", "", "> 口径：观察池 4 年日线；信号日收盘命中 → 次日开盘入场；",
         "> 5 日持有或先触 1.5ATR 止损；成本 = 2×10bp + 2×0.10ATR；事件按 5 日去重。",
         "> **统计不是承诺**：n<30 只看方向，不下结论。", ""]

    if res.get("pead"):
        p = res["pead"]
        L += ["## 一、PEAD（财报 surprise → 未来 1/3/5 日超额）", ""]
        L.append(f"共 {p['events']} 个财报事件（有实际 vs 预期 EPS）")
        L.append("")
        L.append("| surprise 分组 | n | 1日超额 | 3日超额 | 5日超额 | 5日胜率 |")
        L.append("|---|---|---|---|---|---|")
        for g, row in p["by_surprise"].items():
            e1, e3, e5 = row.get("ex1", {}), row.get("ex3", {}), row.get("ex5", {})
            L.append(f"| {g} | {row['n']} | {e1.get('mean', '—')} | {e3.get('mean', '—')} | "
                     f"{e5.get('mean', '—')} | {e5.get('win_rate', '—')}% |")
        L.append("")
        L.append("**beat 按标的（5 日超额）**：" + "；".join(
            f"{s}: n={v.get('n')} 均值 {v.get('mean')}%" for s, v in p["beat_by_symbol"].items()))
        L.append("")

    if res.get("setups"):
        L += ["## 二、超跌反弹 / 突破（去重后）", ""]
        for name, d in res["setups"].items():
            po = d["pooled"]
            L.append(f"### {name}：合并 n={po.get('n', 0)}，胜率 {po.get('win_rate', '—')}%，"
                     f"平均 {po.get('mean', '—')}%，中位 {po.get('median', '—')}%")
            if d.get("n_total"):
                L.append(f"（止损触发 {d['n_stop']}/{d['n_total']}）")
            L.append("")
            L.append("按标的：" + "；".join(f"{s} n={v.get('n')} 胜率{v.get('win_rate')}% 均{v.get('mean')}%"
                                        for s, v in d["by_symbol"].items()))
            L.append("")
            L.append("按年份：" + "；".join(f"{y} n={v.get('n')} 均{v.get('mean')}%" for y, v in d["by_year"].items()))
            L.append("")

    if res.get("gap"):
        g = res["gap"]
        L += ["## 三、缺口（|gap| ≥ 0.5%）", ""]
        for k, lab in (("gap_up", "跳空高开"), ("gap_down", "跳空低开")):
            x = g[k]
            if not x.get("n"):
                continue
            L.append(f"- {lab}：n={x['n']}，3 日回补率 {x['fill3_rate']}%，开盘→收盘均值 "
                     f"{x['intraday']['mean']}%（胜率 {x['intraday']['win_rate']}%），"
                     f"次日 {x['fwd1']['mean']}%，3 日 {x['fwd3']['mean']}%")
        L.append("")

    # 通过门槛
    L += ["## 四、门槛检查（n≥30 且 胜率≥55% 且 均值>0）", ""]
    L.append("| 候选 | n | 胜率 | 均值 | 通过 |")
    L.append("|---|---|---|---|---|")
    if res.get("setups"):
        for name, d in res["setups"].items():
            po = d["pooled"]
            ok = (po.get("n", 0) >= 30 and po.get("win_rate", 0) >= 55 and po.get("mean", 0) > 0)
            L.append(f"| {name} | {po.get('n', 0)} | {po.get('win_rate', '—')}% | {po.get('mean', '—')}% | "
                     f"{'✅' if ok else '❌'} |")
    if res.get("pead"):
        for g, row in res["pead"]["by_surprise"].items():
            e5 = row.get("ex5", {})
            ok = (e5.get("n", 0) >= 30 and e5.get("win_rate", 0) >= 55 and e5.get("mean", 0) > 0)
            L.append(f"| PEAD-{g} | {e5.get('n', 0)} | {e5.get('win_rate', '—')}% | "
                     f"{e5.get('mean', '—')}% | {'✅' if ok else '❌'} |")
    L.append("")
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser(description="短线优势研究 P0")
    ap.add_argument("--symbols", nargs="*", default=None)
    ap.add_argument("--watchlist", default="all")
    ap.add_argument("--years", type=int, default=4)
    ap.add_argument("--no-pead", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    p = get_provider()
    if args.symbols:
        syms = args.symbols
    else:
        root = _bs.find_root(Path(__file__).resolve().parent.parent)
        cfg = (root / "quant-workflow" / "config" / "watchlist.json") if root else None
        syms = []
        if cfg and cfg.exists():
            data = json.loads(cfg.read_text(encoding="utf-8"))
            for g in (data.get("groups") or {}).values():
                syms += list((g.get("symbols") or {}).keys())

    spy = completed_bars(p.kline("SPY.US", "day", 1000))
    res = {}
    if not args.no_pead:
        res["pead"] = pead_study(syms, p, args.years, spy)
    res["setups"] = setup_study(syms, p, args.years)
    res["gap"] = gap_study(syms, p)

    md = render(res)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2, default=str))
    else:
        print(md)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    fp = OUT_DIR / f"短线优势研究-{datetime.now():%Y%m%d}.md"
    fp.write_text(md, encoding="utf-8")
    print(f"\n已保存：{fp}")


if __name__ == "__main__":
    main()
