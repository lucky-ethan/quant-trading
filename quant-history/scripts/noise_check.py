#!/usr/bin/env python3
"""噪音检测：数据层 + 信号层

回答一个问题：**这份数据/这个信号，值得信吗？**

只做检测与标注，不做判断——是否因此放弃交易，由人（或模型）决定。

用法：
    python3 noise_check.py --symbol NVDA.US
    python3 noise_check.py --symbol NVDA.US --json
    python3 noise_check.py --group ai_semis

检测项：
    数据层：跳空异常、插针、零成交量、价格逻辑错误、陈旧度
    信号层：量价背离、单日异常波动、指标临界值
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# --- 跨 skill 路径引导（勿删）---
import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _bootstrap as _bs
_bs.ensure_paths("history", _Path(__file__).resolve().parent.parent)
# --- end ---

import numpy as np
import pandas as pd

import indicators as ind
from data_adapter import DataError, completed_bars, get_provider


def _wf_config(name: str) -> Path:
    """quant-workflow/config 下的文件（随项目位置定位，不写死 ~/.workbuddy）。"""
    root = _bs.find_root(Path(__file__).resolve().parent.parent)
    if root is None:
        return Path(name)
    return root / "quant-workflow" / "config" / name


def check(provider, symbol: str) -> dict:
    out = {"symbol": symbol, "issues": [], "warnings": [], "ok": True}

    try:
        df = completed_bars(provider.kline(symbol, "day", 300))
    except DataError as e:
        out.update(ok=False, issues=[f"取数失败：{e}"])
        return out

    if len(df) < 60:
        out.update(ok=False, issues=[f"K线不足（{len(df)} 根）"])
        return out

    e = ind.enrich(df)
    atr = e["atr"].iloc[-1]
    atr = float(atr) if pd.notna(atr) else None

    # ---------- 数据层 ----------

    # 1) 价格逻辑：high >= max(open,close), low <= min(open,close)
    bad_hl = ((df["high"] < df[["open", "close"]].max(axis=1)) |
              (df["low"] > df[["open", "close"]].min(axis=1)))
    if bad_hl.any():
        out["issues"].append(f"OHLC 逻辑错误 {int(bad_hl.sum())} 处（high/low 与 open/close 矛盾）")

    # 2) 零成交量
    zero_vol = int((df["volume"] <= 0).sum())
    if zero_vol:
        out["issues"].append(f"零成交量 {zero_vol} 天")

    # 3) 异常跳空：|gap| > 3 ATR 且无前一日大波动解释
    if atr and atr > 0:
        gap = (df["open"] - df["close"].shift(1)).abs()
        big_gap = gap > 3 * atr
        if big_gap.any():
            idx = df.index[big_gap][-3:]
            out["warnings"].append(
                f"异常跳空 {int(big_gap.sum())} 次（>3 ATR），最近："
                + ", ".join(str(d.date()) for d in idx))

    # 4) 插针：单日 high-low 超过 5 ATR
    if atr and atr > 0:
        spike = (df["high"] - df["low"]) > 5 * atr
        if spike.any():
            out["warnings"].append(f"单日振幅 >5 ATR 共 {int(spike.sum())} 天（可能插针或异动）")

    # 5) 陈旧度
    out["bars"] = len(df)
    out["last_date"] = str(df.index[-1].date())

    # 6) 流动性
    if "turnover" in df.columns:
        avg_to = float(df["turnover"].tail(20).mean())
    else:
        avg_to = float((df["close"] * df["volume"]).tail(20).mean())
    out["avg_turnover_usd"] = round(avg_to)
    if avg_to < 20_000_000:
        out["issues"].append(f"日均成交额 {avg_to/1e6:.0f}M < 20M，流动性不足（信号易失真）")

    # ---------- 信号层 ----------

    close = e["close"]
    vol = e["volume"]

    # 7) 单日异常波动：|ret| > 5 倍日收益标准差
    ret = close.pct_change()
    sd = ret.tail(250).std()
    if sd and sd > 0:
        extreme = (ret.abs() > 5 * sd) & (ret.abs() > 0.03)
        if extreme.any():
            idx = ret.index[extreme][-3:]
            out["warnings"].append(
                f"单日异常波动 {int(extreme.sum())} 次（>5σ），最近："
                + ", ".join(str(d.date()) for d in idx)
                + "——检查是否为事件驱动（衰减后不应再作信号）")

    # 8) 量价背离：近 5 日涨但量缩
    if len(close) >= 25:
        r5 = close.iloc[-1] / close.iloc[-6] - 1
        v5 = vol.tail(5).mean()
        v20 = vol.tail(20).mean()
        if r5 > 0.03 and v20 > 0 and v5 / v20 < 0.8:
            out["warnings"].append(
                f"量价背离：5日涨 {r5*100:+.1f}% 但量能为 20 日均量的 {v5/v20:.0%}"
                "（上涨无量，持续性存疑）")
        if r5 < -0.03 and v20 > 0 and v5 / v20 < 0.8:
            out["warnings"].append(
                f"缩量下跌：5日跌 {r5*100:+.1f}%，量能仅 {v5/v20:.0%}"
                "（抛压可能衰竭，也可能是无人接盘）")

    # 9) 指标临界值（假精确）
    adx = float(e["adx"].iloc[-1]) if pd.notna(e["adx"].iloc[-1]) else None
    if adx is not None and 23 <= adx <= 27:
        out["warnings"].append(
            f"ADX={adx:.1f} 处于 25 临界区（±2），趋势/震荡判定不可靠，看变化方向")

    rsi = float(e["rsi14"].iloc[-1]) if pd.notna(e["rsi14"].iloc[-1]) else None
    if rsi is not None and (28 <= rsi <= 32 or 68 <= rsi <= 72):
        out["warnings"].append(
            f"RSI={rsi:.1f} 处于 30/70 临界区，信号强度弱")

    # 10) 涨跌幅与成交额同时异常 → 可能是调仓
    if len(df) >= 2 and atr and atr > 0:
        last_ret = float(df["close"].iloc[-1] / df["close"].iloc[-2] - 1)
        last_to = float(df["turnover"].iloc[-1]) if "turnover" in df.columns else None
        if last_to and avg_to > 0 and last_to > 2 * avg_to and abs(last_ret) > 0.03:
            out["warnings"].append(
                f"末日放量 {last_to/avg_to:.1f} 倍均量且波动 {last_ret*100:+.1f}%"
                "——可能是指数调仓/ETF 申赎，非主动判断")

    out["ok"] = len(out["issues"]) == 0
    out["grade"] = ("干净" if not out["issues"] and not out["warnings"]
                    else "可用（有警告）" if not out["issues"] else "不可信")
    return out


def main():
    ap = argparse.ArgumentParser(description="噪音检测")
    ap.add_argument("--symbol", default=None)
    ap.add_argument("--group", default=None, help="从 watchlist 读一组")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()

    if a.group:
        cfg = _wf_config("watchlist.json")
        try:
            d = json.loads(cfg.read_text(encoding="utf-8"))
        except Exception:
            print("读不到 watchlist", file=sys.stderr)
            return 2
        syms = []
        for gname, g in (d.get("groups") or {}).items():
            if a.group != "all" and gname != a.group:
                continue
            syms.extend((g.get("symbols") or {}).keys())
    elif a.symbol:
        syms = [a.symbol]
    else:
        print("给 --symbol 或 --group", file=sys.stderr)
        return 2

    p = get_provider()
    results = [check(p, s) for s in syms]

    if a.json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
        return 0

    print(f"# 噪音检测 · {len(results)} 个标的\n")
    for r in results:
        mark = {"干净": "✅", "可用（有警告）": "⚠️", "不可信": "🚫"}.get(r["grade"], "?")
        print(f"{mark} **{r['symbol']}**  {r['grade']}"
              f"  ({r.get('bars','?')} 根, 至 {r.get('last_date','?')}, "
              f"日均成交 {r.get('avg_turnover_usd',0)/1e6:.0f}M)")
        for i in r["issues"]:
            print(f"   🚫 {i}")
        for w in r["warnings"]:
            print(f"   ⚠️ {w}")
        if not r["issues"] and not r["warnings"]:
            print("   （无问题）")
        print()

    print("说明：检测结果只是「需要留意的点」，是否因此放弃交易由模型判断。")
    print("完整清单见 references/noise-detection.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
