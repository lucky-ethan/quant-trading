#!/usr/bin/env python3
"""短线持仓监控：止损 / 止盈 / 时间止损（只提示，不下单）

读 `quant-history` 的决策日志（journal）里 status=open 且 setup 为 pullback/breakout 的记录，
逐笔检查：
  - 自建仓日以来任意一根日线最低价 ≤ 止损  → 止损信号
  - 最高价 ≥ 2R 目标                        → 止盈信号
  - 最高价 ≥ 1R（未到 2R）                  → 提示可减半
  - 持仓交易日 ≥ horizon                     → 时间止损信号
  - 否则                                     → 继续持有

用法：
    python3 short_monitor.py        # 检查并输出信号
    python3 short_monitor.py --json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path as _Path

_sys = sys
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _bootstrap as _bs
_bs.ensure_paths("workflow", _Path(__file__).resolve().parent.parent)
# --- end ---

from data_adapter import DataError, completed_bars, get_provider

BASE = _Path(__file__).resolve().parent.parent
SETUP_HORIZON = ("pullback", "breakout")


def _journal():
    root = _bs.find_root(BASE)
    if root:
        p = root / "quant-history" / "scripts"
        if p.exists() and str(p) not in sys.path:
            sys.path.insert(0, str(p))
    import journal
    return journal


def _held_days(df, created: str) -> int:
    """建仓日之后已经收盘的交易日数"""
    idx = [str(x)[:10] for x in df.index]
    c = created[:10]
    return sum(1 for d in idx if d > c)


def check_positions(provider, j) -> list[dict]:
    rows = [r for r in j._load()
            if r.get("status") == "open" and r.get("setup") in SETUP_HORIZON
            and not r.get("exit_done")]
    out = []
    for r in rows:
        sym = r["symbol"]
        try:
            df = completed_bars(provider.kline(sym, "day", 200))
        except DataError as e:
            out.append({"id": r.get("id"), "symbol": sym, "action": "error", "note": f"取数失败 {e}"[:80]})
            continue
        if df.empty:
            continue
        last = df.iloc[-1]
        close = float(last["close"])
        created = str(r.get("created", ""))[:10]
        held = _held_days(df, created)
        horizon = int(r.get("horizon", 5))
        stop = float(r["stop"]) if r.get("stop") else None
        t1 = r.get("target_1r") or r.get("target")
        t1 = float(t1) if t1 else None
        t2 = r.get("target") or r.get("target_2r")
        t2 = float(t2) if t2 else None
        shares = int(r.get("shares") or 0)

        since = df[[str(x)[:10] > created for x in df.index]]
        lo = float(since["low"].min()) if len(since) else close
        hi = float(since["high"].max()) if len(since) else close

        action, note = "hold", ""
        if stop and lo <= stop:
            action, note = "exit", f"止损：建仓后最低 {lo:.2f} ≤ 止损 {stop:.2f}"
        elif t2 and hi >= t2:
            action, note = "exit", f"止盈 2R：最高 {hi:.2f} ≥ {t2:.2f}"
        elif held >= horizon:
            action, note = "exit", f"时间止损：已持有 {held} 个交易 ≥ {horizon}"
        elif t1 and hi >= t1:
            action, note = "trim", f"触及 1R {t1:.2f}（最高 {hi:.2f}）→ 可减半"
        else:
            note = f"持有中：第 {held}/{horizon} 日，现价 {close:.2f}"

        out.append({"id": r.get("id"), "symbol": sym, "setup": r.get("setup"), "shares": shares,
                    "entry": r.get("entry"), "stop": stop, "target_1r": t1, "target_2r": t2,
                    "close": round(close, 2), "held": held, "horizon": horizon,
                    "action": action, "note": note})
    return out


def main():
    ap = argparse.ArgumentParser(description="短线持仓监控（只提示，不下单）")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    j = _journal()
    p = get_provider()
    res = check_positions(p, j)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2, default=str))
        return
    if not res:
        print("没有未平仓的短线记录（journal 里 status=open 且 setup 为 pullback/breakout）")
        return
    print(f"{'id':18s} {'symbol':9s} {'action':5s} {'close':>8s} {'held':>5s} note")
    for r in res:
        print(f"{str(r.get('id','')):18s} {r.get('symbol',''):9s} {r.get('action',''):5s} "
              f"{r.get('close', 0):>8.2f} {r.get('held', 0):>5d} {r.get('note','')}")
    print("\n提示：exit/trim 仅为信号；是否执行、如何执行由你决定（本脚本不下单）。")


if __name__ == "__main__":
    main()
