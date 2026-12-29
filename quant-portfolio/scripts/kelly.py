"""凯利公式仓位模块

核心：f* = (b·p − q) / b
      实际仓位 = f* × 折扣（半凯利 0.5）

三条设计原则：
  1. 胜率必须保守估计——回测胜率打折，宁可用 0.45 也不要用回测的 0.60
  2. 默认半凯利——凯利曲线的右侧是悬崖，左侧只是少赚
  3. 波动率高时进一步降仓——VIX 高说明环境不稳，p 更不可信

判定阈值（2026-12-29 按半凯利口径重定）：
  - 优势强度 edge_grade：看理论 f*（与半凯利/环境无关）——<10% 弱 / 10–20% 中等 / 20–30% 强 / ≥30% 可疑
  - 执行仓位 position_level：看最终仓位——<2% 试探 / 2–7% 标准 / 7–15% 偏重 / ≥15% 重仓（仅在上限内）
  旧阈值 5/15/25 是拿全凯利后的数当基准，半凯利+波动+闸门后公平优势（f*≈20%）只剩 ~5%，故重定。

用法：
    python3 kelly.py --win-rate 0.55 --payoff 2.0 --equity 7300
    python3 kelly.py --from-backtest QQQ.US     # 用回测结果算
    from kelly import kelly_fraction, half_kelly, suggest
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
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent

# 胜率保守折扣：回测胜率 × 该系数
WIN_RATE_HAIRCUT = 0.85
# 从未回测时的中性假设（略低于 50%，因为要扣成本）
NEUTRAL_WIN_RATE = 0.45

# 判定阈值（2026-12-29 按半凯利口径重定）
# 旧阈值（5/15/25）是把「全凯利后的仓位」当基准拍的：半凯利 ×0.5 再乘波动率 × 闸门之后，
# 一个公平优势（f*=20%）最终只剩 ~5%，「偏重 / 悬崖」几乎永远触发不到；
# 而且默认单标的上限 max_pct=20% 时，>25% 根本不可达。
# 现在拆成两件事，各用自己的尺子：
#   EDGE     理论 f*（打折后胜率）→ 判断优势可不可信；过拟合只在 edge 上谈
#   POSITION 最终仓位（已含半凯利/波动/闸门/上限）→ 判断执行轻重，阈值按半凯利重定
EDGE_BANDS = [
    (0.10, "弱（半凯利后 <5%）"),
    (0.20, "中等（半凯利后 5–10%）"),
    (0.30, "强（需 n≥30 且样本外仍有效，否则按中等处理）"),
]
POSITION_BANDS = [
    (0.02, "极轻仓（试探）"),
    (0.07, "标准仓位"),
    (0.15, "偏重（需强优势支撑 + 组合有余量）"),
]
POSITION_HEAVY = "重仓（仅在上限内）→ 复核集中度/相关性"
EDGE_CLIFF = "可疑（f* ≥30%：先怀疑胜率/赔率被高估，几乎必然过拟合）"


def edge_grade(f_star: float) -> str:
    """优势强度（看理论凯利 f*，与半凯利/环境无关）。"""
    if f_star <= 0:
        return "无优势（不下注）"
    for hi, label in EDGE_BANDS:
        if f_star < hi:
            return label
    return EDGE_CLIFF


def position_level(f_final: float, capped: bool = False) -> str:
    """执行仓位级别（看最终仓位比例，阈值按半凯利重定）。"""
    if f_final <= 0:
        return "不下注（无优势）"
    label = POSITION_HEAVY
    for hi, lab in POSITION_BANDS:
        if f_final < hi:
            label = lab
            break
    return ("顶到单标的上限 · " if capped else "") + label


# ---------------------------------------------------------------- 基础公式

def kelly_fraction(win_rate: float, payoff: float) -> float:
    """凯利最优下注比例 f* = (b·p − q) / b

    win_rate: 胜率 p（0-1）
    payoff:   赔率 b（盈亏比，赢的幅度 ÷ 输的幅度）
    返回 0-1 之间的比例；无优势时返回 0（不做负仓位）。
    """
    if not (0 < win_rate < 1) or payoff <= 0:
        return 0.0
    p = win_rate
    q = 1 - p
    f = (payoff * p - q) / payoff
    return max(0.0, min(f, 1.0))


def half_kelly(win_rate: float, payoff: float, discount: float = 0.5) -> float:
    """半凯利：f* × discount。宁可少赚，绝不爆仓。"""
    return kelly_fraction(win_rate, payoff) * discount


def haircut_win_rate(raw: float, factor: float = WIN_RATE_HAIRCUT) -> float:
    """把回测胜率打折——因为你不知道未来的真实胜率。"""
    return max(0.01, min(raw * factor, 0.95))


# ---------------------------------------------------------------- 波动率调整

def volatility_factor(vix: float | None) -> float:
    """波动率对仓位的乘数（来自"VIX 高则降仓"的规则）。

    VIX < 15 → 1.0（环境稳，p 更可信）
    15-20    → 0.9
    20-25    → 0.75
    25-30    → 0.5
    > 30     → 0.3（系统性风险，宁可空仓）
    """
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


# ---------------------------------------------------------------- 综合建议

def suggest(win_rate: float, payoff: float, equity: float,
            price: float | None = None, discount: float = 0.5,
            vix: float | None = None, gate_mult: float = 1.0,
            haircut: bool = True, max_pct: float = 0.2,
            guard_mult: float = 1.0) -> dict:
    """给出建议仓位。

    equity:     账户总资产（现金+持仓市值，含融资时为净值）
    price:      股价（用于换算股数）
    gate_mult:  宏观/情绪闸门乘数（来自 gates.py）
    max_pct:    单标的上限（默认 20%；0.2–0.35 为合理区间）
    guard_mult: 回撤熔断乘数（来自 guard.drawdown_mult；默认 1.0）
    返回：理论凯利、半凯利、含波动率与闸门后的最终比例、金额、股数、
          edge_grade（优势强度，看理论 f*）、position_level（执行仓位级别）
    """
    p_used = haircut_win_rate(win_rate) if haircut else win_rate
    f_star = kelly_fraction(p_used, payoff)
    f_half = f_star * discount
    vf = volatility_factor(vix)
    gm = max(0.0, float(guard_mult))
    # 顺序：理论 → 半凯利 → 波动 → 闸门 → 单标的上限（grade cap）→ 回撤熔断（统降）
    # 熔断必须在上限之后：否则 L2 上限 2% 时，×0.5 仍被 2% 顶住，熔断形同虚设
    f_pre = f_half * vf * gate_mult
    capped = bool(f_pre > 0 and f_pre >= max_pct - 1e-12)
    f_capped = max(0.0, min(f_pre, max_pct))
    f_final = f_capped * gm

    out = {
        "input": {
            "win_rate_raw": round(win_rate, 3),
            "win_rate_used": round(p_used, 3),
            "payoff": payoff,
            "equity": equity,
            "discount": discount,
            "vix": vix,
            "gate_mult": gate_mult,
            "guard_mult": gm,
            "max_pct": max_pct,
        },
        "kelly_full_pct": round(f_star * 100, 2),
        "half_kelly_pct": round(f_half * 100, 2),
        "volatility_factor": vf,
        "final_pct": round(f_final * 100, 2),
        "final_amount": round(equity * f_final, 2),
        "capped": capped,
        "edge_grade": edge_grade(f_star),
        "position_level": position_level(f_final, capped),
        "verdict": position_level(f_final, capped),
    }
    if price and price > 0:
        out["suggested_shares"] = int(equity * f_final / price)
    return out


def _verdict(f: float) -> str:
    """向后兼容：等价于 position_level(f)。"""
    return position_level(f)


def compare_with_current(suggested: dict, current_shares: float,
                         price: float, equity: float) -> dict:
    """对比建议仓位与当前实际仓位——这是最有价值的一步。"""
    cur_value = current_shares * price
    cur_pct = (cur_value / equity * 100) if equity else 0
    target_amount = suggested["final_amount"]
    excess = cur_value - target_amount
    return {
        "current_shares": current_shares,
        "current_value": round(cur_value, 2),
        "current_pct": round(cur_pct, 2),
        "target_pct": suggested["final_pct"],
        "target_amount": target_amount,
        "excess_amount": round(excess, 2),
        "over_leverage": round(cur_pct / suggested["final_pct"], 2)
                        if suggested["final_pct"] > 0 else None,
        "shares_to_sell": max(0, int((excess / price))) if price > 0 else 0,
        "action": ("需减仓" if excess > 0.05 * equity else "仓位合理"),
    }


# ---------------------------------------------------------------- 从回测推胜率

def from_backtest(symbol: str = "QQQ.US", years: int = 4,
                  sizing: str = "full") -> dict:
    """用海龟回测的实际胜率与盈亏比，反推凯利仓位。"""
    import backtest as bt
    from data_adapter import completed_bars, get_provider
    from strategies import trend

    count = min(int(years * 252) + 50, 1000)
    df = completed_bars(get_provider().kline(symbol, "day", count))
    sig = trend.turtle_signals(df, symbol=symbol)["signal"]
    r = bt.run(df, sig, capital=100_000, sizing=sizing, symbol=symbol)
    m = r["metrics"]

    wins = [t["ret_pct"] for t in r["trades"] if t["pnl"] > 0]
    losses = [t["ret_pct"] for t in r["trades"] if t["pnl"] <= 0]
    avg_win = sum(wins) / len(wins) if wins else 0
    avg_loss = abs(sum(losses) / len(losses)) if losses else 1
    payoff = avg_win / avg_loss if avg_loss else 0

    return {
        "symbol": symbol,
        "trades": m["trades"],
        "win_rate": m["win_rate_pct"] / 100,
        "avg_win_pct": round(avg_win, 2),
        "avg_loss_pct": round(avg_loss, 2),
        "payoff": round(payoff, 2),
        "sample_ok": m["trades"] >= 30,
        "warning": ("" if m["trades"] >= 30
                    else f"仅 {m['trades']} 笔交易，胜率统计不可靠，必须打折使用"),
    }


# ---------------------------------------------------------------- CLI

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--win-rate", type=float, help="胜率（0.55 = 55%%）")
    ap.add_argument("--payoff", type=float, help="盈亏比（2.0 = 赢 2 输 1）")
    ap.add_argument("--equity", type=float, default=7300)
    ap.add_argument("--price", type=float)
    ap.add_argument("--discount", type=float, default=0.5, help="折扣，默认半凯利")
    ap.add_argument("--vix", type=float)
    ap.add_argument("--gate", type=float, default=1.0, help="闸门乘数")
    ap.add_argument("--guard-mult", type=float, default=None, dest="guard_mult",
                    help="回撤熔断乘数（不给则按 --dd 自动算）")
    ap.add_argument("--dd", type=float, default=None,
                    help="组合当前回撤%%（正数，12=−12%%）→ 自动换算 guard_mult")
    ap.add_argument("--from-backtest", dest="bt_symbol", help="从回测推胜率")
    ap.add_argument("--years", type=int, default=4)
    ap.add_argument("--current-shares", type=float, help="当前持股数，用于对比")
    ap.add_argument("--max-pct", type=float, default=0.2, dest="max_pct",
                    help="单标的上限（默认 0.2 = 最多 20%%）")
    ap.add_argument("--no-haircut", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    if args.bt_symbol:
        info = from_backtest(args.bt_symbol, args.years)
        print(json.dumps(info, ensure_ascii=False, indent=2))
        if info["warning"]:
            print(f"\n⚠️ {info['warning']}")
        wr, po = info["win_rate"], info["payoff"]
    elif args.win_rate and args.payoff:
        wr, po = args.win_rate, args.payoff
    else:
        ap.error("需要 --win-rate 与 --payoff，或 --from-backtest")

    gm = args.guard_mult if args.guard_mult is not None else 1.0
    if args.dd is not None:
        from guard import drawdown_mult
        gm = drawdown_mult(args.dd)["size_mult"]
    s = suggest(wr, po, args.equity, price=args.price, discount=args.discount,
                vix=args.vix, gate_mult=args.gate, haircut=not args.no_haircut,
                max_pct=args.max_pct, guard_mult=gm)

    if args.current_shares and args.price:
        s["vs_current"] = compare_with_current(s, args.current_shares,
                                               args.price, args.equity)

    if args.json:
        print(json.dumps(s, ensure_ascii=False, indent=2))
        return

    i = s["input"]
    print(f"\n胜率 {i['win_rate_raw']:.1%} → 打折后 {i['win_rate_used']:.1%}"
          f" × 赔率 {i['payoff']:.2f}")
    print(f"凯利理论仓位   {s['kelly_full_pct']:>6.2f}%　优势强度：{s['edge_grade']}")
    print(f"{int((1-i['discount'])*10)/10:.0%} 折扣后     {s['half_kelly_pct']:>6.2f}%")
    print(f"波动率系数     {s['volatility_factor']:>6.2f}  (VIX={i['vix']})")
    print(f"闸门乘数       {i['gate_mult']:>6.2f}")
    if i.get("guard_mult", 1.0) != 1.0:
        print(f"回撤熔断乘数   {i['guard_mult']:>6.2f}")
    print(f"→ 建议仓位     {s['final_pct']:>6.2f}%　≈ {s['final_amount']:,.0f} 美元")
    if "suggested_shares" in s:
        print(f"→ 建议股数     {s['suggested_shares']} 股 @ {args.price}")
    print(f"判断：{s['verdict']}")

    if "vs_current" in s:
        v = s["vs_current"]
        print(f"\n当前实际：{v['current_shares']:.0f} 股 / {v['current_pct']:.1f}%"
              f"（{v['current_value']:,.0f} 美元）")
        print(f"目标仓位：{v['target_pct']:.2f}%（{v['target_amount']:,.0f} 美元）")
        print(f"超出：{v['excess_amount']:,.0f} 美元　→ {v['action']}")
        if v["shares_to_sell"]:
            print(f"需减仓：{v['shares_to_sell']} 股")

    # 乘数链（解释为什么最后这个数这么小）
    print("\n乘数链：")
    print(f"  1. 凯利理论      {s['kelly_full_pct']:>6.2f}%")
    print(f"  2. × 半凯利 {i['discount']:.2f}   {s['half_kelly_pct']:>6.2f}%"
          f"　(去掉 {s['kelly_full_pct']-s['half_kelly_pct']:.2f}pp)")
    after_vol = s["half_kelly_pct"] * s["volatility_factor"]
    print(f"  3. × 波动 {s['volatility_factor']:.2f}     {after_vol:>6.2f}%"
          f"　(去掉 {s['half_kelly_pct']-after_vol:.2f}pp)")
    print(f"  4. × 闸门 {i['gate_mult']:.2f}     {s['final_pct']:>6.2f}%"
          f"　(去掉 {after_vol-s['final_pct']:.2f}pp)")
    if s["final_pct"] < 1:
        print("  ⚠️ 结论接近「不做」，因为多重利空叠加；这不代表算错，是环境确实差")


if __name__ == "__main__":
    main()
