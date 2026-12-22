#!/usr/bin/env python3
"""事件驱动基线概率（Event Base Rate）—— 先测「V 型」有多常见，再谈规则

背景（2026-12-23）：
  事件驱动手册来自 **n=1**（ANT 12-21：开 150.56 → 低 136.66 → 收 148.50，V 型）。
  一个样本什么也证明不了。先拿现有日线算「炸坑后收在上半」的基础概率：

  close_pos = (close − low) / (high − low)：
    > 0.5  = 收在上半（V 型 / 收回去）
    < 0.25 = 收在底部（单边下跌）

  分组（以 T-1 收盘为基准）：
    all            全部交易日
    low≤-1ATR      盘中跌破 前收 − 1×ATR（"炸坑"）
    gap≤-2%        开盘跳空 ≤ −2%
    gap≤-5%        开盘跳空 ≤ −5%（近似隔夜事件）
    gap≤-2% & 破ATR
    破ATR 未跳空

用法：
    python3 event_base_rate.py --watchlist all
    python3 event_base_rate.py --symbols NVDA.US AAPL.US --json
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

import indicators as ind
from data_adapter import DataError, completed_bars, get_provider

OUT_DIR = Path.home() / "work" / "AI量化" / "策略研究"

GROUPS = [
    ("all", "全部交易日"),
    ("gap_dn", "开盘跳空 ≤ −2%"),
    ("gap_dn5", "开盘跳空 ≤ −5%（隔夜事件）"),
    ("flush", "盘中跌破 前收 − 1×ATR"),
    ("gap_flush", "跳空 ≤ −2% 且 盘中破 −1ATR"),
    ("flush_only", "破 −1ATR 但未跳空"),
]


def build_frame(df: pd.DataFrame) -> pd.DataFrame:
    """给日线加事件标签列：gap / close_pos / 是否破ATR。"""
    e = ind.enrich(df).copy()
    e["prev_close"] = e["close"].shift(1)
    e["gap"] = e["open"] / e["prev_close"] - 1
    rng = (e["high"] - e["low"]).replace(0, np.nan)
    e["close_pos"] = (e["close"] - e["low"]) / rng
    e["is_flush"] = e["low"] <= e["prev_close"] - e["atr"]
    e["is_gap_dn"] = e["gap"] <= -0.02
    e["is_gap_dn5"] = e["gap"] <= -0.05
    e["next_ret"] = e["close"].shift(-1) / e["close"] - 1
    return e.dropna(subset=["atr", "close_pos", "prev_close"])


def _stats(x: pd.DataFrame) -> dict:
    if len(x) == 0:
        return {"n": 0}
    return {
        "n": int(len(x)),
        "upper_half_pct": round(float((x["close_pos"] > 0.5).mean() * 100), 1),
        "bottom_quarter_pct": round(float((x["close_pos"] < 0.25).mean() * 100), 1),
        "close_pos_mean": round(float(x["close_pos"].mean()), 2),
        "day_ret_mean_pct": round(float((x["close"] / x["prev_close"] - 1).mean() * 100), 2),
        "next_ret_mean_pct": round(float(x["next_ret"].mean() * 100), 2),
        "next_win_pct": round(float((x["next_ret"] > 0).mean() * 100), 1),
    }


def summarize(frame: pd.DataFrame) -> dict:
    masks = {
        "all": pd.Series(True, index=frame.index),
        "gap_dn": frame["is_gap_dn"],
        "gap_dn5": frame["is_gap_dn5"],
        "flush": frame["is_flush"],
        "gap_flush": frame["is_gap_dn"] & frame["is_flush"],
        "flush_only": frame["is_flush"] & ~frame["is_gap_dn"],
    }
    return {k: _stats(frame[m]) for k, m in masks.items()}


def base_rates(symbols: list[str], provider=None) -> dict:
    p = provider or get_provider()
    frames, skipped = [], []
    for s in symbols:
        try:
            df = completed_bars(p.kline(s, "day", 1000))
            frames.append(build_frame(df))
        except DataError:
            skipped.append(s)
    if not frames:
        return {"error": "无可用标的"}
    allf = pd.concat(frames, ignore_index=True)
    return {"symbols": len(frames), "skipped": skipped, "observations": int(len(allf)),
            "groups": summarize(allf)}


def render(res: dict) -> str:
    if "error" in res:
        return f"❌ {res['error']}"
    L = [f"# 事件驱动基线概率（{datetime.now():%Y-%m-%d}）", "",
         f"- 标的数：{res['symbols']}（跳过 {len(res.get('skipped', []))}）｜观测：{res['observations']} 个「标的×日」",
         "- 口径：`close_pos = (close−low)/(high−low)`；>0.5 = 收在上半（V 型），<0.25 = 收在底部（单边）",
         "- 基准：T-1 收盘；ATR=14 日 Wilder", "",
         "| 分组 | n | 收在上半 | 收在底部25% | 收盘位置均值 | 当日涨跌均值 | 次日均值 | 次日胜率 |",
         "|---|---|---|---|---|---|---|---|"]
    for key, label in GROUPS:
        g = res["groups"].get(key) or {}
        if not g.get("n"):
            L.append(f"| {label} | 0 | — | — | — | — | — | — |")
            continue
        L.append(f"| {label} | {g['n']} | {g['upper_half_pct']}% | {g['bottom_quarter_pct']}% | "
                 f"{g['close_pos_mean']} | {g['day_ret_mean_pct']:+.2f}% | "
                 f"{g['next_ret_mean_pct']:+.2f}% | {g['next_win_pct']}% |")
    L += ["", "> 读法：V 型（收在上半）只是概率；若「炸坑日」收在上半 ≈ 50%，说明 V 型与单边各一半 → "
          "不能把 V 型当规律。事件驱动规则只能解决「执行/阈值」，方向与形态仍要靠统计验证。"]
    return "\n".join(L)


def _watchlist() -> list[str]:
    root = _bs.find_root(Path(__file__).resolve().parent.parent)
    cfg = (root / "quant-workflow" / "config" / "watchlist.json") if root else None
    out: list[str] = []
    if cfg and cfg.exists():
        data = json.loads(cfg.read_text(encoding="utf-8"))
        for g in (data.get("groups") or {}).values():
            out += list((g.get("symbols") or {}).keys())
    return out


def main():
    ap = argparse.ArgumentParser(description="事件驱动基线概率：V 型到底多常见")
    ap.add_argument("--watchlist", default=None, help="观察池（all）")
    ap.add_argument("--symbols", nargs="*", default=None)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--no-save", action="store_true", dest="no_save")
    a = ap.parse_args()

    p = get_provider()
    syms = a.symbols or (_watchlist() if a.watchlist else None)
    if not syms:
        ap.error("给 --watchlist all 或 --symbols ...")
    res = base_rates(syms, p)
    md = render(res)
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(md)
    if not a.no_save and "error" not in res:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        fp = OUT_DIR / f"事件驱动基线-{datetime.now():%Y%m%d}.md"
        fp.write_text(md, encoding="utf-8")
        if not a.json:
            print(f"\n已保存：{fp}")


if __name__ == "__main__":
    main()
