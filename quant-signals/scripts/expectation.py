#!/usr/bin/env python3
"""预期与筹码（Expectation & Chips）—— 卖方预期迁移 + 内部人交易 + 财报 surprise

**做什么**：把 Finnhub 三块数据整理成「报告里能直接引用的事实」——
  1) 卖方预期：分析师评级按月分布（strong-buy / buy / hold / sell / strong-sell）、
     加权评分（1–5）、buy 侧/持有/卖侧的**环比迁移**、近几期趋势
  2) 内部人筹码：近 N 天 Form 4/5 逐笔 → 公开市场买入（P）/ 卖出（S）笔数与股数、
     机械交易（授予 A / 缴税 F / 行权 M …）笔数、净股数、金额、最大几笔；
     月度内部人情绪 MSPR
  3) 财报 surprise：近 4 季 actual vs estimate、超预期家数、最近一期与均值

**不做什么**：不判断利多利空、不判断「预期是否已兑现」、不降级/升级——
那是模型的事（写进报告「预期与筹码」段，校验器要求有数字或注明数据不可得）。

数据：`quant-core/scripts/finnhub_client.py`（Finnhub 免费档，仅美股、60 次/分）。
脚本只做取数 + 确定性统计，口径边界会自动附在摘要末尾。

用法：
    python3 expectation.py --symbol NVDA.US
    python3 expectation.py --symbol NVDA.US --days 90 --json
    from expectation import analyze, format_digest
"""

from __future__ import annotations

# --- 跨 skill 路径引导（勿删）---
import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _bootstrap as _bs
_bs.ensure_paths("signals", _Path(__file__).resolve().parent.parent)
# --- end ---

import argparse
import json
from datetime import date

import finnhub_client as fh

BOUNDARY = ("⚠️ 口径：Finnhub 免费档（仅美股、60 次/分）；分析师评级是按月快照（滞后确认，不是实时观点）；"
            "内部人 Form 4/5 有申报滞后且含授予/缴税/行权等机械交易；财报会计口径 Finnhub 未声明"
            "（通常非 GAAP），免费档只有 4 个季度。")
JUDGE_HINT = ("  ↑ 以上只是事实与确定性统计。「预期是否已兑现 / 已反映在价格」「内部人卖出是否值得担心」"
              "由模型判断后写进报告「预期与筹码」段。")


# ---------------------------------------------------------------- 确定性统计

def rating_score(r: dict) -> float | None:
    """加权评分 1–5（强买=5 … 强卖=1）；无分析师返回 None。"""
    tot = r["strong_buy"] + r["buy"] + r["hold"] + r["sell"] + r["strong_sell"]
    if tot <= 0:
        return None
    s = 5 * r["strong_buy"] + 4 * r["buy"] + 3 * r["hold"] + 2 * r["sell"] + r["strong_sell"]
    return round(s / tot, 2)


def summarize_ratings(recs: list[dict]) -> dict:
    """recs 需最新在前。返回最新/上期分布 + 环比迁移 + 近几期趋势。"""
    if not recs:
        return {"available": False}

    def bundle(r: dict) -> dict:
        tot = r["strong_buy"] + r["buy"] + r["hold"] + r["sell"] + r["strong_sell"]
        return {
            "period": r["period"][:7],
            "total": tot,
            "strong_buy": r["strong_buy"], "buy": r["buy"], "hold": r["hold"],
            "sell": r["sell"], "strong_sell": r["strong_sell"],
            "buy_side": r["strong_buy"] + r["buy"],
            "sell_side": r["sell"] + r["strong_sell"],
            "score": rating_score(r),
        }

    cur = bundle(recs[0])
    prev = bundle(recs[1]) if len(recs) > 1 else None
    delta = None
    if prev:
        delta = {
            "buy_side": cur["buy_side"] - prev["buy_side"],
            "hold": cur["hold"] - prev["hold"],
            "sell_side": cur["sell_side"] - prev["sell_side"],
            "score": (round(cur["score"] - prev["score"], 2)
                      if cur["score"] is not None and prev["score"] is not None else None),
        }
    return {
        "available": True,
        "latest": cur,
        "prev": prev,
        "delta": delta,
        "history": [bundle(r) for r in recs[:6]],
    }


def summarize_insiders(tx: list[dict], sent: list[dict], days: int = 90) -> dict:
    """内部人交易确定性统计：P/S 分开、机械交易单列、净股数、金额、最大几笔、MSPR。"""
    plain = [t for t in tx if not t.get("is_derivative")]
    deriv = [t for t in tx if t.get("is_derivative")]
    buys = [t for t in plain if t["code"] == "P"]
    sells = [t for t in plain if t["code"] == "S"]
    mech = [t for t in plain if t["code"] not in ("P", "S")]

    def _amt(rows: list[dict]) -> tuple[float, int]:
        v, unpriced = 0.0, 0
        for t in rows:
            if t["price"] > 0:
                v += abs(t["change"]) * t["price"]
            else:
                unpriced += 1
        return round(v), unpriced

    buy_amt, buy_unpriced = _amt(buys)
    sell_amt, sell_unpriced = _amt(sells)
    # 只挑公开市场买卖（P/S）里金额/股数最大的几笔；授予/缴税/行权是机械交易，不列入
    top = sorted(buys + sells,
                 key=lambda t: (abs(t["change"]) * (t["price"] or 0), abs(t["change"])),
                 reverse=True)[:3]
    return {
        "available": bool(tx),
        "window_days": days,
        "n_total": len(plain),
        "n_derivative": len(deriv),
        "open_buy": {"n": len(buys), "shares": sum(abs(t["change"]) for t in buys),
                     "value_usd": buy_amt, "unpriced": buy_unpriced},
        "open_sell": {"n": len(sells), "shares": sum(abs(t["change"]) for t in sells),
                      "value_usd": sell_amt, "unpriced": sell_unpriced},
        "mechanical": {"n": len(mech),
                       "by_code": _count_codes(mech)},
        "net_shares": sum(t["change"] for t in plain),
        "net_open_market_shares": (sum(t["change"] for t in buys) + sum(t["change"] for t in sells)),
        "top": [{"date": t["trade_date"], "name": t["name"], "code": t["code"],
                 "code_meaning": t["code_meaning"], "change": t["change"],
                 "price": t["price"]} for t in top],
        "sentiment": {
            "available": bool(sent),
            "latest": ({"ym": f"{sent[-1]['year']}-{sent[-1]['month']:02d}",
                        "mspr": round(sent[-1]["mspr"], 1),
                        "change": sent[-1]["change"]} if sent else None),
            "recent": [{"ym": f"{s['year']}-{s['month']:02d}", "mspr": round(s["mspr"], 1)}
                       for s in sent[-6:]],
        },
    }


def _count_codes(rows: list[dict]) -> dict:
    out: dict[str, int] = {}
    for t in rows:
        k = t["code"] or "?"
        out[k] = out.get(k, 0) + 1
    return out


def summarize_earnings(rows: list[dict]) -> dict:
    """近 N 季 actual vs estimate：超预期家数、最近一期、均值。"""
    if not rows:
        return {"available": False}
    valid = [r for r in rows if r.get("surprise_pct") is not None]
    beats = [r for r in valid if (r.get("surprise") or 0) > 0]
    latest = rows[0]
    return {
        "available": True,
        "quarters": len(rows),
        "beats": len(beats),
        "beat_rate": (round(len(beats) / len(valid), 2) if valid else None),
        "avg_surprise_pct": (round(sum(r["surprise_pct"] for r in valid) / len(valid), 2)
                             if valid else None),
        "latest": {"period": latest["period"], "actual": latest.get("actual"),
                   "estimate": latest.get("estimate"),
                   "surprise_pct": latest.get("surprise_pct")},
        "history": [{"period": r["period"], "actual": r.get("actual"),
                     "estimate": r.get("estimate"),
                     "surprise_pct": r.get("surprise_pct")} for r in rows],
    }


def build_summary(symbol: str, recs: list[dict], tx: list[dict],
                  sent: list[dict], earn: list[dict], days: int = 90) -> dict:
    return {
        "symbol": fh._norm_symbol(symbol),
        "as_of": date.today().isoformat(),
        "days": days,
        "ratings": summarize_ratings(recs),
        "insiders": summarize_insiders(tx, sent, days=days),
        "earnings": summarize_earnings(earn),
    }


# ---------------------------------------------------------------- 取数（部分失败不阻断）

def analyze(symbol: str, days: int = 90) -> dict:
    """取 Finnhub 三块数据并汇总；单块失败只记入 errors，不影响其它块。"""
    sym = fh._norm_symbol(symbol)          # 非美股 / 非法代码直接抛 FinnhubError
    errors: list[str] = []
    recs, tx, sent, earn = [], [], [], []
    try:
        recs = fh.recommendations(sym, limit=12)
    except Exception as e:  # noqa: BLE001
        errors.append(f"ratings: {type(e).__name__}: {str(e)[:120]}")
    try:
        tx = fh.insider_transactions(sym, days=days)
    except Exception as e:  # noqa: BLE001
        errors.append(f"insider_tx: {type(e).__name__}: {str(e)[:120]}")
    try:
        sent = fh.insider_sentiment(sym, months=12)
    except Exception as e:  # noqa: BLE001
        errors.append(f"insider_sentiment: {type(e).__name__}: {str(e)[:120]}")
    try:
        earn = fh.earnings(sym)
    except Exception as e:  # noqa: BLE001
        errors.append(f"earnings: {type(e).__name__}: {str(e)[:120]}")
    summary = build_summary(sym, recs, tx, sent, earn, days=days)
    return {"symbol": sym, "days": days, "summary": summary, "errors": errors,
            "ok": not (len(errors) == 4)}


# ---------------------------------------------------------------- 展示

def _usd(v: float) -> str:
    if v >= 1e9:
        return f"${v / 1e9:.2f}B"
    if v >= 1e6:
        return f"${v / 1e6:.1f}M"
    if v >= 1e3:
        return f"${v / 1e3:.0f}K"
    return f"${v:,.0f}"


def format_digest(res: dict) -> str:
    s = res["summary"]
    sym = s["symbol"]
    L = [f"🎯 预期与筹码 · {sym}（Finnhub 免费档，内部人窗口近 {s.get('days', 90)} 天，数据截至 {s['as_of']}）"]

    r = s.get("ratings") or {}
    if r.get("available"):
        c = r["latest"]
        L.append(f"  【卖方预期】{c['period']}：{c['total']} 家 ｜ 强买 {c['strong_buy']} / 买 {c['buy']} / "
                 f"持有 {c['hold']} / 卖 {c['sell']} / 强卖 {c['strong_sell']} ｜ 加权 {c['score']:.2f}/5")
        p, d = r.get("prev"), r.get("delta")
        if p and d:
            L.append(f"     环比 {p['period']}：buy 侧 {p['buy_side']} → {c['buy_side']}（{d['buy_side']:+d}）· "
                     f"持有 {p['hold']} → {c['hold']}（{d['hold']:+d}）· "
                     f"卖侧 {p['sell_side']} → {c['sell_side']}（{d['sell_side']:+d}）· "
                     f"加权 {p['score']:.2f} → {c['score']:.2f}（{d['score']:+.2f}）")
        hist = r.get("history") or []
        if len(hist) > 2:
            L.append("     近 %d 期加权：%s" % (len(hist), " → ".join(
                f"{h['period']} {h['score']:.2f}" for h in reversed(hist))))
    else:
        L.append("  【卖方预期】无数据")

    ins = s.get("insiders") or {}
    if ins.get("available"):
        ob, os_ = ins["open_buy"], ins["open_sell"]
        mech = ins["mechanical"]
        L.append(f"  【内部人 · 近 {ins['window_days']} 天】交易 {ins['n_total']} 笔"
                 + (f"（另有衍生品 {ins['n_derivative']} 笔）" if ins.get("n_derivative") else "")
                 + f"：公开市场买入 P {ob['n']} 笔 / 卖出 S {os_['n']} 笔；机械交易 {mech['n']} 笔")
        seg = [f"净股数 {ins['net_shares']:+,d}（公开市场 {ins['net_open_market_shares']:+,d}）"]
        if ob["n"]:
            seg.append(f"买入金额约 {_usd(ob['value_usd'])}"
                       + (f"（{ob['unpriced']} 笔价格未披露）" if ob["unpriced"] else ""))
        if os_["n"]:
            seg.append(f"卖出金额约 {_usd(os_['value_usd'])}"
                       + (f"（{os_['unpriced']} 笔价格未披露）" if os_["unpriced"] else ""))
        L.append("     " + " · ".join(seg))
        if ins.get("top"):
            bits = []
            for t in ins["top"]:
                px = f"@${t['price']:.2f}" if t["price"] else "@未披露"
                bits.append(f"{t['date']} {t['name'][:16]} {t['code']} {t['change']:+,d} {px}")
            L.append("     公开市场最大 3 笔：" + "；".join(bits))
        st = ins.get("sentiment") or {}
        if st.get("available") and st.get("latest"):
            la = st["latest"]
            L.append(f"     内部人情绪 MSPR 最新 {la['ym']}：{la['mspr']:+.1f}"
                     f"（月度净变动 {la['change']:+,d} 股）；近几月："
                     + " · ".join(f"{x['ym']} {x['mspr']:+.1f}" for x in st.get("recent") or []))
    else:
        L.append("  【内部人】无数据")

    e = s.get("earnings") or {}
    if e.get("available"):
        la = e["latest"]
        sp = f"{la['surprise_pct']:+.2f}%" if la.get("surprise_pct") is not None else "n/a"
        avg = f"{e['avg_surprise_pct']:+.2f}%" if e.get("avg_surprise_pct") is not None else "n/a"
        L.append(f"  【财报 surprise】近 {e['quarters']} 季 {e['beats']}/{e['quarters']} 超预期"
                 f" ｜ 最近 {la['period']} actual {la['actual']} vs est {la['estimate']}（{sp}）"
                 f" ｜ 均值 {avg}")
    else:
        L.append("  【财报 surprise】无数据")

    for err in res.get("errors") or []:
        L.append(f"  ⚠️ 部分数据获取失败：{err}")
    L.append("  " + BOUNDARY)
    L.append(JUDGE_HINT)
    return "\n".join(L)


# ---------------------------------------------------------------- CLI

def main() -> int:
    ap = argparse.ArgumentParser(description="预期与筹码：分析师预期迁移 + 内部人交易 + 财报 surprise")
    ap.add_argument("--symbol", required=True, help="美股代码，如 NVDA.US")
    ap.add_argument("--days", type=int, default=90, help="内部人交易回看天数（默认 90）")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    try:
        res = analyze(a.symbol, days=a.days)
    except fh.FinnhubError as e:
        print(f"❌ {e}", file=_sys.stderr)
        return 2
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=2, default=str))
        return 0
    print(format_digest(res))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
