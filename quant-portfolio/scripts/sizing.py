"""短线仓位计算（固定风险法 + 预算/单票上限 + 波动率系数）

口径（与 references/short-term-playbook.md 一致）：
  短线预算     = 权益 × 20%
  单笔风险     = 权益 × 0.5%      （止损被打到就亏这么多）
  单票上限     = 权益 × 8%
  市况乘数     = regime.short_route()["size_mult"] （TREND_UP 1.0 / RANGE·NEUTRAL 0.75 / DOWN 0.5 / CRISIS 0）
  波动率系数   = kelly.volatility_factor(VIX)        （VIX 越高仓位越小）
  股数 = floor(风险金额 / (入场 − 止损))，再用单票上限与剩余预算封顶

返回的 capped_by 会写明到底被哪条约束卡住——实盘下单前要能解释每一股。
"""
from __future__ import annotations

import math

try:                                  # 供 short_daily 等外部直接取用
    from kelly import volatility_factor
except Exception:                     # pragma: no cover
    def volatility_factor(vix):       # 与 kelly.volatility_factor 同口径的降级实现
        if vix is None:
            return 1.0
        if vix < 15:
            return 1.0
        if vix < 20:
            return 0.9
        if vix < 25:
            return 0.75
        if vix < 30:
            return 0.5
        return 0.3


def short_size(equity: float, entry: float, stop: float, *,
               budget_pct: float = 0.20,
               risk_pct: float = 0.005,
               single_cap_pct: float = 0.08,
               size_mult: float = 1.0,
               vix: float | None = None,
               used_budget: float = 0.0,
               cash: float | None = None,
               open_positions: int = 0,
               max_positions: int = 5) -> dict:
    """算出一笔短线做多的股数。不满足任何一条 → shares=0 并给出 reject 原因。"""
    out = {"shares": 0, "notional": 0.0, "notional_pct": 0.0,
           "risk_pct_actual": 0.0, "capped_by": [], "reject": ""}
    if equity <= 0:
        out["reject"] = "权益未知/为 0（先在 portfolio.py --set-cash 或传 --equity）"
        return out
    if entry <= 0 or stop <= 0 or stop >= entry:
        out["reject"] = "入场价必须高于止损价"
        return out
    if size_mult <= 0:
        out["reject"] = "市况乘数为 0（CRISIS 禁止开仓）"
        return out
    if open_positions >= max_positions:
        out["reject"] = f"短线持仓已达上限 {max_positions} 笔"
        return out

    vf = volatility_factor(vix)
    eff = size_mult * vf
    per_share_risk = entry - stop
    risk_amt = equity * risk_pct * eff
    by_risk = int(math.floor(risk_amt / per_share_risk))

    single_cap_amt = equity * single_cap_pct
    by_single = int(math.floor(single_cap_amt / entry))

    budget_left = max(0.0, equity * budget_pct * size_mult - used_budget)
    by_budget = int(math.floor(budget_left / entry))

    # 现金约束：没有现金就买不了（portfolio.json 的 cash 为 0 时不能凭空下单）
    by_cash = int(math.floor(cash / entry)) if cash is not None else None

    shares = min([x for x in (by_risk, by_single, by_budget, by_cash) if x is not None])
    min_lot = False
    if shares <= 0:
        # 小账户/高价股：按风险预算算出 0 股，但 1 股的市值仍在单票上限与预算内 → 允许买 1 股
        # （否则「0.5% 风险 + 高股价」会让小账户永远买不了任何票）。实际风险比例在返回里写清。
        if by_single >= 1 and by_budget >= 1 and by_risk < 1 and (by_cash is None or by_cash >= 1):
            shares = 1
            min_lot = True
        else:
            out["reject"] = (f"算出来 0 股：by_risk={by_risk} by_single={by_single} "
                             f"by_budget={by_budget}"
                             + (f" by_cash={by_cash}" if by_cash is not None else "")
                             + "（预算/现金不足或止损太宽）")
            return out

    if shares == by_budget and by_budget < by_risk and by_budget < by_single:
        out["capped_by"].append("短线预算")
    if shares == by_single and by_single < by_risk:
        out["capped_by"].append("单票上限")
    if min_lot:
        out["capped_by"].append("最小1股（风险略超单笔预算）")
    elif shares == by_risk:
        out["capped_by"].append("单笔风险")
    if by_cash is not None and shares == by_cash and by_cash < min(by_risk, by_single, by_budget):
        out["capped_by"].append("可用现金")

    notional = shares * entry
    out.update({
        "shares": int(shares),
        "notional": round(notional, 2),
        "notional_pct": round(notional / equity * 100, 2),
        "risk_amount": round(shares * per_share_risk, 2),
        "risk_pct_actual": round(shares * per_share_risk / equity * 100, 3),
        "effective_mult": round(eff, 3),
        "vol_factor": vf,
        "budget_left": round(budget_left, 2),
    })
    return out


def thesis_size(equity: float, entry: float, stop: float, *, risk_pct: float = 0.25,
                position_cap_pct: float = 1.0, target: float | None = None) -> dict:
    """观点卡（thesis）仓位：先定风险、再反推股数（2027-01-02 新增）。

    口径（与 thesis-card.md 一致）：
      观点仓上限   = 权益 × 1%（position_cap_pct）
      单笔风险预算 = 权益 × 0.25%（risk_pct；保底 0.05%，观点轨道不是统计证据）
      股数 = floor( 风险预算 / (入场 − 止损) )，再用观点仓上限封顶；不足 1 股 → 0 并说明。
    返回 capped_by 写明哪条约束卡住。
    """
    out = {"shares": 0, "notional": 0.0, "notional_pct": 0.0, "risk_amount": 0.0,
           "risk_pct_actual": 0.0, "capped_by": [], "reject": ""}
    if equity <= 0 or entry <= 0 or stop <= 0 or stop >= entry:
        out["reject"] = "权益>0 且 入场>止损>0 才可算"
        return out
    per_share = entry - stop
    risk_amt = equity * risk_pct / 100.0
    by_risk = int(math.floor(risk_amt / per_share))
    by_cap = int(math.floor(equity * position_cap_pct / 100.0 / entry))
    shares = min(by_risk, by_cap)
    if shares <= 0:
        out["reject"] = (f"0 股：止损 {per_share:.2f}/股（{(1-stop/entry)*100:.1f}%）× 1 股就超过 "
                         f"观点仓上限 {equity*position_cap_pct/100:.0f} 元，或风险预算 {risk_amt:.0f} 元不够 1 股")
        return out
    out.update({
        "shares": shares,
        "notional": round(shares * entry, 2),
        "notional_pct": round(shares * entry / equity * 100, 2),
        "risk_amount": round(shares * per_share, 2),
        "risk_pct_actual": round(shares * per_share / equity * 100, 3),
        "capped_by": (["观点仓上限"] if by_cap <= by_risk else ["单笔风险预算"]),
    })
    if target and target > entry:
        out["rr"] = round((target - entry) / per_share, 2)
    return out


def risk_budget_check(positions: list[dict], equity: float, *, max_total_risk_pct: float = 6.0,
                      max_single_pct: float = 20.0, max_sector_pct: float = 35.0) -> dict:
    """组合层面的硬上限检查（2027-01-02 新增）。

    positions: [{"symbol": "NVDA.US", "notional": 12000, "risk": 600, "sector": "ai_semis", "corr": {...}}]
      可选 "corr_group": 同组相关性 >0.8 的组名 → 合计仓位减半（risk-and-sizing.md 规则 3）
    检查：
      ① 组合总止损风险 ≤ max_total_risk_pct% 权益（6%）
      ② 单票 ≤ max_single_pct%（20%）
      ③ 同行业 ≤ max_sector_pct%（35%）
    返回 violations 列表（空 = 通过）。
    """
    out = {"violations": [], "n": len(positions or []), "total_risk_pct": 0.0,
           "positions_pct": 0.0}
    if not equity or equity <= 0:
        out["violations"].append("权益未知/为 0")
        return out
    tot_risk = 0.0
    tot_notional = 0.0
    by_sector: dict = {}
    by_corr: dict = {}
    for pos in positions or []:
        notion = float(pos.get("notional") or 0)
        risk = float(pos.get("risk") or 0)
        tot_risk += risk
        tot_notional += notion
        sym = pos.get("symbol") or "?"
        if notion / equity * 100 > max_single_pct:
            out["violations"].append(f"{sym} 单票 {notion/equity*100:.1f}% > {max_single_pct}%")
        sec = pos.get("sector") or "未分类"
        by_sector[sec] = by_sector.get(sec, 0) + notion
        cg = pos.get("corr_group")
        if cg:
            by_corr[cg] = by_corr.get(cg, 0) + notion
    out["total_risk_pct"] = round(tot_risk / equity * 100, 2)
    out["positions_pct"] = round(tot_notional / equity * 100, 2)
    if out["total_risk_pct"] > max_total_risk_pct:
        out["violations"].append(f"组合总止损风险 {out['total_risk_pct']}% > {max_total_risk_pct}%")
    for sec, ntn in by_sector.items():
        if ntn / equity * 100 > max_sector_pct:
            out["violations"].append(f"行业 {sec} {ntn/equity*100:.1f}% > {max_sector_pct}%")
    for cg, ntn in by_corr.items():
        if ntn / equity * 100 > max_sector_pct:
            out["violations"].append(f"高相关组 {cg} {ntn/equity*100:.1f}% > {max_sector_pct}%（相关性>0.8 应减半）")
    return out


def portfolio_corr_matrix(returns: dict) -> dict:
    """相关性矩阵 + 高相关组（>0.8）标注（2027-01-02）。

    returns: {symbol: pd.Series 日收益}（长度不同会按共同索引对齐）
    返回 {"matrix": {...}, "high_corr_pairs": [...]}。
    """
    import pandas as pd
    if not returns:
        return {"matrix": {}, "high_corr_pairs": []}
    df = pd.DataFrame(returns).dropna(how="all")
    corr = df.corr().round(2)
    pairs = []
    syms = list(corr.columns)
    for i in range(len(syms)):
        for j in range(i + 1, len(syms)):
            v = corr.iloc[i, j]
            if v == v and v > 0.8:
                pairs.append({"a": syms[i], "b": syms[j], "corr": float(v)})
    return {"matrix": corr.to_dict(), "high_corr_pairs": pairs}
