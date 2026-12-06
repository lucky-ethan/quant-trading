"""持仓组合层：真实敞口、浮盈亏、权重、风险、beta、回撤

用法：
    python3 portfolio.py                       # 看组合
    python3 portfolio.py --add NVDA.US:100:157 # 加仓（代码:股数:成本）
    python3 portfolio.py --remove NVDA.US
    python3 portfolio.py --set-cash 5000
    python3 portfolio.py --json                # 机器可读
"""

from __future__ import annotations


# --- 跨 skill 路径引导（勿删）---
import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _bootstrap as _bs
_bs.ensure_paths("portfolio", _Path(__file__).resolve().parent.parent)
# --- end ---

import argparse
import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

import indicators as ind
from data_adapter import DataError, completed_bars, get_provider

BASE = Path(__file__).resolve().parent.parent
CFG = BASE / "config" / "positions.json"
OUT = BASE / "output"
HIST = OUT / "equity_history.jsonl"

DEFAULT = {"cash": 0.0, "positions": [], "updated": ""}


# ---------------------------------------------------------------- 配置

def load() -> dict:
    if CFG.exists():
        try:
            return {**DEFAULT, **json.loads(CFG.read_text(encoding="utf-8"))}
        except Exception:
            pass
    return {"cash": 0.0, "positions": [], "updated": ""}


def save(cfg: dict) -> None:
    cfg["updated"] = datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d %H:%M")
    CFG.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


def add_position(cfg: dict, symbol: str, shares: float, cost: float, sector: str = ""):
    for p in cfg["positions"]:
        if p["symbol"] == symbol:
            total_sh = p["shares"] + shares
            p["cost"] = round((p["cost"] * p["shares"] + cost * shares) / total_sh, 4) if total_sh else cost
            p["shares"] = total_sh
            if sector:
                p["sector"] = sector
            return
    cfg["positions"].append({"symbol": symbol, "shares": shares, "cost": cost,
                             "sector": sector, "opened": datetime.now().strftime("%Y-%m-%d")})


# ---------------------------------------------------------------- 计算

def analyze(cfg: dict) -> dict:
    p = get_provider()
    positions = [x for x in cfg["positions"] if x.get("shares", 0) > 0]
    cash = float(cfg.get("cash", 0.0))

    if not positions:
        return {"empty": True, "cash": cash, "equity": cash, "positions": []}

    # 取数：报价 + 日线（算 ATR/beta）
    quotes = {q["symbol"]: q for q in p.quote([x["symbol"] for x in positions] + ["SPY.US"])}
    rows = []
    returns = {}
    spy_ret = None

    try:
        spy_df = completed_bars(p.kline("SPY.US", "day", 120))
        spy_ret = spy_df["close"].pct_change().dropna()
    except DataError:
        spy_df = None

    for pos in positions:
        sym = pos["symbol"]
        q = quotes.get(sym, {})
        last = q.get("last") or pos["cost"]
        mv = last * pos["shares"]
        cost_basis = pos["cost"] * pos["shares"]
        pnl = mv - cost_basis
        pnl_pct = (last / pos["cost"] - 1) * 100 if pos["cost"] else 0.0

        atr_v, beta, adx_v = None, None, None
        try:
            df = completed_bars(p.kline(sym, "day", 300))
            e = ind.enrich(df)
            atr_v = float(e["atr"].iloc[-1]) if pd.notna(e["atr"].iloc[-1]) else None
            adx_v = float(e["adx"].iloc[-1]) if pd.notna(e["adx"].iloc[-1]) else None
            r = df["close"].pct_change().dropna()
            returns[sym] = r
            if spy_ret is not None:
                j = r.index.intersection(spy_ret.index)
                if len(j) > 30:
                    rr, rb = r.loc[j], spy_ret.loc[j]
                    if np.var(rb, ddof=1) > 0:
                        beta = float(np.cov(rr, rb, ddof=1)[0, 1] / np.var(rb, ddof=1))
        except DataError:
            pass

        stop_2atr = round(last - 2 * atr_v, 2) if atr_v else None
        risk_usd = round((last - stop_2atr) * pos["shares"], 2) if stop_2atr else None

        rows.append({
            "symbol": sym,
            "shares": pos["shares"],
            "cost": round(pos["cost"], 2),
            "last": round(last, 2),
            "mv": round(mv, 2),
            "pnl": round(pnl, 2),
            "pnl_pct": round(pnl_pct, 2),
            "atr": round(atr_v, 2) if atr_v else None,
            "adx": round(adx_v, 1) if adx_v else None,
            "beta": round(beta, 2) if beta else None,
            "stop_2atr": stop_2atr,
            "risk_usd": risk_usd,
            "sector": pos.get("sector", "") or "未分类",
        })

    total_mv = sum(r["mv"] for r in rows)
    equity = cash + total_mv
    for r in rows:
        r["weight"] = round(r["mv"] / equity * 100, 1) if equity else 0.0
        r["risk_pct"] = round(r["risk_usd"] / equity * 100, 2) if (equity and r["risk_usd"]) else None

    # 组合 beta（市值加权）
    betas = [(r["mv"], r["beta"]) for r in rows if r["beta"] is not None]
    port_beta = round(sum(m * b for m, b in betas) / sum(m for m, _ in betas), 2) if betas else None

    # 行业敞口
    sector = {}
    for r in rows:
        sector[r["sector"]] = round(sector.get(r["sector"], 0) + r["mv"], 2)
    sector_pct = {k: round(v / equity * 100, 1) for k, v in sector.items()} if equity else {}

    # 相关性矩阵
    corr = None
    if len(returns) >= 2:
        ret_df = pd.DataFrame(returns).dropna()
        if len(ret_df) > 30:
            corr = ret_df.corr().round(2)

    # 回撤（基于净值历史）
    peak = equity
    if HIST.exists():
        try:
            hist = [json.loads(l) for l in HIST.read_text(encoding="utf-8").splitlines() if l.strip()]
            if hist:
                peak = max(peak, max(h["equity"] for h in hist))
        except Exception:
            pass
    dd = (equity / peak - 1) * 100 if peak else 0.0

    return {
        "equity": round(equity, 2),
        "cash": round(cash, 2),
        "positions_value": round(total_mv, 2),
        "cash_pct": round(cash / equity * 100, 1) if equity else 0.0,
        "unrealized_pnl": round(sum(r["pnl"] for r in rows), 2),
        "unrealized_pnl_pct": round(sum(r["pnl"] for r in rows) / (total_mv - sum(r["pnl"] for r in rows)) * 100, 2)
                             if (total_mv - sum(r["pnl"] for r in rows)) else 0.0,
        "portfolio_beta": port_beta,
        "sector_pct": sector_pct,
        "correlation": corr.to_dict() if corr is not None else None,
        "drawdown_pct": round(dd, 2),
        "total_risk_pct": round(sum(r["risk_pct"] or 0 for r in rows), 2),
        "positions": rows,
        "as_of": datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d %H:%M"),
    }


def append_history(res: dict) -> None:
    if res.get("empty"):
        return
    if not OUT.exists():
        OUT.mkdir(parents=True, exist_ok=True)
    rec = {"ts": datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(timespec="seconds"),
           "equity": res["equity"], "cash": res["cash"],
           "positions_value": res["positions_value"], "drawdown_pct": res["drawdown_pct"]}
    with HIST.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def _template_render(res: dict) -> str | None:
    """尝试用 workflow 的模板渲染；不可用则返回 None（回退内置格式）。"""
    try:
        import template as _tpl
        if not _tpl.has_template("portfolio-report.md"):
            return None
        rows = []
        for r in res.get("positions", []):
            rows.append({
                "symbol": r["symbol"], "shares": int(r["shares"]),
                "cost": r["cost"], "last": r["last"], "mv": r["mv"],
                "pnl": f"{r['pnl']:+,.2f}", "pnl_pct": f"{r['pnl_pct']:+.2f}",
                "weight": r["weight"], "beta": r["beta"] or "—",
                "stop_2atr": r["stop_2atr"] or "—",
                "risk_pct": r["risk_pct"] or "—",
                "sector": r["sector"],
            })
        tr = res.get("total_risk_pct") or 0
        beta = res.get("portfolio_beta") or 0
        max_w = max((r["weight"] for r in res.get("positions", [])), default=0)
        ctx = {
            "as_of": res.get("as_of", ""),
            "equity": f"{res['equity']:,.2f}",
            "cash": f"{res['cash']:,.2f}",
            "cash_pct": res.get("cash_pct"),
            "positions_value": f"{res['positions_value']:,.2f}",
            "unrealized_pnl": f"{res['unrealized_pnl']:+,.2f}",
            "unrealized_pnl_pct": f"{res['unrealized_pnl_pct']:+.2f}",
            "portfolio_beta": res.get("portfolio_beta"),
            "drawdown_pct": res.get("drawdown_pct"),
            "total_risk_pct": tr,
            "rows": rows,
            "sector_pct": "｜".join(f"{k} {v}%" for k, v in
                                   sorted((res.get("sector_pct") or {}).items(),
                                          key=lambda x: -x[1])),
            "risk_verdict": "✅ 健康" if tr <= 6 else f"⚠️ 超标 {tr/6:.1f} 倍",
            "beta_verdict": "✅ 健康" if beta < 1.2 else "⚠️ 偏高",
            "weight_verdict": "✅ 健康" if max_w < 20 else f"⚠️ 超标 {max_w/20:.1f} 倍",
            "max_weight": max_w,
        }
        if res.get("correlation"):
            import pandas as pd
            ctx["correlation"] = "```\n" + pd.DataFrame(res["correlation"]).to_string() + "\n```"
        return _tpl.render_file("portfolio-report.md", ctx)
    except Exception:
        return None


def render(res: dict) -> str:
    if res.get("empty"):
        return f"组合为空。现金 {res['cash']:.2f}\n用 --add SYMBOL:股数:成本 添加持仓。"

    _t = _template_render(res)
    if _t:
        return _t

    lines = [f"组合净值 {res['equity']:,.2f}｜现金 {res['cash']:,.2f}（{res['cash_pct']}%）"
             f"｜持仓市值 {res['positions_value']:,.2f}",
             f"浮动盈亏 {res['unrealized_pnl']:+,.2f}（{res['unrealized_pnl_pct']:+.2f}%）"
             f"｜组合 beta {res['portfolio_beta']}｜当前回撤 {res['drawdown_pct']:.2f}%"
             f"｜全部止损风险 {res['total_risk_pct']}%",
             ""]

    df = pd.DataFrame(res["positions"])
    cols = ["symbol", "shares", "cost", "last", "mv", "pnl", "pnl_pct",
            "weight", "beta", "stop_2atr", "risk_pct", "sector"]
    cols = [c for c in cols if c in df.columns]
    lines.append(df[cols].to_string(index=False))

    if res["sector_pct"]:
        lines.append("\n行业敞口：" + "｜".join(f"{k} {v}%" for k, v in
                                              sorted(res["sector_pct"].items(), key=lambda x: -x[1])))
    if res["correlation"]:
        corr = pd.DataFrame(res["correlation"])
        lines.append("\n相关性：\n" + corr.to_string())
        high = [(a, b, corr.loc[a, b]) for i, a in enumerate(corr.index)
                for b in corr.columns[i + 1:] if corr.loc[a, b] >= 0.8]
        if high:
            lines.append("⚠️ 高相关（≥0.8）：" + "、".join(f"{a}/{b}({v})" for a, b, v in high)
                         + " → 同向叠加，合计仓位应减半")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--add", help="SYMBOL:股数:成本，如 NVDA.US:100:157")
    ap.add_argument("--sector", default="", help="配合 --add 标注行业")
    ap.add_argument("--remove")
    ap.add_argument("--set-cash", type=float, dest="set_cash")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--no-history", action="store_true", help="不写入净值历史")
    args = ap.parse_args()

    cfg = load()
    if args.add:
        sym, sh, cost = args.add.split(":")
        add_position(cfg, sym, float(sh), float(cost), args.sector)
        save(cfg)
        print(f"已添加/加仓 {sym} {sh} 股 @ {cost}")
    if args.remove:
        before = len(cfg["positions"])
        cfg["positions"] = [p for p in cfg["positions"] if p["symbol"] != args.remove]
        save(cfg)
        print(f"已移除 {args.remove}（{before} → {len(cfg['positions'])}）")
    if args.set_cash is not None:
        cfg["cash"] = args.set_cash
        save(cfg)
        print(f"现金设为 {args.set_cash}")

    res = analyze(cfg)
    if not args.no_history:
        append_history(res)

    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2, default=str))
    else:
        print()
        print(render(res))


if __name__ == "__main__":
    main()
