#!/usr/bin/env python3
"""财报日事件研究（Earnings Event Study）—— 「类似事件」的第二个样本类

为什么：指数纳入的 n=37 只是「被动资金事件」；事件驱动还有一类更常见的类似事件——
财报/指引。用同一把尺子（事件日 close_pos / gap / low / T 日 / 相对 SPY 超额）量一量：
  - 财报反应日是否更容易 V 型（收在上半）？
  - 财报后是否有漂移（T→T+5 超额）或「卖事实」（T-1→T+5 超额）？
  - 超预期(beat) vs 不及预期(miss) 的反应差异？

样本：观察池 11 只 × 2023–2026 全部财报日（`finance-calendar report` 历史，含 actual/estimate EPS）
用法：
    python3 earnings_event_study.py
    python3 earnings_event_study.py --symbols NVDA.US AVGO.US --json
"""
from __future__ import annotations

import argparse
import json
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

from data_adapter import DataError, completed_bars, get_provider
from short_edge_study import fetch_earnings

OUT_DIR = Path.home() / "work" / "AI量化" / "策略研究"
START = "2023-01-01"


def _dates(df: pd.DataFrame) -> list[str]:
    return [str(x)[:10] for x in df.index]


def _pct(a: float, b: float) -> float:
    return (a / b - 1) * 100 if b else np.nan


def _watchlist() -> list[str]:
    root = _bs.find_root(Path(__file__).resolve().parent.parent)
    cfg = (root / "quant-workflow" / "config" / "watchlist.json") if root else None
    out: list[str] = []
    if cfg and cfg.exists():
        data = json.loads(cfg.read_text(encoding="utf-8"))
        for g in (data.get("groups") or {}).values():
            out += list((g.get("symbols") or {}).keys())
    return out


def analyze(sym: str, ev: dict, df: pd.DataFrame, spy: dict) -> dict | None:
    dates = _dates(df)
    sess = str(ev.get("session", "")).lower()
    try:
        if "post" in sess or "after" in sess:
            idx = next(i for i, d in enumerate(dates) if d > ev["date"])
        else:
            idx = next(i for i, d in enumerate(dates) if d >= ev["date"])
    except StopIteration:
        return None
    if idx < 6 or idx >= len(df):
        return None
    c = df["close"].astype(float).values
    o = df["open"].astype(float).values
    h = df["high"].astype(float).values
    l = df["low"].astype(float).values
    prev = c[idx - 1]
    rng = h[idx] - l[idx]
    cp = (c[idx] - l[idx]) / rng if rng > 0 else np.nan
    t0 = dates[idx]

    def excess(n: int) -> float:
        if idx + n >= len(df):
            return np.nan
        s0, s1 = spy.get(t0), spy.get(dates[idx + n])
        if not s0 or not s1:
            return np.nan
        return _pct(c[idx + n], c[idx]) - _pct(s1, s0)

    return {
        "symbol": sym, "date": ev["date"], "t0": t0, "session": sess,
        "surprise": ev.get("surprise_pct", np.nan),
        "pre5": _pct(c[idx - 1], c[idx - 6]),
        "gap": _pct(o[idx], prev),
        "low_pct": _pct(l[idx], prev),
        "close_pos": cp,
        "ret0": _pct(c[idx], prev),
        "ex1": excess(1), "ex3": excess(3), "ex5": excess(5),
    }


def _summary(x: pd.DataFrame) -> dict:
    if len(x) == 0:
        return {"n": 0}
    out = {"n": int(len(x))}
    for col, name in (("pre5", "pre5_pct"), ("gap", "gap_pct"), ("low_pct", "low_pct"),
                      ("ret0", "ret0_pct"), ("ex1", "ex1_pct"), ("ex3", "ex3_pct"),
                      ("ex5", "ex5_pct")):
        s = x[col].dropna()
        out[name + "_mean"] = round(float(s.mean()), 2) if len(s) else None
        out[name + "_median"] = round(float(s.median()), 2) if len(s) else None
    out["close_pos_mean"] = round(float(x["close_pos"].mean()), 2)
    out["upper_half_pct"] = round(float((x["close_pos"] > 0.5).mean() * 100), 1)
    out["bottom_quarter_pct"] = round(float((x["close_pos"] < 0.25).mean() * 100), 1)
    out["ex1_win_pct"] = round(float((x["ex1"] > 0).mean() * 100), 1)
    out["ex5_win_pct"] = round(float((x["ex5"] > 0).mean() * 100), 1)
    return out


def study(symbols: list[str], provider=None) -> dict:
    p = provider or get_provider()
    spy_df = completed_bars(p.kline("SPY.US", "day", 1000))
    spy = {str(k)[:10]: float(v) for k, v in spy_df["close"].items()}

    end = datetime.now().strftime("%Y-%m-%d")
    rows, missing = [], []
    cache = {}
    for sym in symbols:
        try:
            if sym not in cache:
                cache[sym] = completed_bars(p.kline(sym, "day", 1000))
            evs = fetch_earnings(p, sym, START, end)
            for ev in evs:
                r = analyze(sym, ev, cache[sym], spy)
                if r is None:
                    continue
                rows.append(r)
        except DataError as e:
            missing.append(f"{sym}: {str(e)[:40]}")

    if not rows:
        return {"error": "无可用财报事件", "missing": missing}
    E = pd.DataFrame(rows)
    E["year"] = E["t0"].str.slice(0, 4)

    # 基线 close_pos
    base = []
    for sym, df in cache.items():
        c = df["close"].astype(float)
        h = df["high"].astype(float)
        l = df["low"].astype(float)
        rng = (h - l).replace(0, np.nan)
        base.append(((c - l) / rng).dropna())
    b = pd.concat(base) if base else pd.Series(dtype=float)

    beat = E[E["surprise"] >= 0]
    miss = E[E["surprise"] < 0]
    return {
        "generated": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "n_events": int(len(E)), "n_symbols": len(cache), "missing": missing,
        "all": _summary(E), "beat": _summary(beat), "miss": _summary(miss),
        "by_year": {y: _summary(E[E["year"] == y]) for y in sorted(E["year"].unique())},
        "baseline": {"n_days": int(len(b)), "close_pos_mean": round(float(b.mean()), 2),
                     "upper_half_pct": round(float((b > 0.5).mean() * 100), 1),
                     "bottom_quarter_pct": round(float((b < 0.25).mean() * 100), 1)},
        "events": E.round(2).to_dict(orient="records"),
    }


def _fmt(x, suffix: str = "%", nd: int = 2) -> str:
    if x is None:
        return "—"
    try:
        if np.isnan(float(x)):
            return "—"
    except (TypeError, ValueError):
        return "—"
    return f"{float(x):+.{nd}f}{suffix}"


def render(res: dict) -> str:
    if "error" in res:
        return f"❌ {res['error']}"
    L = [f"# 财报日事件研究（{res['generated']}）", "",
         f"样本：{res['n_symbols']} 只标的 × 2023–2026 财报日 **{res['n_events']} 个**（剔除 {len(res['missing'])} 只）",
         "口径：财报反应日=T（盘后→次日 / 盘前→当日）；超额=相对 SPY", "",
         "| 组 | n | gap | 盘中最低 | close_pos | 收上半 | 收底部25% | T日 | 超额+1 | 超额+3 | 超额+5 | 超额+5 胜率 |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for k, lab in (("all", "全部"), ("beat", "超预期"), ("miss", "不及预期")):
        g = res[k]
        if not g.get("n"):
            continue
        L.append(f"| {lab} | {g['n']} | {_fmt(g['gap_pct_mean'])} | {_fmt(g['low_pct_mean'])} | "
                 f"{g['close_pos_mean']} | {g['upper_half_pct']}% | {g['bottom_quarter_pct']}% | "
                 f"{_fmt(g['ret0_pct_mean'])} | {_fmt(g['ex1_pct_mean'])} | {_fmt(g['ex3_pct_mean'])} | "
                 f"{_fmt(g['ex5_pct_mean'])} | {g['ex5_win_pct']}% |")
    b = res["baseline"]
    L += ["", f"基线（同批标的 {b['n_days']} 个交易日）：close_pos 均值 {b['close_pos_mean']}，"
              f"收在上半 {b['upper_half_pct']}%，收在底部25% {b['bottom_quarter_pct']}%", "",
          "## 分年", "",
          "| 年份 | n | T日 | 超额+5 | 收上半 | 盘中最低 |",
          "|---|---|---|---|---|---|"]
    for y, g in res["by_year"].items():
        L.append(f"| {y} | {g['n']} | {_fmt(g['ret0_pct_mean'])} | {_fmt(g['ex5_pct_mean'])} | "
                 f"{g['upper_half_pct']}% | {_fmt(g['low_pct_mean'])} |")
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser(description="财报日事件研究（类似事件样本）")
    ap.add_argument("--symbols", nargs="*", default=None)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--no-save", action="store_true", dest="no_save")
    a = ap.parse_args()
    syms = a.symbols or _watchlist()
    res = study(syms)
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=2, default=str))
    else:
        print(render(res))
    if not a.no_save and "error" not in res:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        fp = OUT_DIR / f"财报日事件研究-{datetime.now():%Y%m%d}.md"
        fp.write_text(render(res), encoding="utf-8")
        if not a.json:
            print(f"\n已保存：{fp}")


if __name__ == "__main__":
    main()
