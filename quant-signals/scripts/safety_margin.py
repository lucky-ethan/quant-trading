#!/usr/bin/env python3
"""安全边际 & 长期轨道（Safety Margin / 不买清单）— 2027-01-02

回答巴菲特那句「只在价格明显低于内在价值时买」——**不做 DCF**（全是假设），只算一个可复算的比率：

    FCF 收益率 = 最近财年自由现金流（OCF − Capex）÷ 总市值
    安全边际   = FCF 收益率 − 10y 美债收益率

外加「反过来想」的**不买清单**（红旗，确定性规则、每条都带数字）：
  - neg_fcf            最近财年 FCF 为负
  - yield_below_bond   FCF 收益率 < 10y（跑不过无风险，没有安全边际）
  - fcf_instability    近 5 年里 FCF 为负的年数 ≥ 2（盈利质量不稳）
  - parabolic          股价高于 MA200 >100% 且 60 日回撤 >20%（抛物线破裂）
  - high_leverage      负债 / 资产 > 0.85（金融股口径不适用，看输出提示）
  - insider_selling    内部人近 90 天公开市场净卖出 ≥ $10M

数据来源与边界（输出里会原样打印）：
  - SEC companyfacts（as-filed **年度**值，不是 TTM，最新 10-K 可滞后一年）；
    Capex 标签各公司不同 → 自动按 tags 顺序 + 最新 FY end 合并
  - 市值：Finnhub company（免费档，`market_cap_musd`）；缺则 现价 × 流通股
  - 10y：财政部收益率（`macro_client.yield_latest()`）
  - 价格位置：Longbridge/降级源日线 260 根
  - 内部人：Finnhub `insider_transactions` 90 天，只算公开市场 P(买) / S(卖)
  - 缺任一关键输入 → 标「不可得」，**不硬算**；仅美股（SEC 注册主体）

用法：
    python3 safety_margin.py --symbol NVDA.US
    python3 safety_margin.py --symbol NVDA.US --json
    python3 safety_margin.py --watchlist          # 观察池批量（表格式摘要）
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

# --- 跨 skill 路径引导（勿删）---
import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _bootstrap as _bs
_bs.ensure_paths("signals", _Path(__file__).resolve().parent.parent)
# --- end ---

import sec_client as sc

OCF_TAGS = ["NetCashProvidedByUsedInOperatingActivities",
            "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations"]
CAPEX_TAGS = ["PaymentsToAcquirePropertyPlantAndEquipment",
              "PaymentsToAcquireProductiveAssets"]
LIAB_TAGS = ["Liabilities", "LiabilitiesAndStockholdersEquity"]
BOUNDARY = ("边界：SEC as-filed 年度值（非 TTM，最新 10-K 可滞后一年）；FCF = OCF − Capex，"
            "Capex 标签各公司不同（自动选最新有值 tag）；市值 Finnhub 免费档 / 现价×流通股；"
            "10y 财政部 CSV；内部人 Finnhub 90 天公开市场 P/S；仅美股；缺数据标「不可得」不硬算。")


# ---------------------------------------------------------------- 纯函数

def _fy_series(facts: dict, tags: list[str]) -> list[tuple[str, float]]:
    """合并多个 tag 的 FY/10-K 年度序列 → [(end, val)] 升序（同 end 取 tags 里靠前的）。"""
    merged: dict[str, float] = {}
    for tag in reversed(tags):
        for it in sc.series_from_facts(facts, tag):
            if it.get("fp") != "FY" or it.get("form") != "10-K":
                continue
            if it.get("val") is None:
                continue
            merged[str(it["end"])[:10]] = float(it["val"])
    return [(d, merged[d]) for d in sorted(merged)]


def fcf_history(facts: dict, years: int = 5) -> list[dict]:
    """年度 FCF = OCF − |Capex|（按 FY end 对齐；缺 OCF 或 Capex 的年份跳过），取最近 years 年。"""
    ocf = dict(_fy_series(facts, OCF_TAGS))
    capex = dict(_fy_series(facts, CAPEX_TAGS))
    ends = sorted(set(ocf) & set(capex))
    out = []
    for e in ends[-years:]:
        out.append({"fy_end": e, "ocf": ocf[e], "capex": abs(capex[e]), "fcf": ocf[e] - abs(capex[e])})
    return out


def _latest_balance(facts: dict) -> dict | None:
    """最新 FY 的 负债 / 资产（没有 FY 就用最新一期）。"""
    liab = _fy_series(facts, ["Liabilities"])
    if not liab:
        liab = _fy_series(facts, ["LiabilitiesAndStockholdersEquity"])
    assets = _fy_series(facts, ["Assets"])
    if not liab or not assets:
        return None
    l_end, l_val = liab[-1]
    a_end, a_val = assets[-1]
    return {"liabilities": l_val, "assets": a_val, "debt_ratio": round(l_val / a_val, 3) if a_val else None,
            "as_of": l_end, "assets_as_of": a_end}


def price_metrics(df) -> dict | None:
    """价格位置：收盘 / MA200 / 高于 MA200% / 60 日涨跌%。"""
    if df is None or len(df) < 61 or "close" not in df.columns:
        return None
    c = df["close"].astype(float)
    last = float(c.iloc[-1])
    ma200 = float(c.tail(200).mean()) if len(c) >= 200 else None
    ret60 = (last / float(c.iloc[-61]) - 1) * 100
    return {"close": round(last, 2),
            "ma200": round(ma200, 2) if ma200 else None,
            "above_ma200_pct": round((last / ma200 - 1) * 100, 1) if ma200 else None,
            "ret60_pct": round(ret60, 1)}


def insider_net_sell(tx: list[dict], days: int = 90) -> dict | None:
    """内部人公开市场净卖出（只算 code P/S 的现金方向；G/A/F 等机械交易不计）。"""
    if not tx:
        return None
    buys = sells = 0.0
    nb = ns = 0
    for t in tx:
        code = str(t.get("code") or "").upper()
        px = t.get("price") or 0
        ch = t.get("change") or 0
        if not px or not ch:
            continue
        if code == "P":
            buys += abs(float(ch)) * float(px)
            nb += 1
        elif code == "S":
            sells += abs(float(ch)) * float(px)
            ns += 1
    return {"window_days": days, "buy_usd": round(buys, 0), "sell_usd": round(sells, 0),
            "net_sell_usd": round(sells - buys, 0), "n_buy": nb, "n_sell": ns}


def evaluate(fcf_hist: list[dict], market_cap_usd: float | None, ten_y_pct: float | None,
             px: dict | None = None, bal: dict | None = None,
             insider: dict | None = None) -> dict:
    """纯函数：FCF 历史 + 市值 + 10y + 价格位置 + 负债 + 内部人 → 安全边际判定 + 红旗。"""
    latest = fcf_hist[-1]["fcf"] if fcf_hist else None
    yield_pct = round(latest / market_cap_usd * 100, 2) if (latest is not None and market_cap_usd) else None
    spread = round(yield_pct - ten_y_pct, 2) if (yield_pct is not None and ten_y_pct is not None) else None
    pos_years = sum(1 for x in fcf_hist if x["fcf"] > 0)

    # 判定
    if latest is None:
        code, verdict = "unavailable", "不可得（缺 FCF 或市值）"
    elif latest <= 0:
        code, verdict = "negative", "无安全边际（FCF 为负）"
    elif yield_pct is None:
        code, verdict = "unavailable", f"FCF 收益率不可得（缺市值；FCF {latest/1e9:.1f}B）"
    elif ten_y_pct is None:
        code, verdict = "unavailable", f"10y 不可得（FCF 收益率 {yield_pct}%）"
    elif spread >= 3.0:
        code, verdict = "margin", f"有安全边际（FCF 收益率 {yield_pct}% − 10y {ten_y_pct}% = {spread:+.2f}pp ≥ +3pp）"
    elif spread >= 0:
        code, verdict = "edge", f"贴边（{spread:+.2f}pp，安全垫 <3pp）"
    else:
        code, verdict = "no_margin", f"无安全边际（FCF 收益率 {yield_pct}% < 10y {ten_y_pct}%，差 {spread:+.2f}pp）"

    # 不买清单（红旗）
    flags: list[dict] = []

    def flag(code_: str, label: str, triggered, detail: str):
        flags.append({"code": code_, "label": label,
                      "triggered": None if triggered is None else bool(triggered), "detail": detail})

    flag("neg_fcf", "FCF 为负",
         (latest <= 0) if latest is not None else None,
         f"最新 FY FCF {latest/1e9:+.1f}B（{fcf_hist[-1]['fy_end']}）" if latest is not None else "无 FCF 数据")
    flag("yield_below_bond", "FCF 收益率跑不过 10y",
         (yield_pct < ten_y_pct) if (yield_pct is not None and ten_y_pct is not None) else None,
         f"{yield_pct}% vs 10y {ten_y_pct}%" if (yield_pct is not None and ten_y_pct is not None) else "缺市值/10y")
    if len(fcf_hist) >= 3:
        n_neg = len(fcf_hist) - pos_years
        flag("fcf_instability", "FCF 近 5 年 ≥2 年为负", n_neg >= 2,
             f"{len(fcf_hist)} 年里 {n_neg} 年为负（{', '.join(x['fy_end'][:4] for x in fcf_hist if x['fcf'] <= 0)}）")
    else:
        flag("fcf_instability", "FCF 近 5 年 ≥2 年为负", None, f"只有 {len(fcf_hist)} 年 FCF 数据")
    flag("parabolic", "抛物线破裂（>MA200 100% 且 60 日跌 >20%）",
         ((px.get("above_ma200_pct") or 0) > 100 and (px.get("ret60_pct") or 0) < -20) if px else None,
         (f"高于 MA200 {px.get('above_ma200_pct')}%、60 日 {px.get('ret60_pct')}%" if px else "缺价格数据"))
    flag("high_leverage", "高杠杆（负债/资产 > 0.85）",
         (bal.get("debt_ratio") or 0) > 0.85 if (bal and bal.get("debt_ratio") is not None) else None,
         (f"负债/资产 {bal.get('debt_ratio')}（{bal.get('as_of')}）" if bal and bal.get("debt_ratio") is not None
          else "缺资产负债数据"))
    flag("insider_selling", "内部人 90 天净卖出 ≥ $10M",
         (insider.get("net_sell_usd") or 0) >= 10_000_000 if insider else None,
         (f"净卖出 ${insider.get('net_sell_usd', 0)/1e6:.1f}M（卖 {insider.get('n_sell', 0)} 笔 / 买 {insider.get('n_buy', 0)} 笔）"
          if insider else "缺内部人数据（Finnhub 不可用或未配置）"))

    red = [f for f in flags if f["triggered"] is True]
    return {
        "fcf_latest": latest,
        "fcf_latest_fy": fcf_hist[-1]["fy_end"] if fcf_hist else None,
        "fcf_history": fcf_hist,
        "fcf_positive_years": pos_years,
        "fcf_years": len(fcf_hist),
        "market_cap_usd": market_cap_usd,
        "fcf_yield_pct": yield_pct,
        "ten_y_pct": ten_y_pct,
        "spread_pp": spread,
        "verdict_code": code,
        "verdict": verdict,
        "red_flags": flags,
        "red_flag_codes": [f["code"] for f in red],
        "red_flag_count": len(red),
        "price": px,
        "balance": bal,
        "insider": insider,
    }


# ---------------------------------------------------------------- 取数 + 组装

def _market_cap(symbol: str, price_df=None) -> tuple[float | None, str]:
    """总市值（美元）：Finnhub company.market_cap_musd × 1e6；取不到 → 不可得。"""
    try:
        import finnhub_client as fh
        c = fh.company(symbol)
        mc = c.get("market_cap_musd")
        if mc:
            return float(mc) * 1e6, "finnhub"
    except Exception:  # noqa: BLE001
        pass
    return None, "不可得"


def analyze(symbol: str, facts: dict | None = None, price_df=None,
            market_cap_usd: float | None = None, ten_y_pct: float | None = None,
            with_insider: bool = True) -> dict:
    """取数 + 计算；每一步失败都降级为「不可得」并写入 errors，不抛异常。"""
    errors: list[str] = []
    sym = str(symbol).strip().upper()
    if not sym.endswith(".US"):
        sym = sym + ".US"
    facts = facts if facts is not None else None
    if facts is None:
        try:
            facts = sc.companyfacts(sym)
        except Exception as e:  # noqa: BLE001
            errors.append(f"SEC companyfacts: {type(e).__name__}: {str(e)[:80]}")

    fcf_hist = fcf_history(facts) if facts else []
    bal = _latest_balance(facts) if facts else None

    if price_df is None:
        try:
            from data_adapter import completed_bars, get_provider
            price_df = completed_bars(get_provider().kline(sym, "day", 260))
        except Exception as e:  # noqa: BLE001
            errors.append(f"K 线: {type(e).__name__}: {str(e)[:80]}")
    px = price_metrics(price_df)

    mc_src = "传入"
    if market_cap_usd is None:
        market_cap_usd, mc_src = _market_cap(sym, price_df)
    if ten_y_pct is None:
        try:
            import macro_client as mc
            ten_y_pct = mc.yield_latest().get("10y")
        except Exception as e:  # noqa: BLE001
            errors.append(f"10y: {type(e).__name__}: {str(e)[:80]}")

    ins = None
    if with_insider:
        try:
            import finnhub_client as fh
            ins = insider_net_sell(fh.insider_transactions(sym, days=90), days=90)
        except Exception as e:  # noqa: BLE001
            errors.append(f"insider: {type(e).__name__}: {str(e)[:80]}")

    ev = evaluate(fcf_hist, market_cap_usd, ten_y_pct, px=px, bal=bal, insider=ins)
    return {"symbol": sym, "as_of": date.today().isoformat(), "market_cap_src": mc_src,
            "evaluation": ev, "errors": errors, "boundary": BOUNDARY}


def format_report(res: dict) -> str:
    sym = res.get("symbol", "")
    ev = res["evaluation"]
    L = [f"🛡️ 安全边际 & 不买清单 · {sym}（{res.get('as_of', '')}）"]
    hist = ev.get("fcf_history") or []
    if hist:
        L.append("  【年度 FCF（SEC as-filed，OCF − Capex）】")
        for x in hist:
            L.append(f"    {x['fy_end']}  OCF {x['ocf']/1e9:,.1f}B − Capex {x['capex']/1e9:,.1f}B = FCF {x['fcf']/1e9:,.1f}B")
        L.append(f"    最近财年 FCF {ev['fcf_latest']/1e9:,.1f}B（{ev['fcf_latest_fy']}）｜ FCF 为正 {ev['fcf_positive_years']}/{ev['fcf_years']} 年")
    else:
        L.append("  【年度 FCF】不可得（SEC companyfacts 缺数据或取数失败）")
    mc = ev.get("market_cap_usd")
    L.append(f"  【安全边际】市值 {'$%.1fB' % (mc/1e9) if mc else '不可得'}（来源 {res.get('market_cap_src')}）"
             f" ｜ FCF 收益率 {ev.get('fcf_yield_pct') if ev.get('fcf_yield_pct') is not None else 'n/a'}%"
             f" ｜ 10y {ev.get('ten_y_pct') if ev.get('ten_y_pct') is not None else 'n/a'}%"
             f" ｜ 价差 {ev.get('spread_pp')}pp")
    L.append(f"  判定：{ev.get('verdict')}")
    flags = ev.get("red_flags") or []
    if flags:
        L.append("  【不买清单（红旗）】")
        for f in flags:
            mark = "🔴" if f["triggered"] is True else ("⚪不可得" if f["triggered"] is None else "✅")
            L.append(f"    {mark} {f['label']} —— {f['detail']}")
        if ev.get("red_flag_count"):
            L.append(f"  命中 {ev['red_flag_count']} 条红旗：" + "、".join(ev["red_flag_codes"]))
        else:
            L.append("  未命中红旗（红旗里标 ⚪ 的项目为数据不可得，不等同于通过）")
    px = ev.get("price") or {}
    if px:
        L.append(f"  【价格位置】收盘 {px.get('close')} ｜ 高于 MA200 {px.get('above_ma200_pct')}% ｜ 60 日 {px.get('ret60_pct')}%")
    L.append("  ⚠️ " + res.get("boundary", BOUNDARY))
    if res.get("errors"):
        L.append("  errors：" + "；".join(res["errors"])[:240])
    return "\n".join(L)


def _watchlist_symbols() -> list[str]:
    root = _bs.find_root()
    cfg = (root / "quant-workflow" / "config" / "watchlist.json") if root else None
    out: list[str] = []
    if cfg and cfg.exists():
        d = json.loads(cfg.read_text(encoding="utf-8"))
        for g in (d.get("groups") or {}).values():
            out += list((g.get("symbols") or {}).keys())
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="安全边际 & 不买清单（FCF 收益率 vs 10y + 红旗）")
    ap.add_argument("--symbol", default=None, help="标的，如 NVDA.US")
    ap.add_argument("--watchlist", action="store_true", help="观察池批量（表格式摘要）")
    ap.add_argument("--no-insider", action="store_true", help="跳过内部人（省 Finnhub 额度）")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    if a.watchlist:
        syms = _watchlist_symbols()
        # 10y 只取一次（原来每个标的都下载一次财政部 CSV → 15 个标的要跑 5 分钟）
        try:
            import macro_client as _mc
            _ten_y = _mc.yield_latest().get("10y")
        except Exception:  # noqa: BLE001
            _ten_y = None
        rows = []
        for s in syms:
            r = analyze(s, with_insider=not a.no_insider, ten_y_pct=_ten_y)
            ev = r["evaluation"]
            rows.append({"symbol": s, "verdict_code": ev["verdict_code"], "verdict": ev["verdict"],
                         "fcf_yield_pct": ev["fcf_yield_pct"], "spread_pp": ev["spread_pp"],
                         "red_flags": ev["red_flag_codes"], "errors": r["errors"]})
        if a.json:
            print(json.dumps(rows, ensure_ascii=False, indent=2))
        else:
            print("🛡️ 安全边际扫描（观察池）")
            for x in rows:
                y = f"{x['fcf_yield_pct']}%" if x["fcf_yield_pct"] is not None else "n/a"
                sp = f"{x['spread_pp']:+.2f}pp" if x["spread_pp"] is not None else "n/a"
                flags = "、".join(x["red_flags"]) if x["red_flags"] else "—"
                print(f"  {x['symbol']:9s} {x['verdict_code']:11s} FCF收益 {y:>7s} 价差 {sp:>9s} 红旗: {flags}")
            print("  （verdict_code: margin 有安全边际 / edge 贴边 / no_margin 无 / negative FCF为负 / unavailable 不可得）")
        return 0
    if not a.symbol:
        ap.error("需要 --symbol 或 --watchlist")
    r = analyze(a.symbol, with_insider=not a.no_insider)
    if a.json:
        print(json.dumps(r, ensure_ascii=False, indent=2, default=str))
    else:
        print(format_report(r))
    return 0


if __name__ == "__main__":
    sys.exit(main())
