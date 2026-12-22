#!/usr/bin/env python3
"""S&P 500 纳入事件研究（Index Inclusion Event Study · S&P 500）

目的：用同一把尺子，在另一批「被动资金事件」上检验「卖事实」是否跨指数成立。
样本：S&P 500 2023–2026 全部新增成分（来自 S&P Dow Jones Indices 公告 / 公开整理），
      n≈60（分拆/新上市首日无前史的会被自动剔除）。
口径与 NDX 研究一致：生效日=T；基金在 T-1 收盘买入；超额=相对 SPY。

用法：
    python3 sp500_inclusion_study.py
    python3 sp500_inclusion_study.py --json
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path

import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _bootstrap as _bs
_bs.ensure_paths("research", _Path(__file__).resolve().parent.parent)

import numpy as np
import pandas as pd

import index_inclusion_study as ndx
from data_adapter import DataError, completed_bars, get_provider

OUT_DIR = Path.home() / "work" / "AI量化" / "策略研究"

# (symbol, effective_date, name, kind)  kind: rebalance / other
EVENTS = [
    # 2023
    ("GEHC.US", "2023-01-04", "GE HealthCare", "other"),
    ("BG.US", "2023-03-15", "Bunge", "other"),
    ("PODD.US", "2023-03-15", "Insulet", "other"),
    ("FICO.US", "2023-03-20", "Fair Isaac", "rebalance"),
    ("AXON.US", "2023-05-04", "Axon", "other"),
    ("PANW.US", "2023-06-20", "Palo Alto Networks", "rebalance"),
    ("KVUE.US", "2023-08-25", "Kenvue", "other"),
    ("BX.US", "2023-09-18", "Blackstone", "rebalance"),
    ("ABNB.US", "2023-09-18", "Airbnb", "rebalance"),
    ("VLTO.US", "2023-10-02", "Veralto", "other"),
    ("LULU.US", "2023-10-18", "Lululemon", "other"),
    ("HUBB.US", "2023-10-18", "Hubbell", "other"),
    ("UBER.US", "2023-12-18", "Uber", "rebalance"),
    ("JBL.US", "2023-12-18", "Jabil", "rebalance"),
    ("BLDR.US", "2023-12-18", "Builders FirstSource", "rebalance"),
    # 2024
    ("SMCI.US", "2024-03-18", "Super Micro", "rebalance"),
    ("DECK.US", "2024-03-18", "Deckers", "rebalance"),
    ("SOLV.US", "2024-04-01", "Solventum", "other"),
    ("GEV.US", "2024-04-02", "GE Vernova", "other"),
    ("VST.US", "2024-05-08", "Vistra", "other"),
    ("KKR.US", "2024-06-24", "KKR", "rebalance"),
    ("CRWD.US", "2024-06-24", "CrowdStrike", "rebalance"),
    ("GDDY.US", "2024-06-24", "GoDaddy", "rebalance"),
    ("PLTR.US", "2024-09-23", "Palantir", "rebalance"),
    ("DELL.US", "2024-09-23", "Dell", "rebalance"),
    ("ERIE.US", "2024-09-23", "Erie Indemnity", "rebalance"),
    ("AMTM.US", "2024-09-30", "Amentum", "other"),
    ("TPL.US", "2024-11-26", "Texas Pacific Land", "other"),
    ("APO.US", "2024-12-23", "Apollo Global", "rebalance"),
    ("WDAY.US", "2024-12-23", "Workday", "rebalance"),
    ("LII.US", "2024-12-23", "Lennox International", "rebalance"),
    # 2025
    ("DASH.US", "2025-03-24", "DoorDash", "rebalance"),
    ("TKO.US", "2025-03-24", "TKO Group", "rebalance"),
    ("WSM.US", "2025-03-24", "Williams-Sonoma", "rebalance"),
    ("EXE.US", "2025-03-24", "Expand Energy", "rebalance"),
    ("COIN.US", "2025-05-19", "Coinbase", "other"),
    ("DDOG.US", "2025-07-09", "Datadog", "other"),
    ("TTD.US", "2025-07-18", "The Trade Desk", "other"),
    ("XYZ.US", "2025-07-23", "Block", "other"),
    ("IBKR.US", "2025-08-28", "Interactive Brokers", "other"),
    ("APP.US", "2025-09-22", "AppLovin", "rebalance"),
    ("HOOD.US", "2025-09-22", "Robinhood", "rebalance"),
    ("EME.US", "2025-09-22", "Emcor", "rebalance"),
    ("SOLS.US", "2025-10-30", "Solstice Advanced Materials", "other"),
    ("Q.US", "2025-11-03", "Qnity Electronics", "other"),
    ("SNDK.US", "2025-11-28", "Sandisk", "other"),
    ("ARES.US", "2025-12-11", "Ares Management", "other"),
    ("CRH.US", "2025-12-22", "CRH", "rebalance"),
    ("CVNA.US", "2025-12-22", "Carvana", "rebalance"),
    ("FIX.US", "2025-12-22", "Comfort Systems", "rebalance"),
    # 2026
    ("CIEN.US", "2026-02-09", "Ciena", "other"),
    ("VRT.US", "2026-03-23", "Vertiv", "rebalance"),
    ("LITE.US", "2026-03-23", "Lumentum", "rebalance"),
    ("COHR.US", "2026-03-23", "Coherent", "rebalance"),
    ("SATS.US", "2026-03-23", "EchoStar", "rebalance"),
    ("CASY.US", "2026-04-09", "Casey's", "other"),
    ("VEEV.US", "2026-05-07", "Veeva", "other"),
    ("FDXF.US", "2026-06-01", "FedEx Freight", "other"),
    ("MRVL.US", "2026-06-22", "Marvell", "rebalance"),
    ("FLEX.US", "2026-06-22", "Flex", "rebalance"),
    ("HONA.US", "2026-06-29", "Honeywell Aerospace", "other"),
    ("FERG.US", "2026-08-05", "Ferguson", "other"),
    ("RDDT.US", "2026-08-18", "Reddit", "other"),
    ("BE.US", "2026-09-21", "Bloom Energy", "rebalance"),
    ("P.US", "2026-09-21", "Everpure", "rebalance"),
    ("ILMN.US", "2026-09-21", "Illumina", "rebalance"),
    ("VYLR.US", "2026-10-01", "Vylor", "other"),
    ("TWLO.US", "2026-10-06", "Twilio", "other"),
    ("OKTA.US", "2026-11-04", "Okta", "other"),
    ("SN.US", "2026-12-02", "SharkNinja", "other"),
    ("RKT.US", "2026-12-04", "Rocket Companies", "other"),
    ("LNG.US", "2026-12-21", "Cheniere", "rebalance"),
    ("ROIV.US", "2026-12-21", "Roivant", "rebalance"),
]


def study(provider=None) -> dict:
    p = provider or get_provider()
    spy_df = completed_bars(p.kline("SPY.US", "day", 1000))
    spy = {str(k)[:10]: float(v) for k, v in spy_df["close"].items()}
    rows, missing, cache = [], [], {}
    for sym, eff, name, kind in EVENTS:
        try:
            if sym not in cache:
                cache[sym] = completed_bars(p.kline(sym, "day", 1000))
            r = ndx.analyze(sym, eff, cache[sym], spy)
            if r is None:
                missing.append(f"{sym}({eff}) 前史不足")
                continue
            r.update({"name": name, "kind": kind})
            rows.append(r)
        except DataError as e:
            missing.append(f"{sym}: {str(e)[:40]}")
    if not rows:
        return {"error": "无可用事件", "missing": missing}

    E = pd.DataFrame(rows)
    E["year"] = E["eff"].str.slice(0, 4)
    base = []
    for sym, df in cache.items():
        c = df["close"].astype(float)
        h = df["high"].astype(float)
        l = df["low"].astype(float)
        rng = (h - l).replace(0, np.nan)
        base.append(((c - l) / rng).dropna())
    b = pd.concat(base)

    return {
        "generated": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "n_events": int(len(E)), "missing": missing,
        "events": E.round(2).to_dict(orient="records"),
        "all": ndx._summary(E),
        "rebalance": ndx._summary(E[E["kind"] == "rebalance"]),
        "other": ndx._summary(E[E["kind"] == "other"]),
        "by_year": {y: ndx._summary(E[E["year"] == y]) for y in sorted(E["year"].unique())},
        "baseline": {"n_days": int(len(b)), "close_pos_mean": round(float(b.mean()), 2),
                     "upper_half_pct": round(float((b > 0.5).mean() * 100), 1),
                     "bottom_quarter_pct": round(float((b < 0.25).mean() * 100), 1)},
    }


def render(res: dict) -> str:
    if "error" in res:
        return f"❌ {res['error']}"
    L = [f"# S&P 500 纳入事件研究（{res['generated']}）", "",
         f"样本：S&P 500 2023–2026 新增成分 **{res['n_events']} 个**（前史不足剔除 {len(res['missing'])} 个）",
         "口径：生效日=T（开盘前）；基金通常在 T-1 收盘买入；超额=相对 SPY", "",
         "| 组 | n | pre5 | pre1 | gap | 盘中最低 | close_pos | 收上半 | 收底部25% | T日 | 超额+1 | 超额+5 | 卖事实(T-1→T+5) |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for k, lab in (("all", "全部"), ("rebalance", "季度再平衡"), ("other", "并购/分拆等")):
        g = res[k]
        if not g.get("n"):
            continue
        L.append(f"| {lab} | {g['n']} | {ndx._fmt(g['pre5_pct_mean'])} | {ndx._fmt(g['pre1_pct_mean'])} | "
                 f"{ndx._fmt(g['gap_pct_mean'])} | {ndx._fmt(g['low_pct_mean'])} | {g['close_pos_mean']} | "
                 f"{g['upper_half_pct']}% | {g['bottom_quarter_pct']}% | {ndx._fmt(g['ret0_pct_mean'])} | "
                 f"{ndx._fmt(g['ex1_pct_mean'])} | {ndx._fmt(g['ex5_pct_mean'])} | {ndx._fmt(g['sell_news_pct_mean'])} |")
    b = res["baseline"]
    L += ["", f"基线（同批标的 {b['n_days']} 个交易日）：close_pos 均值 {b['close_pos_mean']}，"
              f"收在上半 {b['upper_half_pct']}%，收在底部25% {b['bottom_quarter_pct']}%", "",
          "## 分年稳定性", "",
          "| 年份 | n | T日 | 超额+5 | 卖事实(T-1→T+5) | 收上半 | 盘中最低 |",
          "|---|---|---|---|---|---|---|"]
    for y, g in res["by_year"].items():
        L.append(f"| {y} | {g['n']} | {ndx._fmt(g['ret0_pct_mean'])} | {ndx._fmt(g['ex5_pct_mean'])} | "
                 f"{ndx._fmt(g['sell_news_pct_mean'])} | {g['upper_half_pct']}% | {ndx._fmt(g['low_pct_mean'])} |")
    L += ["", "## 逐事件明细", "",
          "| 生效日 | 标的 | 类型 | gap | 盘中低 | close_pos | T日 | 超额+1 | 超额+5 | 卖事实 |",
          "|---|---|---|---|---|---|---|---|---|---|"]
    for r in res["events"]:
        L.append(f"| {r['eff']} | {r['symbol']} | {r['kind']} | {ndx._fmt(r['gap'], '%', 1)} | {ndx._fmt(r['low_pct'], '%', 1)} | "
                 f"{r['close_pos']:.2f} | {ndx._fmt(r['ret0'], '%', 1)} | {ndx._fmt(r['ex1'], '%', 1)} | "
                 f"{ndx._fmt(r['ex5'], '%', 1)} | {ndx._fmt(r['sell_news'], '%', 1)} |")
    if res["missing"]:
        L += ["", "剔除：", "  · " + "；".join(res["missing"])]
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser(description="S&P 500 纳入事件研究")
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
        fp = OUT_DIR / f"SP500纳入事件研究-{datetime.now():%Y%m%d}.md"
        fp.write_text(render(res), encoding="utf-8")
        if not a.json:
            print(f"\n已保存：{fp}")


if __name__ == "__main__":
    main()
