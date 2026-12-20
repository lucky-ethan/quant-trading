#!/usr/bin/env python3
"""短线每日计划（1–5 个交易日）：选形态 → 定仓位 → 出决策卡 → 可选记入 journal

**本脚本只做研究与计划，不下单、不接任何券商下单接口。**
输出的是「计划 + 决策卡」，要不要执行由你自己决定（见 references/short-term-playbook.md）。

流程：
  1. 市况 + 短线路由（CRISIS 直接否决）
  2. 观察池逐只算 pullback / breakout 形态
  3. 事件闸门 / 数据完整性过滤
  4. 固定风险法算股数（20% 预算 / 0.5% 单笔风险 / 8% 单票上限 / 市况乘数 / VIX 系数）
  5. 生成计划 JSON + 短线决策卡（Markdown）
  6. `--record` 时可把计划写进 quant-history 的 journal，之后用 short_monitor.py 跟踪

用法：
    python3 short_daily.py                       # 扫描 + 计划 + 决策卡
    python3 short_daily.py --watchlist ai_semis
    python3 short_daily.py --equity 50000         # 手工指定权益（默认用 portfolio.json 算）
    python3 short_daily.py --record               # 同时记入 journal（供 short_monitor 跟踪）
    python3 short_daily.py --json
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path as _Path
from zoneinfo import ZoneInfo

# --- 跨 skill 路径引导（勿删）---
_sys = sys
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _bootstrap as _bs
_bs.ensure_paths("workflow", _Path(__file__).resolve().parent.parent)
# --- end ---

import scan
import regime as rg
import events as ev_mod
import portfolio as pf
import sizing
from data_adapter import DataError, completed_bars, get_provider, kline_integrity, trading_days
from strategies import short_term as stm

BASE = _Path(__file__).resolve().parent.parent
OUT = BASE / "output"
PLANS = OUT / "short_plans"
CARDS = OUT / "short_cards"

SETUP_HORIZON = {"pullback": 3, "breakout": 5}
EDGES_CFG = _Path(__file__).resolve().parent.parent / "config" / "short_edges.json"


def load_edges() -> dict:
    """读 setup 门控（见 config/short_edges.json）。读不到则全部按未启用处理。"""
    try:
        return json.loads(EDGES_CFG.read_text(encoding="utf-8")).get("edges", {})
    except Exception:
        return {}


def _journal():
    """延迟加载 quant-history/scripts/journal.py（workflow 的依赖链里没有 history）"""
    try:
        root = _bs.find_root(BASE)
        if root:
            p = root / "quant-history" / "scripts"
            if p.exists() and str(p) not in sys.path:
                sys.path.insert(0, str(p))
        import journal
        return journal
    except Exception:
        return None


def resolve_funds(provider, override_equity: float | None = None,
                  override_cash: float | None = None) -> tuple[float | None, float | None, str, list[str]]:
    """返回 (总权益, 可用现金, 来源, 提示)。现金/权益都是可选的：
    - 给了就用于算股数与现金上限
    - 没给不报错、不静默按 0：仓位只给「按权益的比例」，股数由用户按账户换算
    """
    notes: list[str] = []
    if override_equity is not None:
        cash = override_cash if override_cash is not None else override_equity
        return float(override_equity), float(cash), "命令行 --equity" + (" + --cash" if override_cash is not None else "（按全额现金）"), notes
    try:
        cfg = pf.load()
        pos = cfg.get("positions") or []
        mv = 0.0
        if pos:
            syms = [p["symbol"] for p in pos]
            qs = {q["symbol"]: (q.get("last") or 0.0) for q in provider.quote(syms)}
            for p in pos:
                mv += float(p.get("shares", 0)) * float(qs.get(p["symbol"], 0.0))
        raw_cash = cfg.get("cash")
        cash = float(raw_cash) if raw_cash not in (None, "") else None
        if override_cash is not None:
            cash = float(override_cash)
        if cash is not None and cash <= 0:
            notes.append("portfolio.json 的 cash 为 0（未填？）——已按「未提供」处理，不校验现金上限")
            cash = None
        if cash is None:
            return None, None, "未提供（无 --equity / --cash，portfolio.json 的 cash 也未填）", notes
        return cash + mv, cash, "portfolio.json（现金+持仓市值）", notes
    except Exception as e:
        return None, None, f"不可用：{type(e).__name__}", notes


def _next_bday_after(d: date, n: int) -> date:
    """第 n 个工作日（不含今天）。仅当交易日历不可用时降级使用（会漏掉节假日）。"""
    days, cur = 0, d
    while days < n:
        cur += timedelta(days=1)
        if cur.weekday() < 5:
            days += 1
    return cur


def next_trading_day(n: int, market: str = "US") -> date:
    """第 n 个交易日（不含今天）。优先用 Longbridge 交易日历（剔除假期，含半日市）。"""
    today = date.today()
    cal = trading_days(market, today.isoformat(), (today + timedelta(days=30)).isoformat())
    # half_trading_days（如圣诞前夜）也是交易日，必须计入
    all_days = set(cal.get("trading_days") or []) | set(cal.get("half_trading_days") or [])
    days = sorted(d for d in all_days if d > today.isoformat())
    if len(days) >= n:
        return date.fromisoformat(days[n - 1])
    return _next_bday_after(today, n)


def _open_short_positions() -> list[dict]:
    j = _journal()
    if not j:
        return []
    try:
        return [r for r in j._load()
                if r.get("status") == "open" and r.get("setup") in SETUP_HORIZON]
    except Exception:
        return []


def scan_candidates(provider, symbols: list[str], mkt: dict, events: dict | None) -> tuple[list[dict], list[dict]]:
    """逐只算形态 + 预检。返回 (candidates, skipped)"""
    cands, skipped = [], []
    plan_skip: list[dict] = []
    for sym in symbols:
        try:
            df = completed_bars(provider.kline(sym, "day", 500))
        except DataError as e:
            skipped.append({"symbol": sym, "reason": f"取数失败 {e}"[:80]})
            continue
        integ = kline_integrity(df, 500, None)
        if not integ.get("ok", True):
            skipped.append({"symbol": sym, "reason": "K线不完整：" + "；".join(
                str(x) for x in (integ.get("issues") or []))[:80]})
            continue
        ev = (events or {}).get(sym) or {}
        if ev.get("block_new"):
            skipped.append({"symbol": sym, "reason": "事件闸门禁止开新仓：" + "；".join(
                str(x) for x in ev.get("reasons", []))[:80]})
            continue
        r = stm.latest(df)
        hit_setups = [n for n in ("pullback", "breakout") if r[n]["hit"]]
        if not hit_setups:
            continue
        edges = load_edges()
        hit_setups = [n for n in hit_setups if (edges.get(n) or {}).get("enabled")]
        if not hit_setups:
            plan_skip.append({"symbol": sym,
                              "reason": "命中形态但该 setup 未通过验证门槛（config/short_edges.json）"})
            continue
        name = max(hit_setups, key=lambda n: r[n]["score"])
        cands.append({
            "symbol": sym, "setup": name, "close": r["close"],
            "score": r[name]["score"], "atr_pct": r["atr_pct"],
            "levels": r["levels"], "detail": r[name],
            "event_penalty": ev.get("penalty", 0),
            "event_note": "；".join(ev.get("reasons", []))[:120],
        })
    cands.sort(key=lambda c: (-c["score"], c["atr_pct"] or 99))
    return cands, skipped + plan_skip


def make_card(c: dict, equity: float | None, shares: int | None, entry: float, stop: float,
              t1: float, t2: float, horizon: int, deadline: str, route: dict,
              size_info: dict, plan_id: str, mult: float = 1.0) -> str:
    d = c["detail"]
    cond = d.get("conditions", {})
    cond_s = " / ".join(f"{k}{'✅' if v else '❌'}" for k, v in cond.items())
    if shares and equity:
        pos_line = (f"{shares} 股 / ${shares * entry:,.2f}（占总权益 {shares * entry / equity * 100:.1f}%；"
                    f"风险 ${size_info.get('risk_amount', 0):,.2f}）")
    else:
        eff = round(mult * (size_info.get("vol_factor") or 1.0), 3)
        pos_line = (f"未提供权益/现金，只给比例：股数 = floor(权益 × 0.5% × {eff} ÷ (入场−止损))；"
                    f"单票市值 ≤ 权益 × 8%；短线总预算 ≤ 权益 × 20%")
    return f"""## 短线决策卡 · {c['symbol']}（{datetime.now(ZoneInfo('Asia/Shanghai')):%Y-%m-%d}）

- 方向：long（短线做多，{horizon} 个交易日）
- Setup：{c['setup']}（score {c['score']}：{cond_s}）
- 入场区间：{entry * 0.985:.2f} – {entry:.2f}（参考价 {entry:.2f}，最多追 {entry / c['close'] - 1:.1%}）
- 止损：{stop:.2f}（收盘 − 1.5×ATR {c['levels'].get('atr')}）
- 目标：1R {t1:.2f}（减半）/ 2R {t2:.2f}（清空）
- 时间止损：{deadline} 收盘（第 {horizon} 个交易日）未达 1R 平仓
- 仓位：{pos_line}
- 市况：{route.get('bias')} 乘数 {route.get('size_mult')}；VIX 系数 {size_info.get('vol_factor')}
- 作废条件：收盘跌破 {stop:.2f}；或 {deadline} 到期
- 数据边界：仅日线收盘；无盘口/逐笔；无 IV/OI；新闻只做词边界匹配；事件惩罚 {c.get('event_penalty', 0)}
- 计划编号：{plan_id}
"""


def build_plan(provider, symbols: list[str], args, equity: float | None, cash: float | None, mkt: dict) -> dict:
    route = rg.short_route(mkt["regime"])
    plan = {"generated": datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d %H:%M"),
            "date": datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d"),
            "regime": mkt["regime"], "confidence": mkt["confidence"],
            "vix": mkt.get("vix"), "short_route": route,
            "equity": round(equity, 2) if equity is not None else None,
            "cash": round(cash, 2) if cash is not None else None,
            "orders": [], "skipped": []}
    if not route["allowed"]:
        plan["blocked"] = route["note"]
        return plan

    events = None
    if not args.no_events:
        try:
            events = ev_mod.check(symbols)
        except Exception:
            events = None

    cands, skipped = scan_candidates(provider, symbols, mkt, events)
    plan["skipped"] = skipped

    open_pos = _open_short_positions()
    held_syms = {r["symbol"] for r in open_pos}
    used_budget = sum(float(r.get("shares", 0)) * float(r.get("entry") or 0) for r in open_pos)
    n_open = len(open_pos)

    for c in cands:
        if len(plan["orders"]) >= args.max_new:
            break
        if c["symbol"] in held_syms:
            plan["skipped"].append({"symbol": c["symbol"], "reason": "已有未平短线仓位"})
            continue
        # 路由一致性：TREND_DOWN 的 short_route 写明「不追多」，突破延续属于追多，直接过滤
        if route["bias"] == "short_or_bounce" and c["setup"] == "breakout":
            plan["skipped"].append({"symbol": c["symbol"],
                                    "reason": "TREND_DOWN 不追突破（只做超跌反弹）"})
            continue
        lv = c["levels"]
        entry = round(c["close"] * (1 + args.chase_pct), 2)
        stop = lv["stop"]
        # 目标必须以「参考入场价」为基准算 R，而不是以收盘价（否则 1R/2R 与实际风险不一致）
        risk_ps = entry - stop
        t1, t2 = round(entry + risk_ps, 2), round(entry + 2 * risk_ps, 2)
        if not stop or not t1 or not t2 or stop >= entry:
            plan["skipped"].append({"symbol": c["symbol"], "reason": "价位不完整（ATR 缺失？）"})
            continue
        mult = route["size_mult"]
        note = []
        if (c["atr_pct"] or 0) > 8:
            mult *= 0.5
            note.append("ATR%>8 减半")
        if c.get("event_penalty"):
            note.append(f"事件惩罚 {c['event_penalty']}（已降级但仍通过）")
        if equity is None:
            # 没有权益/现金：不做仓位数量计算，但形态与价位照常给（判断不该被现金卡住）
            sz = {"shares": None, "notional": None, "risk_amount": None,
                  "vol_factor": sizing.volatility_factor(mkt.get("vix"))}
        else:
            sz = sizing.short_size(equity, entry, stop, size_mult=mult, vix=mkt.get("vix"),
                                   used_budget=used_budget, cash=cash, open_positions=n_open,
                                   max_positions=args.max_positions)
            if sz["shares"] <= 0:
                plan["skipped"].append({"symbol": c["symbol"], "reason": sz.get("reject", "股数=0")})
                continue
        horizon = SETUP_HORIZON[c["setup"]]
        deadline = next_trading_day(horizon).isoformat()
        pid = f"S{datetime.now(ZoneInfo('Asia/Shanghai')):%Y%m%d%H%M%S}-{c['symbol'].split('.')[0]}"
        card = make_card(c, equity, sz["shares"], entry, stop, t1, t2, horizon, deadline,
                         route, sz, pid, mult=mult)
        cdir = CARDS / plan["date"]
        cdir.mkdir(parents=True, exist_ok=True)
        card_path = cdir / f"{c['symbol'].split('.')[0].lower()}-card-{plan['date'].replace('-', '')}.md"
        card_path.write_text(card, encoding="utf-8")
        plan["orders"].append({
            "plan_id": pid, "symbol": c["symbol"], "setup": c["setup"], "direction": "long",
            "score": c["score"], "horizon": horizon, "deadline": deadline,
            "shares": sz["shares"], "entry": entry, "stop": stop,
            "target_1r": t1, "target_2r": t2,
            "notional": sz["notional"], "risk_amount": sz.get("risk_amount"),
            "size_info": {k: v for k, v in sz.items() if k != "shares"},
            "card": str(card_path),
            "notes": note,
            "thesis": f"{c['setup']} 形态命中（score {c['score']}）",
            "invalidation": f"收盘跌破 {stop:.2f}",
        })
        used_budget += sz["notional"] or 0.0
        n_open += 1
        held_syms.add(c["symbol"])
    return plan


def print_plan(plan: dict):
    print(f"[市况] {plan['regime']} {plan['confidence']} | VIX {plan.get('vix')}")
    rt = plan["short_route"]
    print(f"[短线路由] allowed={rt['allowed']} 方向={rt['bias']} 乘数={rt['size_mult']} —— {rt['note']}")
    if plan.get("blocked"):
        print(f"[禁止] {plan['blocked']}")
        return
    if plan.get("equity") is not None:
        print(f"[权益] ${plan['equity']:,.2f} | 可用现金 ${plan.get('cash') or 0:,.2f}")
    else:
        print("[权益/现金] 未提供 → 只给仓位比例，不给股数（判断不受影响）")
    if not plan["orders"]:
        print("\n今天没有命中形态的标的（或全部被过滤）。")
        for s in plan.get("skipped", [])[:10]:
            print(f"  skip {s['symbol']}: {s['reason']}")
        return
    print(f"\n{'symbol':9s} {'setup':9s} {'score':>5s} {'shares':>6s} {'entry':>8s} {'stop':>8s} {'1R':>8s} {'2R':>8s} {'deadline':>10s}")
    for o in plan["orders"]:
        sh = str(o["shares"]) if o.get("shares") is not None else "待定"
        print(f"{o['symbol']:9s} {o['setup']:9s} {o.get('score', 0):>5d} {sh:>6s} {o['entry']:>8.2f} {o['stop']:>8.2f} "
              f"{o['target_1r']:>8.2f} {o['target_2r']:>8.2f} {o['deadline']:>10s}")
    print("\n决策卡已写入 output/short_cards/<日期>/；本脚本不下单。")
    if not plan.get("_recorded"):
        print("如需跟踪（short_monitor.py 可读），加 --record 把计划记入 journal。")


def record(plan: dict) -> int:
    j = _journal()
    if j is None:
        print("⚠️ 找不到 quant-history/scripts/journal.py，无法记录")
        return 0
    n = 0
    for o in plan["orders"]:
        try:
            j.add({"symbol": o["symbol"], "direction": "long", "setup": o["setup"],
                   "horizon": o["horizon"], "entry": o["entry"], "stop": o["stop"],
                   "target": o["target_2r"], "target_1r": o["target_1r"],
                   "shares": o["shares"], "thesis": o.get("thesis", ""),
                   "invalidation": o.get("invalidation", ""), "plan_id": o.get("plan_id")})
            n += 1
        except Exception as e:
            print(f"⚠️ 写入 journal 失败 {o['symbol']}：{e}")
    print(f"已记入 journal：{n} 条（short_monitor.py 可以开始跟踪）")
    return n


def main():
    ap = argparse.ArgumentParser(description="短线每日计划（只做分析，不下单）")
    ap.add_argument("--symbols", nargs="*", default=None)
    ap.add_argument("--watchlist", default="all")
    ap.add_argument("--equity", type=float, default=None,
                    help="总权益（可选；给了才算股数，不传只给仓位比例）")
    ap.add_argument("--cash", type=float, default=None,
                    help="可用现金（可选；不传则不校验现金上限）")
    ap.add_argument("--max-new", type=int, default=3, dest="max_new")
    ap.add_argument("--max-positions", type=int, default=5, dest="max_positions")
    ap.add_argument("--chase-pct", type=float, default=0.005, dest="chase_pct",
                    help="参考入场价 = 收盘 ×(1+该比例)，默认 0.5%")
    ap.add_argument("--no-events", action="store_true", dest="no_events")
    ap.add_argument("--record", action="store_true", help="把计划记入 journal（供 short_monitor 跟踪）")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    p = get_provider()
    if args.symbols:
        symbols = args.symbols
    else:
        symbols, _ = scan.load_watchlist(args.watchlist)
        if not symbols:
            symbols = scan.load_universe("core")

    equity, cash, eq_src, fund_notes = resolve_funds(p, args.equity, args.cash)
    mkt = scan.market_context(p, "US")
    plan = build_plan(p, symbols, args, equity, cash, mkt)
    plan["equity_source"] = eq_src
    if args.record and plan["orders"]:
        n = record(plan)
        plan["_recorded"] = n
    PLANS.mkdir(parents=True, exist_ok=True)
    path = PLANS / f"short_plan_{plan['date'].replace('-', '')}.json"
    path.write_text(json.dumps(plan, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    if args.json:
        print(json.dumps(plan, ensure_ascii=False, indent=2, default=str))
        return
    print_plan(plan)
    for n in fund_notes:
        print(f"  · {n}")
    print(f"\n计划已保存：{path}")
    print("不构成投资建议；止损、时间止损、作废条件请先核对。")


if __name__ == "__main__":
    main()
