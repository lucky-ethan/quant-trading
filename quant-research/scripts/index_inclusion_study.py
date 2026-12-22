#!/usr/bin/env python3
"""指数纳入事件研究（Index Inclusion Event Study）—— 把 n=1 的「V 型假设」放到 n≈40 上检验

样本：Nasdaq-100 2023–2026 年全部新增成分（年度调整 + 季度替换 + Fast Entry），
      来自 Nasdaq 官方新闻稿（2026-12-23 检索）；SPLK（已退市）剔除，VRT（未核实）剔除。
口径：
  - 生效日（effective，开盘前）= T 日；基金通常在 T-1 收盘买入（与 ANT 案例一致）
  - 事件日 T：open / high / low / close 相对 T-1 收盘
  - 关键量：gap、盘中最低、close_pos=(close−low)/(high−low)（>0.5 收在上半 = V 型）、
    T 日收益、T+1..5 相对 SPY 超额、T-1→T+5 超额（卖事实）
  - 基线：同一批标的全历史交易日的 close_pos 分布，用于对照

用法：
    python3 index_inclusion_study.py
    python3 index_inclusion_study.py --json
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

OUT_DIR = Path.home() / "work" / "AI量化" / "策略研究"

# (symbol, effective_date, name, kind)  kind: annual / quarterly / fast_entry
EVENTS = [
    # 2023
    ("GEHC.US", "2023-06-07", "GE HealthCare", "quarterly"),
    ("ON.US", "2023-06-20", "onsemi", "quarterly"),
    ("TTD.US", "2023-07-17", "The Trade Desk", "quarterly"),
    ("CDW.US", "2023-12-18", "CDW", "annual"),
    ("CCEP.US", "2023-12-18", "Coca-Cola Europacific Partners", "annual"),
    ("DASH.US", "2023-12-18", "DoorDash", "annual"),
    ("MDB.US", "2023-12-18", "MongoDB", "annual"),
    ("ROP.US", "2023-12-18", "Roper Technologies", "annual"),
    ("TTWO.US", "2023-12-18", "Take-Two", "annual"),
    # 2024
    ("LIN.US", "2024-03-18", "Linde", "quarterly"),
    ("ARM.US", "2024-06-24", "Arm Holdings", "quarterly"),
    ("SMCI.US", "2024-07-22", "Super Micro", "quarterly"),
    ("APP.US", "2024-11-18", "AppLovin", "quarterly"),
    ("PLTR.US", "2024-12-23", "Palantir", "annual"),
    ("MSTR.US", "2024-12-23", "MicroStrategy", "annual"),
    ("AXON.US", "2024-12-23", "Axon", "annual"),
    # 2025
    ("SHOP.US", "2025-05-19", "Shopify", "quarterly"),
    ("TRI.US", "2025-07-28", "Thomson Reuters", "quarterly"),
    ("ALNY.US", "2025-12-22", "Alnylam", "annual"),
    ("FER.US", "2025-12-22", "Ferrovial", "annual"),
    ("INSM.US", "2025-12-22", "Insmed", "annual"),
    ("MPWR.US", "2025-12-22", "Monolithic Power", "annual"),
    ("STX.US", "2025-12-22", "Seagate", "annual"),
    ("WDC.US", "2025-12-22", "Western Digital", "annual"),
    # 2026
    ("WMT.US", "2026-01-20", "Walmart", "quarterly"),
    ("SNDK.US", "2026-04-20", "Sandisk", "quarterly"),
    ("ALAB.US", "2026-06-22", "Astera Labs", "quarterly"),
    ("CRWV.US", "2026-06-22", "CoreWeave", "quarterly"),
    ("NBIS.US", "2026-06-22", "Nebius", "quarterly"),
    ("RKLB.US", "2026-06-22", "Rocket Lab", "quarterly"),
    ("TER.US", "2026-06-22", "Teradyne", "quarterly"),
    ("SPCX.US", "2026-07-07", "SpaceX", "fast_entry"),
    ("ANT.US", "2026-12-21", "Anthropic", "fast_entry"),
    ("GM.US", "2026-12-21", "General Motors", "annual"),
    ("HLT.US", "2026-12-21", "Hilton", "annual"),
    ("KMB.US", "2026-12-21", "Kimberly-Clark", "annual"),
    ("MDLN.US", "2026-12-21", "Medline", "annual"),
]


def _dates(df: pd.DataFrame) -> list[str]:
    return [str(x)[:10] for x in df.index]


def _pct(a: float, b: float):
    return (a / b - 1) * 100 if b else np.nan


def analyze(symbol: str, eff: str, df: pd.DataFrame, spy: dict) -> dict | None:
    dates = _dates(df)
    idx = next((i for i, d in enumerate(dates) if d >= eff), None)
    if idx is None or idx < 6:
        return None
    c = df["close"].astype(float).values
    o = df["open"].astype(float).values
    h = df["high"].astype(float).values
    l = df["low"].astype(float).values
    prev = c[idx - 1]
    rng = h[idx] - l[idx]
    cp = (c[idx] - l[idx]) / rng if rng > 0 else np.nan
    t0 = dates[idx]
    t_prev = dates[idx - 1]

    def excess(n: int) -> float:
        """T 到 T+n 相对 SPY 的超额（%）。"""
        if idx + n >= len(df):
            return np.nan
        s0, s1 = spy.get(t0), spy.get(dates[idx + n])
        if not s0 or not s1:
            return np.nan
        return _pct(c[idx + n], c[idx]) - _pct(s1, s0)

    # T-1 → T+5 相对 SPY（卖事实）
    sell = np.nan
    if idx + 5 < len(df) and spy.get(t_prev) and spy.get(dates[idx + 5]):
        sell = _pct(c[idx + 5], prev) - _pct(spy[dates[idx + 5]], spy[t_prev])

    return {
        "symbol": symbol, "eff": eff, "t0": t0, "n_bars": len(df),
        "pre5": _pct(c[idx - 1], c[idx - 6]) if idx >= 6 else np.nan,
        "pre1": _pct(c[idx - 1], c[idx - 2]),
        "gap": _pct(o[idx], prev),
        "low_pct": _pct(l[idx], prev),
        "close_pos": cp,
        "ret0": _pct(c[idx], prev),
        "ex1": excess(1), "ex3": excess(3), "ex5": excess(5),
        "sell_news": sell,
    }


def _summary(x: pd.DataFrame) -> dict:
    if len(x) == 0:
        return {"n": 0}
    out = {"n": int(len(x))}
    for col, name in (("pre5", "pre5_pct"), ("pre1", "pre1_pct"), ("gap", "gap_pct"),
                      ("low_pct", "low_pct"), ("ret0", "ret0_pct"),
                      ("ex1", "ex1_pct"), ("ex3", "ex3_pct"), ("ex5", "ex5_pct"),
                      ("sell_news", "sell_news_pct")):
        s = x[col].dropna()
        out[name + "_mean"] = round(float(s.mean()), 2) if len(s) else None
        out[name + "_median"] = round(float(s.median()), 2) if len(s) else None
    out["close_pos_mean"] = round(float(x["close_pos"].mean()), 2)
    out["upper_half_pct"] = round(float((x["close_pos"] > 0.5).mean() * 100), 1)
    out["bottom_quarter_pct"] = round(float((x["close_pos"] < 0.25).mean() * 100), 1)
    out["next_win_pct"] = round(float((x["ex1"] > 0).mean() * 100), 1)
    out["ex5_win_pct"] = round(float((x["ex5"] > 0).mean() * 100), 1)
    return out


def study(provider=None) -> dict:
    p = provider or get_provider()
    spy_df = completed_bars(p.kline("SPY.US", "day", 1000))
    spy = {str(k)[:10]: float(v) for k, v in spy_df["close"].items()}

    rows, missing, cache = [], [], {}
    for sym, eff, name, kind in EVENTS:
        try:
            if sym not in cache:
                cache[sym] = completed_bars(p.kline(sym, "day", 1000))
            r = analyze(sym, eff, cache[sym], spy)
            if r is None:
                missing.append(f"{sym}({eff}) 数据不足")
                continue
            r.update({"name": name, "kind": kind})
            rows.append(r)
        except DataError as e:
            missing.append(f"{sym}: {str(e)[:40]}")

    if not rows:
        return {"error": "无可用事件", "missing": missing}

    E = pd.DataFrame(rows)

    # 基线：这批标的的全历史交易日 close_pos 分布
    base_cp = []
    for sym, df in cache.items():
        c = df["close"].astype(float)
        h = df["high"].astype(float)
        l = df["low"].astype(float)
        rng = (h - l).replace(0, np.nan)
        base_cp.append(((c - l) / rng).dropna())
    base = pd.concat(base_cp) if base_cp else pd.Series(dtype=float)

    E["year"] = E["eff"].str.slice(0, 4)
    by_year = {y: _summary(E[E["year"] == y]) for y in sorted(E["year"].unique())}

    return {
        "generated": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "n_events": int(len(E)),
        "missing": missing,
        "events": E.round(2).to_dict(orient="records"),
        "all": _summary(E),
        "annual": _summary(E[E["kind"] == "annual"]),
        "non_annual": _summary(E[E["kind"] != "annual"]),
        "by_year": by_year,
        "baseline": {
            "n_days": int(len(base)),
            "close_pos_mean": round(float(base.mean()), 2),
            "upper_half_pct": round(float((base > 0.5).mean() * 100), 1),
            "bottom_quarter_pct": round(float((base < 0.25).mean() * 100), 1),
        },
    }


def _fmt(x, suffix: str = "%", nd: int = 1) -> str:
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
    L = [f"# 指数纳入事件研究（{res['generated']}）", "",
         f"样本：Nasdaq-100 2023–2026 新增成分 **{res['n_events']} 个**（剔除 {len(res['missing'])} 个）",
         "口径：生效日=T（开盘前）；基金通常在 T-1 收盘买入；超额=相对 SPY", ""]
    cols = [("all", "全部"), ("annual", "年度调整（12月）"), ("non_annual", "季度/快速纳入")]
    L += ["## 汇总", "",
          "| 组 | n | pre5 | pre1 | gap | 盘中最低 | close_pos | 收在上半 | 收在底部25% | T日 | 超额+1 | 超额+5 | 卖事实(T-1→T+5) |",
          "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for k, lab in cols:
        g = res[k]
        L.append(f"| {lab} | {g['n']} | {_fmt(g['pre5_pct_mean'], '%', 2)} | {_fmt(g['pre1_pct_mean'], '%', 2)} | "
                 f"{_fmt(g['gap_pct_mean'], '%', 2)} | {_fmt(g['low_pct_mean'], '%', 2)} | {g['close_pos_mean']} | "
                 f"{g['upper_half_pct']}% | {g['bottom_quarter_pct']}% | {_fmt(g['ret0_pct_mean'], '%', 2)} | "
                 f"{_fmt(g['ex1_pct_mean'], '%', 2)} | {_fmt(g['ex5_pct_mean'], '%', 2)} | {_fmt(g['sell_news_pct_mean'], '%', 2)} |")
    b = res["baseline"]
    L += ["", f"基线（同批标的 {b['n_days']} 个交易日）：close_pos 均值 {b['close_pos_mean']}，"
              f"收在上半 {b['upper_half_pct']}%，收在底部25% {b['bottom_quarter_pct']}%", ""]

    if res.get("by_year"):
        L += ["## 分年稳定性", "",
              "| 年份 | n | T日 | 超额+1 | 超额+5 | 卖事实(T-1→T+5) | 收在上半 | 盘中最低 |",
              "|---|---|---|---|---|---|---|---|"]
        for y, g in res["by_year"].items():
            L.append(f"| {y} | {g['n']} | {_fmt(g['ret0_pct_mean'], '%', 2)} | {_fmt(g['ex1_pct_mean'], '%', 2)} | "
                     f"{_fmt(g['ex5_pct_mean'], '%', 2)} | {_fmt(g['sell_news_pct_mean'], '%', 2)} | "
                     f"{g['upper_half_pct']}% | {_fmt(g['low_pct_mean'], '%', 2)} |")
        L.append("")

    L += ["## 逐事件明细", "",
          "| 生效日 | 标的 | 类型 | gap | 盘中低 | close_pos | T日 | 超额+1 | 超额+5 | 卖事实 |",
          "|---|---|---|---|---|---|---|---|---|---|"]
    for r in res["events"]:
        L.append(f"| {r['eff']} | {r['symbol']} | {r['kind']} | {_fmt(r['gap'])} | {_fmt(r['low_pct'])} | "
                 f"{r['close_pos']:.2f} | {_fmt(r['ret0'])} | {_fmt(r['ex1'])} | {_fmt(r['ex5'])} | "
                 f"{_fmt(r['sell_news'])} |")
    if res["missing"]:
        L += ["", "剔除/缺失：", "  · " + "；".join(res["missing"])]
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser(description="Nasdaq-100 纳入事件研究")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--no-save", action="store_true", dest="no_save")
    a = ap.parse_args()
    res = study()
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=2, default=str))
    else:
        print(render(res))
    if not a.no_save and "error" not in res:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        fp = OUT_DIR / f"指数纳入事件研究-{datetime.now():%Y%m%d}.md"
        fp.write_text(render(res), encoding="utf-8")
        if not a.json:
            print(f"\n已保存：{fp}")


if __name__ == "__main__":
    main()
