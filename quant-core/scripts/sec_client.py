#!/usr/bin/env python3
"""SEC EDGAR 客户端（免费，无 API key）——8-K 日历 + 财报原始值

**职责边界**：取数 + 确定性解析，不做判断。

来源（官方，数据按申报原文 as-filed）：
  - 代码→CIK 映射：https://www.sec.gov/files/company_tickers.json
  - 申报索引（submissions）：https://data.sec.gov/submissions/CIK##########.json
      → 最近 ~1000 条申报：form / filingDate / reportDate / items / accession / primaryDocument
  - 结构化财务事实（XBRL companyfacts）：https://data.sec.gov/api/xbrl/companyfacts/CIK##########.json
      → us-gaap 指标时序（含 filed 日期，可做 point-in-time 的近似）

必须设置 User-Agent（SEC 要求，含联系方式）：
    export SEC_USER_AGENT="quant-research yourname@example.com"
    或写一行到 ~/.workbuddy/sec_user_agent（本机文件，不进仓库）；都没有时用默认值

数据边界
--------
- 只覆盖美国上市公司（SEC 注册主体）；A 股/港股不在内
- `filings.recent` 只含最近约 1000 条申报，更早的要看 submissions 的 files 分片（本模块未取）
- 8-K 的 `items` 是 SEC 事件编号（2.02=业绩、5.02=高管变动、8.01=其他事件…），不是摘要
- companyfacts 是 XBRL 标签原值：同一时期可能多版本（重述）→ 取 filed 最新的一条；不做会计准则归一化
- 数据滞后：10-Q/10-K 以申报日为准；8-K 以 filingDate 为准（事件可能发生在 reportDate）
- 缓存：`quant-core/output/cache/sec/`（ticker map 7 天；submissions/companyfacts 1 天）

用法：
    python3 sec_client.py --symbol NVDA.US                 # 概览（实体 + 近期 8-K + 关键财务）
    python3 sec_client.py --symbol NVDA.US --forms 8-K --days 90
    python3 sec_client.py --symbol NVDA.US --facts
    python3 sec_client.py --symbol NVDA.US --json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd

TICKER_MAP_URL = "https://www.sec.gov/files/company_tickers.json"
SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
ARCHIVE_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{acc}/{doc}"

BASE = Path(__file__).resolve().parent.parent
CACHE_DIR = BASE / "output" / "cache" / "sec"

# 8-K item 编号 → 含义（SEC Form 8-K 的固定编号，不是判断）
EIGHT_K_ITEMS = {
    "1.01": "重大最终协议", "1.02": "终止重大协议", "1.03": "破产/接管",
    "2.01": "完成收购/处置", "2.02": "经营业绩与财务状况（业绩公告）",
    "2.03": "新债务义务", "2.04": "触发加速或增加债务义务的事件",
    "2.05": "退出/处置活动相关成本", "2.06": "重大减值",
    "3.01": "退市通知/未满足上市标准", "3.02": "未注册股权出售", "3.03": "股东权利变更",
    "4.01": "会计师变更", "4.02": "不依先前财报（重述）",
    "5.01": "控股股东变更", "5.02": "董事/高管离职或任命", "5.03": "章程修订",
    "5.04": "员工计划暂停", "5.06": "股东年会事项", "5.07": "股东投票结果",
    "7.01": "公平披露规则（Reg FD）", "8.01": "其他事件", "9.01": "财务报表与附件",
}

# 常用财务指标 → 候选 XBRL 标签（按优先级）
DEFAULT_TAGS = {
    "revenue": ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "SalesRevenueNet"],
    "net_income": ["NetIncomeLoss", "ProfitLoss"],
    "eps_diluted": ["EarningsPerShareDiluted"],
    "operating_income": ["OperatingIncomeLoss"],
    "gross_profit": ["GrossProfit"],
    "assets": ["Assets"],
    "cash": ["CashAndCashEquivalentsAtCarryingValue"],
}


class SecDataError(RuntimeError):
    pass


# ---------------------------------------------------------------- 配置 / 缓存 / HTTP

def _ua() -> str:
    """SEC 要求的 User-Agent（含联系方式）。优先级：
    环境变量 SEC_USER_AGENT → 本机文件 ~/.workbuddy/sec_user_agent（一行，可选） → 默认值。
    """
    env = (os.environ.get("SEC_USER_AGENT") or "").strip()
    if env:
        return env
    try:
        p = Path.home() / ".workbuddy" / "sec_user_agent"
        if p.exists():
            s = p.read_text(encoding="utf-8").strip()
            if s:
                return s
    except Exception:
        pass
    return "quant-research/1.0 (personal research; contact@example.com)"


def _get_json(url: str, timeout: int = 30, retries: int = 2) -> dict:
    last: Exception | None = None
    for i in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": _ua(), "Accept": "application/json",
                "Accept-Encoding": "gzip, deflate",
            })
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read()
                if r.headers.get("Content-Encoding") == "gzip":
                    import gzip
                    raw = gzip.decompress(raw)
                return json.loads(raw.decode("utf-8", "replace"))
        except Exception as e:  # noqa: BLE001
            last = e
            if i < retries:
                time.sleep(0.6 * (i + 1))
    raise SecDataError(f"请求失败：{url} → {type(last).__name__}: {str(last)[:160]}")


def _cache_path(name: str) -> Path:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    return CACHE_DIR / name


def _cache_get(name: str, ttl_hours: float):
    p = _cache_path(name)
    try:
        if p.exists() and (time.time() - p.stat().st_mtime) < ttl_hours * 3600:
            return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        pass
    return None


def _cache_put(name: str, obj) -> None:
    try:
        _cache_path(name).write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


# ---------------------------------------------------------------- CIK

def ticker_map(refresh: bool = False) -> dict[str, int]:
    """ticker → CIK（含 5 位补零前的整数）。缓存 7 天。"""
    cached = None if refresh else _cache_get("company_tickers.json", 24 * 7)
    if cached is None:
        raw = _get_json(TICKER_MAP_URL, timeout=40)
        cached = raw
        _cache_put("company_tickers.json", raw)
    out: dict[str, int] = {}
    if isinstance(cached, dict):
        for v in cached.values():
            if isinstance(v, dict) and v.get("ticker"):
                out[str(v["ticker"]).upper()] = int(v["cik_str"])
    return out


def cik_for(symbol: str) -> int | None:
    """NVDA.US / NVDA → CIK（int）。找不到返回 None。"""
    base = str(symbol).strip().upper().split(".")[0]
    m = ticker_map()
    if base in m:
        return m[base]
    # 类股 BRK.B / BRK-B：SEC 列表里可能是 BRK.B 或 BRK-B，两边都试
    alt = base.replace("-", ".")
    return m.get(alt)


# ---------------------------------------------------------------- submissions

def submissions(symbol: str, refresh: bool = False) -> dict:
    cik = cik_for(symbol)
    if not cik:
        raise SecDataError(f"找不到 {symbol} 的 CIK（不是 SEC 注册主体，或代码写错）")
    name = f"submissions_{cik}.json"
    cached = None if refresh else _cache_get(name, 24)
    if cached is None:
        cached = _get_json(SUBMISSIONS_URL.format(cik=cik), timeout=40)
        _cache_put(name, cached)
    return cached


def _doc_url(cik: int, accession: str, doc: str) -> str:
    acc = str(accession or "").replace("-", "")
    d = str(doc or "").split("/")[-1]
    if not acc or not d:
        return ""
    return ARCHIVE_URL.format(cik=cik, acc=acc, doc=d)


def recent_rows(sub: dict, forms: list[str] | None = None, days: int | None = None,
                limit: int = 50, as_of: date | None = None) -> list[dict]:
    """从 submissions JSON 的 filings.recent 抽申报列表（纯函数，可离线测试）。"""
    rec = ((sub.get("filings") or {}).get("recent")) or {}
    n = len(rec.get("form") or [])
    cik = int(sub.get("cik") or 0)
    want = {f.upper() for f in forms} if forms else None
    cutoff = None
    if days is not None:
        cutoff = (as_of or date.today()) - timedelta(days=int(days))
    out: list[dict] = []
    for i in range(n):
        form = rec["form"][i]
        if want and str(form).upper() not in want:
            continue
        fd = rec["filingDate"][i]
        if cutoff is not None and str(fd) < cutoff.isoformat():
            continue
        items = (rec.get("items") or [None] * n)[i] or ""
        items_l = [x.strip() for x in str(items).split(",") if x.strip()]
        out.append({
            "form": form,
            "filing_date": fd,
            "report_date": (rec.get("reportDate") or [None] * n)[i],
            "accepted": (rec.get("acceptanceDateTime") or [None] * n)[i],
            "items": items_l,
            "item_desc": [EIGHT_K_ITEMS.get(x, "") for x in items_l],
            "accession": rec.get("accessionNumber", [None] * n)[i],
            "doc": rec.get("primaryDocument", [None] * n)[i],
            "url": _doc_url(cik, rec.get("accessionNumber", [None] * n)[i],
                            rec.get("primaryDocument", [None] * n)[i]),
        })
    out.sort(key=lambda x: x["filing_date"] or "", reverse=True)
    return out[:limit]


def recent_filings(symbol: str, forms: list[str] | str | None = None,
                   days: int | None = None, limit: int = 50) -> list[dict]:
    """近期申报列表（按 filing_date 倒序）。forms 可为 "8-K" 或 ["8-K","10-Q"]。"""
    if isinstance(forms, str):
        forms = [forms]
    return recent_rows(submissions(symbol), forms=forms, days=days, limit=limit)


def eight_k_calendar(symbol: str, days: int = 90, limit: int = 30) -> list[dict]:
    """近 N 天的 8-K 列表（带 SEC item 编号与含义）。"""
    return recent_filings(symbol, forms=["8-K"], days=days, limit=limit)


# ---------------------------------------------------------------- companyfacts

def companyfacts(symbol: str, refresh: bool = False) -> dict:
    cik = cik_for(symbol)
    if not cik:
        raise SecDataError(f"找不到 {symbol} 的 CIK")
    name = f"companyfacts_{cik}.json"
    cached = None if refresh else _cache_get(name, 24)
    if cached is None:
        cached = _get_json(FACTS_URL.format(cik=cik), timeout=60)
        _cache_put(name, cached)
    return cached


def series_from_facts(facts: dict, tag: str, unit: str | None = None,
                      namespace: str = "us-gaap") -> list[dict]:
    """从 companyfacts 里抽一个 tag 的时序（纯函数）。

    同一 end 会有多份（不同 filed 的对比期），保留 filed 最新的一份；按 end 升序返回。
    """
    node = ((facts.get("facts") or {}).get(namespace) or {}).get(tag)
    if not node:
        return []
    units = node.get("units") or {}
    if not units:
        return []
    u = unit if unit in units else next(iter(units.keys()))
    arr = units[u] or []
    best: dict[str, dict] = {}
    for it in arr:
        end = it.get("end")
        if not end:
            continue
        prev = best.get(end)
        if prev is None or str(it.get("filed") or "") >= str(prev.get("filed") or ""):
            best[end] = it
    out = []
    for end in sorted(best):
        it = best[end]
        out.append({
            "end": end, "val": it.get("val"), "unit": u,
            "fy": it.get("fy"), "fp": it.get("fp"),
            "form": it.get("form"), "filed": it.get("filed"),
        })
    return out


def fundamentals(symbol: str, facts: dict | None = None) -> dict:
    """默认几个关键指标的最新值 + 最近 8 期历史（来自 companyfacts）。"""
    f = facts if facts is not None else companyfacts(symbol)
    gaap = (f.get("facts") or {}).get("us-gaap") or {}
    out: dict = {"symbol": str(symbol).upper(), "entityName": f.get("entityName"), "cik": f.get("cik"),
                 "metrics": {}}
    for metric, tags in DEFAULT_TAGS.items():
        for tag in tags:
            if tag in gaap:
                s = series_from_facts(f, tag)
                if s:
                    out["metrics"][metric] = {
                        "tag": tag, "unit": s[-1]["unit"],
                        "latest": s[-1], "history": s[-8:],
                    }
                    break
    return out


# ---------------------------------------------------------------- 展示

def format_filings(rows: list[dict], title: str = "近期申报") -> str:
    if not rows:
        return "（无）"
    L = [f"🧾 {title} · {len(rows)} 条"]
    for r in rows:
        it = ("  item " + ",".join(r["items"])) if r.get("items") else ""
        L.append(f"  [{r['filing_date']}] {r['form']:8s}{it}"
                 + (f"  report {r['report_date']}" if r.get("report_date") else "")
                 + f"  {r.get('url','')}")
    return "\n".join(L)


def format_fundamentals(fu: dict) -> str:
    L = [f"📘 {fu.get('entityName')} (CIK {fu.get('cik')}) 关键财务（SEC XBRL，as-filed）"]
    for m, d in (fu.get("metrics") or {}).items():
        la = d.get("latest") or {}
        L.append(f"  {m:15s} {la.get('val')} {d.get('unit')}  · {la.get('end')} "
                 f"{la.get('form')} {la.get('fy')} {la.get('fp')}（filed {la.get('filed')}，标签 {d.get('tag')}）")
    return "\n".join(L)


def main() -> int:
    ap = argparse.ArgumentParser(description="SEC EDGAR（submissions / companyfacts），无 key")
    ap.add_argument("--symbol", required=True, help="美股代码，如 NVDA.US")
    ap.add_argument("--forms", nargs="*", default=None, help="申报类型过滤，如 8-K 10-Q 10-K")
    ap.add_argument("--days", type=int, default=90, help="回看天数（默认 90）")
    ap.add_argument("--limit", type=int, default=20)
    ap.add_argument("--facts", action="store_true", help="同时输出关键财务（companyfacts）")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    try:
        cik = cik_for(a.symbol)
        if not cik:
            print(f"❌ 找不到 {a.symbol} 的 CIK", file=sys.stderr)
            return 2
        sub = submissions(a.symbol)
        rows = recent_rows(sub, forms=a.forms or ["8-K"], days=a.days, limit=a.limit)
        fu = fundamentals(a.symbol) if a.facts else None

        if a.json:
            print(json.dumps({
                "symbol": a.symbol.upper(), "cik": cik,
                "entityName": sub.get("name") or sub.get("entityName"),
                "sics": sub.get("sicDescription"),
                "filings": rows, "fundamentals": fu,
            }, ensure_ascii=False, indent=2))
            return 0

        print(f"🏢 {sub.get('name') or sub.get('entityName')} ｜ CIK {cik:010d} ｜ SIC {sub.get('sicDescription')}")
        print(format_filings(rows, title=f"近 {a.days} 天 {','.join(a.forms or ['8-K'])}"))
        if fu:
            print()
            print(format_fundamentals(fu))
        return 0
    except SecDataError as e:
        print(f"❌ {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
