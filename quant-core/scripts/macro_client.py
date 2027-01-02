#!/usr/bin/env python3
"""宏观数据（无 key）：CBOE VIX 历史 + 美国财政部收益率曲线

**职责边界**：只取数、算确定性统计，**不做判断**。

两个来源都是公开 CSV，无需 API key：
  - CBOE VIX 历史：https://cdn.cboe.com/api/global/us_indices/daily_prices/VIX_History.csv
      （日期、开、高、低、收；到最新收盘）
  - 美国财政部日度国债收益率曲线（1M–30Y）：
      https://home.treasury.gov/resource-center/data-chart-center/interest-rates/
      daily-treasury-rates.csv/<year>/all?type=daily_treasury_yield_curve&...

数据边界
--------
- 只覆盖 VIX 与国债收益率曲线；不含 CPI/非农/利率决议（那些用金十 MCP `list_calendar`）
- 国债收益率曲线按年取，年份越早数据越全；跨年需分别拉
- 本模块不做「修订版本」处理（FRED/ALFRED 才有 point-in-time）；交易日/节假日自然缺失
- 网络偶发超时（FRED 类站点在本机不稳定；这两个 CSV 实测可达）→ 重试 2 次后抛错

用法：
    python3 macro_client.py vix --days 30
    python3 macro_client.py yields --year 2026
    python3 macro_client.py all
    python3 macro_client.py vix --json
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import sys
import time
import urllib.error
import urllib.request
from datetime import date, datetime
from pathlib import Path

import numpy as np
import pandas as pd

CBOE_VIX_URL = "https://cdn.cboe.com/api/global/us_indices/daily_prices/VIX_History.csv"
TREASURY_URL = ("https://home.treasury.gov/resource-center/data-chart-center/interest-rates/"
                "daily-treasury-rates.csv/{year}/all?type=daily_treasury_yield_curve"
                "&field_tdr_date_value={year}&page&_format=csv")

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X) quant-research/1.0"

# 收益率列名归一化（财政部 CSV 的标题是 "1 Mo","3 Mo","1 Yr"…）
_TENOR_MAP = {
    "1 mo": "1m", "3 mo": "3m", "6 mo": "6m", "1 yr": "1y", "2 yr": "2y",
    "3 yr": "3y", "5 yr": "5y", "7 yr": "7y", "10 yr": "10y", "20 yr": "20y", "30 yr": "30y",
}
TENORS = ["1m", "3m", "6m", "1y", "2y", "3y", "5y", "7y", "10y", "20y", "30y"]

REFERENCE = {
    "vix": "VIX 是标普 500 期权隐含的 30 天年化波动率（点）。>30 常被视作危机；<15 平静",
    "yield_curve": "国债收益率曲线（%）。10y-2y 倒挂（<0）历史上常被看作衰退前兆，但时滞不定",
    "note": "这些是宏观背景，不进个股评级；全市场系统性风险仍以 regime.py 的 VIX>30 阈值为准",
}


class MacroDataError(RuntimeError):
    pass


# ---------------------------------------------------------------- 底层 HTTP

def http_get_text(url: str, timeout: int = 30, retries: int = 2, backoff: float = 1.0) -> str:
    last: Exception | None = None
    for i in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read().decode("utf-8", "replace")
        except Exception as e:  # noqa: BLE001
            last = e
            if i < retries:
                time.sleep(backoff * (i + 1))
    raise MacroDataError(f"下载失败：{type(last).__name__}: {str(last)[:160]}")


# ---------------------------------------------------------------- 纯解析（可离线测试）

def parse_vix_csv(text: str) -> pd.DataFrame:
    """CBOE VIX_History.csv → DataFrame(index=date, columns=open/high/low/close) 升序。"""
    df = pd.read_csv(io.StringIO(text))
    cols = {c.strip().lower(): c for c in df.columns}
    date_col = cols.get("date") or list(df.columns)[0]
    out = pd.DataFrame()
    out["date"] = pd.to_datetime(df[date_col], format="%m/%d/%Y", errors="coerce")
    for f in ("open", "high", "low", "close"):
        if f in cols:
            out[f] = pd.to_numeric(df[cols[f]], errors="coerce")
    out = out.dropna(subset=["date"]).sort_values("date").set_index("date")
    return out


def parse_yield_csv(text: str) -> pd.DataFrame:
    """财政部收益率 CSV → DataFrame(index=date, columns=1m..30y) 升序。"""
    rows = list(csv.reader(io.StringIO(text)))
    if not rows:
        return pd.DataFrame()
    header = [h.strip() for h in rows[0]]
    tenors = {}
    for i, h in enumerate(header):
        key = _TENOR_MAP.get(h.lower())
        if key:
            tenors[key] = i
    if "Date" not in header or not tenors:
        raise MacroDataError(f"收益率 CSV 表头不认识：{header[:6]}")
    di = header.index("Date")
    recs = []
    for r in rows[1:]:
        if len(r) <= di:
            continue
        try:
            d = datetime.strptime(r[di].strip(), "%m/%d/%Y").date()
        except ValueError:
            continue
        rec = {"date": d}
        for k, i in tenors.items():
            try:
                rec[k] = float(r[i]) if r[i].strip() not in ("", "N/A") else np.nan
            except (ValueError, IndexError):
                rec[k] = np.nan
        recs.append(rec)
    if not recs:
        return pd.DataFrame()
    df = pd.DataFrame(recs).set_index("date").sort_index()
    return df[[c for c in TENORS if c in df.columns]]


# ---------------------------------------------------------------- 指标

def _vix_from_text(text: str, days: int | None = None) -> pd.DataFrame:
    df = parse_vix_csv(text)
    if days:
        df = df.tail(int(days))
    return df


def vix_history(days: int | None = None) -> pd.DataFrame:
    """VIX 历史日线（升序）。days 只取最近 N 行。"""
    return _vix_from_text(http_get_text(CBOE_VIX_URL), days)


def summarize_vix(df: pd.DataFrame) -> dict:
    """VIX 快照（事实）：最新值、日变动、20 日均值、近 252 日分位。"""
    if df is None or len(df) == 0:
        return {}
    close = df["close"].dropna()
    if len(close) == 0:
        return {}
    last = float(close.iloc[-1])
    prev = float(close.iloc[-2]) if len(close) > 1 else None
    out = {
        "date": str(close.index[-1])[:10],
        "close": round(last, 2),
        "chg_1d": round(last - prev, 2) if prev is not None else None,
        "chg_pct_1d": round((last / prev - 1) * 100, 2) if prev else None,
        "ma20": round(float(close.tail(20).mean()), 2) if len(close) >= 20 else None,
        "high_52w": round(float(close.tail(252).max()), 2) if len(close) >= 20 else None,
        "low_52w": round(float(close.tail(252).min()), 2) if len(close) >= 20 else None,
    }
    if len(close) >= 60:
        # 分位：过去 252 日里有多少比例的日子 VIX 低于今天
        win = close.tail(252)
        out["percentile_1y"] = round(float((win < last).mean() * 100), 1)
    return out


def vix_latest() -> dict:
    return summarize_vix(vix_history())


def yield_curve(year: int | None = None) -> pd.DataFrame:
    """某年国债收益率曲线日度数据（升序）。默认当年。"""
    y = int(year or date.today().year)
    txt = http_get_text(TREASURY_URL.format(year=y))
    return parse_yield_csv(txt)


def summarize_yield(df: pd.DataFrame) -> dict:
    """收益率曲线快照：最新一行 + 10y-2y / 10y-3m 利差。"""
    if df is None or len(df) == 0:
        return {}
    row = df.iloc[-1]
    out = {"date": str(df.index[-1])}
    for c in TENORS:
        if c in df.columns and pd.notna(row.get(c)):
            out[c] = round(float(row[c]), 3)
    if "10y" in out and "2y" in out:
        out["spread_10y_2y"] = round(out["10y"] - out["2y"], 3)
    if "10y" in out and "3m" in out:
        out["spread_10y_3m"] = round(out["10y"] - out["3m"], 3)
    return out


def yield_latest(year: int | None = None) -> dict:
    """最新收益率曲线；当年 CSV 还没发布（1 月初 404）时自动退回前一年/前两年。"""
    y = int(year or date.today().year)
    try:
        df = yield_curve(y)
    except Exception:  # 2027-01-02 修：年初 404 会抛 MacroDataError，原来没接住 → 直接失败
        df = None
    if df is not None and len(df):
        return summarize_yield(df)
    for yy in (y - 1, y - 2):
        try:
            df2 = yield_curve(yy)
        except Exception:  # noqa: BLE001
            continue
        if df2 is not None and len(df2):
            return summarize_yield(df2)
    return {}


# ---------------------------------------------------------------- 展示

def format_vix(df: pd.DataFrame, summary: dict | None = None) -> str:
    s = summary if summary is not None else summarize_vix(df)
    if not s:
        return "（无 VIX 数据）"
    L = [f"📈 VIX · {s.get('date')} ｜ 收盘 {s.get('close')} ｜ 日变动 {s.get('chg_1d'):+}（{s.get('chg_pct_1d')}%）"
         if s.get("chg_1d") is not None else f"📈 VIX · {s.get('date')} ｜ 收盘 {s.get('close')}"]
    L.append(f"  20日均 {s.get('ma20')} ｜ 52周高/低 {s.get('high_52w')} / {s.get('low_52w')} ｜ "
             f"近一年分位 {s.get('percentile_1y')}%")
    if df is not None and len(df):
        L.append("  最近 10 个交易日：")
        for d, row in df.tail(10).iterrows():
            L.append(f"    {str(d)[:10]}  收 {float(row['close']):6.2f}")
    return "\n".join(L)


def format_yield(df: pd.DataFrame, summary: dict | None = None) -> str:
    s = summary if summary is not None else summarize_yield(df)
    if not s:
        return "（无收益率数据）"
    L = [f"🏛 美国国债收益率曲线 · {s.get('date')}（%）"]
    parts = [f"{k} {s[k]}" for k in TENORS if k in s]
    L.append("  " + " ｜ ".join(parts))
    if "spread_10y_2y" in s:
        L.append(f"  10y−2y = {s['spread_10y_2y']:+.3f} ｜ 10y−3m = {s.get('spread_10y_3m', float('nan')):+.3f}")
    return "\n".join(L)


def main() -> int:
    ap = argparse.ArgumentParser(description="宏观数据（VIX 历史 / 国债收益率），无 key")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p1 = sub.add_parser("vix", help="CBOE VIX 历史")
    p1.add_argument("--days", type=int, default=30)
    p1.add_argument("--json", action="store_true")

    p2 = sub.add_parser("yields", help="美国财政部收益率曲线")
    p2.add_argument("--year", type=int, default=None)
    p2.add_argument("--json", action="store_true")

    p3 = sub.add_parser("all", help="VIX + 收益率快照")
    p3.add_argument("--json", action="store_true")

    a = ap.parse_args()
    try:
        if a.cmd == "vix":
            df = vix_history(a.days)
            s = summarize_vix(df)
            if a.json:
                print(json.dumps({"summary": s, "series": [
                    {"date": str(d)[:10], "close": float(r["close"])}
                    for d, r in df.iterrows()]}, ensure_ascii=False, indent=2))
            else:
                print(format_vix(df, s))
            return 0

        if a.cmd == "yields":
            df = yield_curve(a.year)
            s = summarize_yield(df)
            if a.json:
                print(json.dumps({"summary": s, "rows": len(df)}, ensure_ascii=False, indent=2))
            else:
                print(format_yield(df, s))
            return 0

        if a.cmd == "all":
            v = vix_latest()
            y = yield_latest()
            if a.json:
                print(json.dumps({"vix": v, "yields": y}, ensure_ascii=False, indent=2))
            else:
                print(format_vix(pd.DataFrame(), v))
                print()
                print(format_yield(pd.DataFrame(), y))
            return 0
    except MacroDataError as e:
        print(f"❌ {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
