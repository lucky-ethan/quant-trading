#!/usr/bin/env python3
"""交易日判断：美股（NYSE/NASDAQ）今天开不开盘

背景（2027-01-01）：每日 06:00 的例行任务在美股休市日（周末 + 美国法定假日，
如 1/1 元旦、7/4 独立日、感恩节、圣诞）也会跑——跑出来的是「没有新数据」的空日报，
最近就有 2027-01-01 那次 Longbridge 全挂的空白日报。

用法：
    python3 market_day.py            # 打印是否交易日 + 原因
    python3 market_day.py --json     # JSON（含上一交易日）
    if python3 market_day.py -q; then echo 开盘; else echo 休市; fi   # 退出码：0=交易日，1=休市

判定：优先用 pandas_market_calendars 的 NYSE 日历（库未装时退回内置 2026-2027 假日表 +
周末判断）。周末/假日 → 退出码 1，cron/自动任务可用 && 串起来：

    python3 market_day.py -q && python3 quant-workflow/scripts/run_daily.py --universe core
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

# 备用假日表（2026-2027 NYSE 全天休市日）——精度到「是否开市」，不含半日市
_FALLBACK_HOLIDAYS = {
    # 2026
    "2026-01-01", "2026-01-19", "2026-02-16", "2026-04-03", "2026-05-25",
    "2026-06-19", "2026-07-03", "2026-09-07", "2026-11-26", "2026-12-25",
    # 2027
    "2027-01-01", "2027-01-18", "2027-02-15", "2027-03-26", "2027-05-31",
    "2027-06-18", "2027-07-05", "2027-09-06", "2027-11-25", "2027-12-24",
}


def _nyse_days(start: date, end: date) -> set[date] | None:
    """用 pandas_market_calendars 取 NYSE 交易日集合；库不可用返回 None。"""
    try:
        import pandas_market_calendars as mcal
    except Exception:
        return None
    try:
        cal = mcal.get_calendar("NYSE")
        ds = cal.valid_days(start_date=start.isoformat(), end_date=end.isoformat())
        return {d.date() for d in ds}
    except Exception:
        return None


def is_trading_day(d: date | None = None, market: str = "US") -> tuple[bool, str]:
    """返回 (是否交易日, 原因)。market 目前只支持 US（NYSE/NASDAQ）。"""
    d = d or datetime.now(ZoneInfo("America/New_York")).date()
    if market.upper() != "US":
        return True, f"{market} 无内建日历，默认按交易日"

    if d.weekday() >= 5:
        return False, f"{d} 是周末（周{'一二三四五六日'[d.weekday()]}）→ 美股休市"

    days = _nyse_days(d, d)
    if days is not None:
        if d in days:
            return True, f"{d} 是 NYSE 交易日"
        return False, f"{d} 不在 NYSE 交易日历内（美国假日/休市）"

    if d.isoformat() in _FALLBACK_HOLIDAYS:
        return False, f"{d} 在美国假日表内（NYSE 休市）"
    return True, f"{d} 非周末非假日 → 按交易日处理（备用表）"


def prev_trading_day(d: date | None = None) -> date | None:
    """上一个 NYSE 交易日（用于「数据截止日」）。"""
    d = d or datetime.now(ZoneInfo("America/New_York")).date()
    start = date(d.year - 1, 12, 1)
    days = _nyse_days(start, d)
    if days is None:
        # 备用：逐日往前退，最多 14 天
        from datetime import timedelta
        x = d
        for _ in range(15):
            x -= timedelta(days=1)
            if x.weekday() < 5 and x.isoformat() not in _FALLBACK_HOLIDAYS:
                return x
        return None
    cand = [x for x in days if x < d]
    return max(cand) if cand else None


def main() -> int:
    ap = argparse.ArgumentParser(description="美股交易日判断（NYSE 日历）")
    ap.add_argument("--date", default=None, help="指定日期 YYYY-MM-DD（默认：纽约今天）")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("-q", "--quiet", action="store_true", help="只输出退出码（0=交易日，1=休市）")
    a = ap.parse_args()

    d = date.fromisoformat(a.date) if a.date else datetime.now(ZoneInfo("America/New_York")).date()
    ok, why = is_trading_day(d)
    prev = prev_trading_day(d)
    if a.json:
        print(json.dumps({"date": d.isoformat(), "trading_day": ok, "reason": why,
                          "prev_trading_day": prev.isoformat() if prev else None,
                          "market": "US"}, ensure_ascii=False))
    elif not a.quiet:
        mark = "✅" if ok else "⛔"
        print(f"{mark} {why}" + (f"｜上一交易日 {prev}" if prev else ""))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
