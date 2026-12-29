#!/usr/bin/env python3
"""预期修正客户端（yfinance / Yahoo Finance）—— 市场预期在往哪改

**补的缺口**：Finnhub 免费档拿不到 `eps-estimate / price-target / upgrade-downgrade`（实测 403）。
这三样 + 营收预期 + 评级/目标价变动历史 = **预期差**的原料：
不是「分析师看好吗」，而是「**分析师最近在往上改还是往下改**」。

**职责边界**：取数 + 确定性统计（变动方向、家数、目标价 vs 现价空间），不做判断。

数据来源（Yahoo Finance，非官方接口，延迟、可能 429 / 字段缺失）：
  - eps_trend          当期/下一季/当年/次年 的 EPS 一致预期，当前 vs 7/30/60/90 天前
  - eps_revisions      近 7/30 天上调 / 下调家数
  - earnings_estimate  一致预期均值/高/低/覆盖分析师数/增速
  - revenue_estimate   营收一致预期 + 增速
  - analyst_price_targets  目标价：current / mean / median / high / low
  - upgrades_downgrades    评级与目标价变动历史（哪家、上/下调、变动前后目标价）

用法：
    python3 yf_estimates.py NVDA.US            # 文本摘要
    python3 yf_estimates.py NVDA.US --json
    python3 yf_estimates.py NVDA.US --json --raw   # 原始帧
    from yf_estimates import fetch_raw, summarize, format_report
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, timedelta
from pathlib import Path

PERIOD_ORDER = ["0q", "+1q", "0y", "+1y"]
PERIOD_CN = {"0q": "本季", "+1q": "下季", "0y": "今年", "+1y": "明年"}
ACTION_DAYS = 120          # 评级/目标价变动只看近 120 天
ACTION_LIMIT = 80


class YfEstimatesError(RuntimeError):
    """yfinance 调用失败 / 字段不可用。"""


def _norm_symbol(symbol: str) -> str:
    """NVDA.US → NVDA；只支持美股（与 yf_options 一致）。"""
    s = (symbol or "").strip().upper()
    if "." in s:
        code, suf = s.rsplit(".", 1)
        if suf != "US":
            raise YfEstimatesError(f"yfinance 预期修正目前只按美股处理，不支持 {symbol}（后缀 .{suf}）")
        s = code
    if not s:
        raise YfEstimatesError("空代码")
    return s


def _frame_to_periods(df, mapping: dict[str, str]) -> dict:
    """yfinance DataFrame（index=period, 列名各异）→ {period: {规范字段: 值}}。"""
    out: dict = {}
    if df is None:
        return out
    try:
        recs = df.to_dict("index")
    except Exception:  # noqa: BLE001
        return out
    order = {p: i for i, p in enumerate(PERIOD_ORDER)}
    for period, row in recs.items():
        p = str(period)
        d = {}
        for col, key in mapping.items():
            if col in row:
                v = row[col]
                try:
                    if v != v or v is None:      # NaN / None
                        continue
                except Exception:  # noqa: BLE001
                    pass
                try:
                    d[key] = float(v)
                except (TypeError, ValueError):
                    d[key] = str(v)
        if d:
            out[p] = d
    return dict(sorted(out.items(), key=lambda kv: order.get(kv[0], 99)))


def fetch_raw(symbol: str, action_days: int = ACTION_DAYS) -> dict:
    """取 Yahoo 的预期修正原始数据（字段缺失记 errors，不阻断其它块）。"""
    sym = _norm_symbol(symbol)
    try:
        import yfinance as yf
    except ImportError as e:
        raise YfEstimatesError("需要 yfinance：pip install yfinance") from e

    errors: list[str] = []
    t = yf.Ticker(sym)

    def grab(name: str):
        try:
            return getattr(t, name)
        except Exception as e:  # noqa: BLE001
            errors.append(f"{name}: {type(e).__name__}")
            return None

    eps_trend = _frame_to_periods(grab("eps_trend"), {
        "current": "current", "7daysAgo": "d7", "30daysAgo": "d30",
        "60daysAgo": "d60", "90daysAgo": "d90",
    })
    eps_rev = _frame_to_periods(grab("eps_revisions"), {
        "upLast7days": "up_7d", "upLast30days": "up_30d",
        "downLast7days": "down_7d", "downLast30days": "down_30d",
    })
    earn_est = _frame_to_periods(grab("earnings_estimate"), {
        "avg": "avg", "low": "low", "high": "high",
        "numberOfAnalysts": "n", "growth": "growth", "yearAgoEps": "year_ago",
    })
    rev_est = _frame_to_periods(grab("revenue_estimate"), {
        "avg": "avg", "low": "low", "high": "high",
        "numberOfAnalysts": "n", "growth": "growth", "yearAgoRevenue": "year_ago",
    })

    pt = {}
    try:
        raw_pt = t.analyst_price_targets or {}
        if isinstance(raw_pt, dict):
            pt = {k: float(v) for k, v in raw_pt.items()
                  if k in ("current", "mean", "median", "high", "low")
                  and isinstance(v, (int, float))}
    except Exception as e:  # noqa: BLE001
        errors.append(f"price_target: {type(e).__name__}")

    actions: list[dict] = []
    try:
        ud = t.upgrades_downgrades
        if ud is not None and len(ud):
            df = ud.reset_index()
            dc = next((c for c in df.columns if "Date" in str(c)), df.columns[0])
            cutoff = (date.today() - timedelta(days=action_days)).isoformat()
            for _, row in df.iterrows():
                dt = str(row.get(dc))[:10]
                if dt < cutoff:
                    continue
                actions.append({
                    "date": dt,
                    "firm": str(row.get("Firm") or ""),
                    "to": str(row.get("ToGrade") or ""),
                    "from": str(row.get("FromGrade") or ""),
                    "action": str(row.get("Action") or "").lower(),
                    "pt_action": str(row.get("priceTargetAction") or "").lower(),
                    "pt": _f(row.get("currentPriceTarget")),
                    "prior_pt": _f(row.get("priorPriceTarget")),
                })
                if len(actions) >= ACTION_LIMIT:
                    break
    except Exception as e:  # noqa: BLE001
        errors.append(f"upgrades_downgrades: {type(e).__name__}")

    ok = bool(eps_trend or eps_rev or earn_est or rev_est or pt or actions)
    return {
        "ok": ok, "symbol": sym, "as_of": date.today().isoformat(),
        "eps_trend": eps_trend, "eps_revisions": eps_rev,
        "earnings_estimate": earn_est, "revenue_estimate": rev_est,
        "price_target": pt, "actions": actions, "errors": errors,
    }


def _f(v):
    try:
        x = float(v)
        return x if x == x else None
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- 确定性统计

def summarize(raw: dict) -> dict:
    """把原始数据变成「预期在往哪改」的统计（纯函数，方便离线测试）。"""
    if not raw or not raw.get("ok"):
        return {"available": False, "errors": (raw or {}).get("errors", [])}

    eps: dict = {}
    for p, d in (raw.get("eps_trend") or {}).items():
        cur, d30, d90 = _f(d.get("current")), _f(d.get("d30")), _f(d.get("d90"))
        eps[p] = {
            "current": cur, "d30": d30, "d90": d90,
            "chg_30d_pct": (round((cur / d30 - 1) * 100, 2) if cur and d30 else None),
            "chg_90d_pct": (round((cur / d90 - 1) * 100, 2) if cur and d90 else None),
        }
    rev: dict = {}
    for p, d in (raw.get("eps_revisions") or {}).items():
        up30, dn30 = _f(d.get("up_30d")), _f(d.get("down_30d"))
        rev[p] = {"up_30d": up30, "down_30d": dn30,
                  "net_30d": (up30 - dn30) if up30 is not None and dn30 is not None else None}

    earn = raw.get("earnings_estimate") or {}
    revn = raw.get("revenue_estimate") or {}
    pt = raw.get("price_target") or {}
    tp = {}
    if pt:
        cur = _f(pt.get("current"))
        tp = {
            "current": cur, "mean": _f(pt.get("mean")), "median": _f(pt.get("median")),
            "high": _f(pt.get("high")), "low": _f(pt.get("low")),
            "upside_pct": (round((_f(pt.get("mean")) / cur - 1) * 100, 1)
                           if cur and _f(pt.get("mean")) else None),
        }

    actions = raw.get("actions") or []
    acts = {"n": len(actions), "pt_cut": 0, "pt_raise": 0, "grade_up": 0, "grade_down": 0}
    for a in actions:
        pta = (a.get("pt_action") or "").lower()
        if "lower" in pta or "cut" in pta:
            acts["pt_cut"] += 1
        elif "raise" in pta or "hike" in pta:
            acts["pt_raise"] += 1
        ga = (a.get("action") or "").lower()
        if ga in ("up", "upgrade"):
            acts["grade_up"] += 1
        elif ga in ("down", "downgrade"):
            acts["grade_down"] += 1

    return {
        "available": True, "symbol": raw.get("symbol"), "as_of": raw.get("as_of"),
        "eps": eps, "revisions": rev,
        "earnings_estimate": earn, "revenue_estimate": revn,
        "price_target": tp, "actions": acts,
        "recent_actions": actions[:8],
        "errors": raw.get("errors", []),
    }


def estimate(symbol: str) -> dict:
    """取数 + 统计（一步到位）。"""
    return summarize(fetch_raw(symbol))


# ---------------------------------------------------------------- 展示

def _pct(v) -> str:
    return "n/a" if v is None else f"{v:+.1f}%"


def format_report(s: dict, symbol: str = "") -> str:
    if not s or not s.get("available"):
        errs = "；".join((s or {}).get("errors") or []) or "无数据"
        return f"🔮 预期修正 · {symbol}（不可用：{errs}）"
    L = [f"🔮 预期修正（Yahoo Finance，数据截至 {s.get('as_of')}）· {s.get('symbol') or symbol}"]
    eps = s.get("eps") or {}
    rev = s.get("revisions") or {}
    if eps:
        L.append("  【EPS 一致预期（当年 0y）】")
        for p in ("0y", "0q", "+1q", "+1y"):
            if p not in eps:
                continue
            e = eps[p]
            r = rev.get(p, {})
            seg = f"    {PERIOD_CN.get(p, p):4s} 预期 {e['current']}"
            if e.get("chg_30d_pct") is not None:
                seg += f" ｜ 30 天 {_pct(e['chg_30d_pct'])}"
            if e.get("chg_90d_pct") is not None:
                seg += f" ｜ 90 天 {_pct(e['chg_90d_pct'])}"
            if r.get("up_30d") is not None or r.get("down_30d") is not None:
                seg += f" ｜ 30 天上调 {int(r.get('up_30d') or 0)} / 下调 {int(r.get('down_30d') or 0)} 家"
            L.append(seg)
    pt = s.get("price_target") or {}
    if pt:
        up = f"，较现价 {_pct(pt.get('upside_pct'))}" if pt.get("upside_pct") is not None else ""
        L.append(f"  【目标价】均值 {pt.get('mean')} / 中位 {pt.get('median')}（区间 {pt.get('low')}–{pt.get('high')}）"
                 f" vs 现价 {pt.get('current')}{up}")
    acts = s.get("actions") or {}
    if acts.get("n"):
        L.append(f"  【近 120 天评级/目标价变动】共 {acts.get('n')} 条：目标价下调 {acts.get('pt_cut')} / 上调 {acts.get('pt_raise')}"
                 f"；评级上调 {acts.get('grade_up')} / 下调 {acts.get('grade_down')}")
        for a in (s.get("recent_actions") or [])[:4]:
            if a.get("pt_action") in ("lowers", "raises"):
                L.append(f"    [{a.get('date', '')}] {str(a.get('firm', ''))[:18]} {a['pt_action']} "
                         f"目标价 {a.get('prior_pt')} → {a.get('pt')}")
    if s.get("errors"):
        L.append("  ⚠️ 部分字段缺失：" + "；".join(s["errors"]))
    L.append("  ⚠️ 口径：Yahoo Finance 非官方接口，一致预期与目标价可能滞后、覆盖家数不一致；"
             "预期修正要配合价格位置看，不单独构成买卖依据。")
    return "\n".join(L)


# ---------------------------------------------------------------- CLI

def main() -> int:
    ap = argparse.ArgumentParser(description="预期修正（Yahoo：EPS 预估趋势 / 目标价 / 评级变动）")
    ap.add_argument("symbol", help="美股代码，如 NVDA.US")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--raw", action="store_true", help="输出原始帧（调试）")
    a = ap.parse_args()
    try:
        if a.json:
            data = fetch_raw(a.symbol) if a.raw else summarize(fetch_raw(a.symbol))
            print(json.dumps(data, ensure_ascii=False, indent=2, default=str))
        else:
            print(format_report(estimate(a.symbol), a.symbol))
        return 0
    except YfEstimatesError as e:
        print(f"❌ {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
