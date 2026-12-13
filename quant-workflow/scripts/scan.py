"""全市场扫描器：市况 → 战法 → 信号

用法：
    python3 scan.py --symbols NVDA.US AAPL.US
    python3 scan.py --universe core
    python3 scan.py --mode momentum --universe sector
    python3 scan.py --mode chan --symbol NVDA.US
"""

from __future__ import annotations


# --- 跨 skill 路径引导（勿删）---
import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _bootstrap as _bs
_bs.ensure_paths("workflow", _Path(__file__).resolve().parent.parent)
# --- end ---

import argparse
import json
from pathlib import Path

import pandas as pd

import indicators as ind
import regime as rg
import events as ev_mod
from data_adapter import DataError, completed_bars, get_provider
from strategies import chan, grid, microstructure, momentum, trend

BASE = Path(__file__).resolve().parent.parent
CONFIG = BASE / "config" / "universe.json"


def load_universe(kind: str = "core") -> list[str]:
    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    if kind == "sector":
        return list(cfg["sector"].keys())
    if kind == "defensive":
        return cfg["defensive"]
    return cfg.get(kind, cfg["core"])


# 各市场的辅助基准（用于交叉验证主基准的判断）
AUX_BENCHMARKS = {
    "US": [("SPY.US", "标普500"), ("QQQ.US", "纳指100")],
    "HK": [("2800.HK", "盈富基金")],
    "CN": [("510300.SH", "沪深300ETF")],
}


def market_context(provider, market: str = "US", cross_check: bool = True) -> dict:
    """按市场取基准指数判市况。

    大盘优先原则：个股分析前必须先定市场环境。本函数除主基准外，还会
    交叉验证 1–2 个辅助指数（美股用 SPY + QQQ），两者同向时提高置信度，
    背离时标注分歧——科技股尤其要看纳指而非只看标普。

    VIX 类指标缺失时降级（A股无对应公开指数）。
    """
    from markets import benchmark_of, vix_proxy_of

    bench = benchmark_of(market)
    idx = completed_bars(provider.kline(bench, "day", 300))

    vix = None
    vp = vix_proxy_of(market)
    if vp:
        try:
            vix = provider.quote([vp])[0]["last"]
        except Exception:
            vix = None

    r = rg.detect(idx, vix=vix)
    r["route"] = rg.route(r["regime"])
    r["market"] = market.upper()
    r["benchmark"] = bench
    r["vix_source"] = vp if vix is not None else None

    # 辅助指数交叉验证
    if cross_check:
        peers = []
        for sym, label in AUX_BENCHMARKS.get(market.upper(), []):
            if sym == bench:
                continue
            try:
                d2 = completed_bars(provider.kline(sym, "day", 300))
                if len(d2) < 60:
                    continue
                rr = rg.detect(d2)
                peers.append({"symbol": sym, "label": label,
                              "regime": rr["regime"],
                              "confidence": rr.get("confidence")})
            except Exception:
                continue

        r["peers"] = peers
        if peers:
            same = [p for p in peers if p["regime"] == r["regime"]]
            diverge = [p for p in peers if p["regime"] != r["regime"]]
            if diverge:
                r["cross_check"] = "分歧"
                r["cross_note"] = ("主基准 {} 判 {}，但 {} 判 {}——"
                                   "结构分化，个股需看所属板块".format(
                                       bench, r["regime"],
                                       diverge[0]["label"], diverge[0]["regime"]))
            else:
                r["cross_check"] = "一致"
                r["cross_note"] = "主基准与辅助指数同向（{}）".format(r["regime"])
                # 同向时小幅上调置信度（上限 0.99）
                try:
                    r["confidence"] = round(min(0.99, float(r["confidence"]) + 0.03), 2)
                except (TypeError, ValueError):
                    pass

    return r


def analyze_symbol(provider, symbol: str, mkt: dict, deep: bool = False,
                   event: dict | None = None, valuation: bool = False,
                   opt: bool = True, flow: bool = True,
                   temp_ctx: dict | None = None) -> dict:
    try:
        df = completed_bars(provider.kline(symbol, "day", 300))
    except DataError as e:
        return {"symbol": symbol, "error": str(e)[:120]}

    if len(df) < 60:
        return {"symbol": symbol, "error": "K线不足"}

    liq = microstructure.liquidity_check(df)
    e = ind.enrich(df)
    last = e.iloc[-1]
    close = float(last["close"])
    chg = (close / float(e["close"].iloc[-2]) - 1) * 100 if len(e) > 1 else 0.0

    out = {
        "symbol": symbol,
        "close": round(close, 2),
        "chg_pct": round(chg, 2),
        "adx": round(float(last["adx"]), 1) if pd.notna(last["adx"]) else None,
        "rsi14": round(float(last["rsi14"]), 1) if pd.notna(last["rsi14"]) else None,
        "ma20": round(float(last["ma20"]), 2) if pd.notna(last["ma20"]) else None,
        "ma50": round(float(last["ma50"]), 2) if pd.notna(last["ma50"]) else None,
        "atr": round(float(last["atr"]), 2) if pd.notna(last["atr"]) else None,
        "liquidity": "OK" if liq["pass"] else "LOW",
        "pressure": microstructure.buy_sell_pressure(df)["bias"],
    }

    regime = mkt["regime"]

    if regime in ("TREND_UP", "TREND_DOWN"):
        t = trend.latest_signal(df, symbol=symbol)
        out.update({
            "strategy": "turtle",
            "in_position": t["in_position"],
            "stop": t["stop"],
            "reason": t["reason"],
        })
        if regime == "TREND_DOWN":
            # 系统层面禁止做多；若海龟仍显示持有，说明是既有仓位的延续
            if t["in_position"]:
                out["action"] = "趋势向下·仅持有勿加"
                out["reason"] = "市况转空但海龟信号仍持仓，按止损管理，禁止加仓"
            else:
                out["action"] = "空仓/不追多"
                out["reason"] = "市况趋势向下，禁止新开多单"
            out["grade"] = "D"
        elif t["in_position"]:
            out["action"] = "持有（已触发）"
            out["grade"] = "B"
        else:
            dc_up = float(last["dc_up20"]) if pd.notna(last["dc_up20"]) else None
            if dc_up and close > dc_up:
                out["action"] = "突破待确认"
                out["grade"] = "B"
            else:
                out["action"] = "等待突破 20 日高"
                out["grade"] = "C"

    elif regime == "RANGE":
        g = grid.grid_guard(df, mkt.get("vix"), regime=regime)
        bg = grid.bollinger_grid(df, 6)
        out.update({
            "strategy": "grid",
            "grid_allowed": g["grid_allowed"],
            "grid_band": [bg["low"], bg["high"]],
            "grid_mid": bg["mid"],
            "reason": g["reason"],
            "action": "可网格" if g["grid_allowed"] else "禁止网格",
            "grade": "B" if g["grid_allowed"] else "D",
        })

    elif regime == "CRISIS":
        out.update({"strategy": "cash", "action": "空仓", "grade": "D",
                    "reason": "VIX>30，系统性风险"})
    else:
        out.update({"strategy": "watch", "action": "观察", "grade": "C",
                    "reason": "市况中性，等确认"})

    if deep and regime in ("TREND_UP", "NEUTRAL"):
        try:
            h60 = provider.kline(symbol, "1h", 200)
            m15 = provider.kline(symbol, "15m", 200)
            out["confluence"] = chan.multi_tf_confluence(df, h60, m15)
        except DataError as e:
            out["confluence"] = {"error": str(e)[:80]}

    # 事件闸门：只降级，不加分
    if event:
        out["event_reasons"] = event.get("reasons", [])
        out["event_block_new"] = event.get("block_new", False)
        base = out.get("grade", "C")
        new_grade, note = ev_mod.apply(base, event)
        if new_grade != base:
            out["grade"] = new_grade
            out["action"] = "⚑事件降级：" + (note[:70] if note else "见事件清单")
            out["reason"] = (out.get("reason", "") + "｜事件：" + note)[:160]

    # 期权情绪（PCR + 行权价分布）：只做交叉验证，不单独改评级
    if opt:
        try:
            import options as opt_mod
            chg5d = ((close / float(e["close"].iloc[-6]) - 1) * 100
                     if len(e) > 5 else None)
            o = opt_mod.analyze(symbol, spot=close, price_change_5d=chg5d)
            if o.get("available"):
                out["opt_pcr"] = o.get("pcr")
                out["opt_signal"] = o.get("signal", "")[:28]
                out["opt_score"] = o.get("score", 0)
                out["opt_front_expiry"] = o.get("front_expiry")
        except Exception as ex:      # 期权层失败不阻断主链
            out["opt_signal"] = f"不可用:{type(ex).__name__}"

    # 聪明钱（资金流 + 情绪温度）
    if flow:
        try:
            import smart_money as sm_mod
            chg1d = chg
            chg5d = ((close / float(e["close"].iloc[-6]) - 1) * 100
                     if len(e) > 5 else None)
            r = sm_mod.analyze(symbol, price_change_1d=chg1d,
                               price_change_5d=chg5d)
            if r.get("available"):
                f = r.get("flow", {})
                out["flow_net_yi"] = f.get("net_yi")
                out["flow_trend"] = f.get("trend", "")
                out["sm_score"] = r.get("score", 0)
                out["sm_signal"] = r.get("signal", "")[:30]
        except Exception as ex:
            out["sm_signal"] = f"不可用:{type(ex).__name__}"

    # 多信号共振：大盘方向 + 期权 + 聪明钱 三方一致时提高置信度
    try:
        votes = []
        if isinstance(out.get("sm_score"), (int, float)):
            votes.append(1 if out["sm_score"] > 0.25 else
                         -1 if out["sm_score"] < -0.25 else 0)
        if isinstance(out.get("opt_score"), (int, float)):
            votes.append(1 if out["opt_score"] > 0.25 else
                         -1 if out["opt_score"] < -0.25 else 0)
        net = sum(votes)
        if len(votes) >= 2 and abs(net) == len(votes):
            direction = "偏多" if net > 0 else "偏空"
            out["confluence_note"] = f"期权与资金流一致{direction}（{len(votes)}/2）"
    except Exception:
        pass

    # 同业估值分位（只做展示，不直接改评级——估值低不等于会涨）
    if valuation:
        try:
            import peers
            rk = peers.valuation_rank(symbol, days=5)
            if "error" not in rk and rk.get("latest"):
                lt = rk["latest"]
                out["pe_pct"] = lt["pe"]["pct"]
                out["pb_pct"] = lt["pb"]["pct"]
                out["pe_rank"] = f"{lt['pe']['rank']}/{lt['pe']['total']}"
                out["valuation_note"] = _valuation_note(lt)
        except Exception:
            pass

    return out


def _valuation_note(latest: dict) -> str:
    """把估值分位翻译成一句话提示。"""
    pe = latest.get("pe", {}).get("pct")
    pb = latest.get("pb", {}).get("pct")
    if pe is None:
        return ""
    if pe < 20:
        base = f"PE 同业低位({pe}%)"
    elif pe > 80:
        base = f"PE 同业高位({pe}%)"
    else:
        base = f"PE 同业中位({pe}%)"
    if pb is not None and pb - pe > 30:
        return base + f"，但 PB 高位({pb}%)→高 ROE 支撑，需确认可持续"
    if pb is not None and pe - pb > 30:
        return base + f"，PB 低位({pb}%)→可能盈利下滑"
    return base


def run_momentum(provider, universe: list[str], lookback: int, top_n: int) -> dict:
    closes, turnovers = {}, {}
    for s in universe:
        try:
            df = completed_bars(provider.kline(s, "day", 300))
            closes[s] = df["close"]
            if "turnover" in df:
                turnovers[s] = df["turnover"]
        except DataError:
            continue
    if len(closes) < 3:
        return {"error": "可用标的不足"}

    panel = pd.DataFrame(closes).dropna(how="all")
    crowd = momentum.crowding(pd.DataFrame(turnovers)) if turnovers else None
    pick = momentum.pick_top(panel, top_n=top_n, lookback=lookback, crowd=crowd, crowd_limit=0.40)
    dm = momentum.dual_momentum(panel, lookback=lookback)

    rank = pick["ranking"].reset_index().rename(columns={"index": "symbol"})
    return {
        "mode": "momentum",
        "lookback": lookback,
        "top_n": top_n,
        "picks": pick["picks"],
        "dual_momentum": dm,
        "note": pick["note"],
        "ranking": rank.round(2).to_dict(orient="records"),
    }


def append_signal_log(rows: list[dict], mkt: dict) -> Path:
    """append-only 信号日志（JSONL），用于日后复盘。"""
    import gates
    from datetime import datetime
    from zoneinfo import ZoneInfo

    out = BASE / "output"
    if not out.exists():
        out.mkdir(parents=True, exist_ok=True)
    path = out / "signals.jsonl"
    gate = gates.evaluate(market=mkt.get("market", "US"))
    ts = datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(timespec="seconds")

    with path.open("a", encoding="utf-8") as f:
        for r in rows:
            if "error" in r:
                continue
            rec = {
                "ts": ts,
                "symbol": r.get("symbol"),
                "close": r.get("close"),
                "regime": mkt.get("regime"),
                "adx": r.get("adx"),
                "rsi14": r.get("rsi14"),
                "strategy": r.get("strategy"),
                "grade": r.get("grade"),
                "action": r.get("action"),
                "stop": r.get("stop"),
                "reason": r.get("reason"),
                "gate_mult": gate.get("total_mult"),
            }
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", nargs="*", default=None)
    ap.add_argument("--universe", default="core", choices=["core", "sector", "defensive"])
    ap.add_argument("--mode", default="signal", choices=["signal", "momentum", "chan"])
    ap.add_argument("--symbol", default="NVDA.US", help="chan 模式用")
    ap.add_argument("--market", default="US", choices=["US", "CN", "HK"],
                    help="市场（US/CN/HK），决定基准指数与闸门")
    ap.add_argument("--lookback", type=int, default=20)
    ap.add_argument("--top-n", type=int, default=3, dest="top_n")
    ap.add_argument("--deep", action="store_true", help="附多周期共振检查（较慢）")
    ap.add_argument("--no-events", action="store_true", dest="no_events",
                    help="跳过事件/消息面检查（更快）")
    ap.add_argument("--valuation", action="store_true",
                    help="附加同业估值分位（多一次请求）")
    ap.add_argument("--no-options", action="store_true", dest="no_options",
                    help="跳过期权情绪（PCR）")
    ap.add_argument("--no-smart-money", action="store_true", dest="no_sm",
                    help="跳过资金流与情绪温度")
    args = ap.parse_args()

    p = get_provider()
    mkt = market_context(p, args.market)
    print(f"[市况] {mkt['regime']} (置信度 {mkt['confidence']}) | {mkt['reason']}", flush=True)
    if mkt.get("cross_note"):
        mark = "✅" if mkt.get("cross_check") == "一致" else "⚠️"
        print(f"[大盘] {mark} {mkt['cross_note']}", flush=True)
    print(f"[路由] {mkt['route']['note']}", flush=True)

    # 大盘情绪温度（一次性取，全标的复用）
    temp_ctx = None
    if not args.no_sm:
        try:
            import smart_money as sm_mod
            temp_ctx = sm_mod.market_temperature(args.market)
            if temp_ctx.get("available"):
                chg = temp_ctx.get("change")
                chg_s = f"，10日{chg:+.0f}" if chg is not None else ""
                print(f"[情绪] {args.market} 温度 {temp_ctx['temperature']:.0f}{chg_s}"
                      f" | {temp_ctx.get('description','')}", flush=True)
        except Exception as e:
            print(f"  ⚠️ 情绪温度不可用：{type(e).__name__}", flush=True)

    if args.mode == "momentum":
        res = run_momentum(p, load_universe(args.universe), args.lookback, args.top_n)
        print(json.dumps(res, ensure_ascii=False, indent=2, default=str))
        return

    if args.mode == "chan":
        df = completed_bars(p.kline(args.symbol, "day", 300))
        res = chan.chan_structure(df)
        res["symbol"] = args.symbol
        print(json.dumps(res, ensure_ascii=False, indent=2, default=str))
        return

    symbols = args.symbols or load_universe(args.universe)

    # 事件闸门（批量，先统一取财报日历）
    evs = {}
    if not args.no_events:
        print("[事件] 检查财报日历与新闻红旗…", flush=True)
        try:
            evs = ev_mod.check(symbols)
        except Exception as e:      # 事件层失败不应阻断主链
            print(f"  ⚠️ 事件检查失败，跳过：{type(e).__name__}: {e}", flush=True)
            evs = {}

    rows = []
    for s in symbols:
        print(f"  · {s}", flush=True)
        rows.append(analyze_symbol(p, s, mkt, deep=args.deep,
                                   event=evs.get(s), valuation=args.valuation,
                                   opt=not args.no_options,
                                   flow=not args.no_sm))

    df = pd.DataFrame(rows)
    if "grade" in df:
        df = df.sort_values(["grade", "chg_pct"], ascending=[True, False])
    # 控制终端宽度：事件列只显示是否拦截
    # 估值三列太宽，从表格摘出，改为表后单列
    _val_cols = [c for c in ("pe_pct", "pb_pct", "pe_rank", "valuation_note")
                 if c in df.columns]
    _val_rows = [(r["symbol"], r.get("valuation_note", ""))
                 for _, r in df.iterrows() if r.get("valuation_note")] if _val_cols else []
    if _val_cols:
        df = df.drop(columns=_val_cols)

    if "event_block_new" in df.columns:
        df["事件"] = df["event_block_new"].map(lambda x: "🚫拦截" if x else "")
        df = df.drop(columns=[c for c in ("event_reasons", "event_block_new") if c in df.columns])
    # reason 过长会撑爆终端
    if "reason" in df.columns:
        df["reason"] = df["reason"].astype(str).str.slice(0, 40)
    if "action" in df.columns:
        df["action"] = df["action"].astype(str).str.slice(0, 22)
    # 期权/聪明钱明细从宽表里摘出，改到表后展示（避免终端换行）
    _opt_rows = [(r["symbol"], r.get("opt_pcr"), r.get("opt_score"),
                  r.get("opt_signal", ""), r.get("opt_front_expiry"))
                 for _, r in df.iterrows() if r.get("opt_pcr") is not None] \
        if "opt_pcr" in df.columns else []
    _sm_rows = [(r["symbol"], r.get("flow_net_yi"), r.get("flow_trend", ""),
                 r.get("sm_score"), r.get("sm_signal", ""))
                for _, r in df.iterrows() if r.get("flow_net_yi") is not None] \
        if "flow_net_yi" in df.columns else []
    _conf_rows = [(r["symbol"], r.get("confluence_note", ""))
                  for _, r in df.iterrows() if r.get("confluence_note")] \
        if "confluence_note" in df.columns else []

    _drop = [c for c in ("opt_signal", "opt_front_expiry", "flow_trend",
                         "sm_signal", "confluence_note") if c in df.columns]
    if _drop:
        df = df.drop(columns=_drop)

    print("\n" + df.to_string(index=False))

    if _opt_rows:
        print("\n[期权情绪]  PCR = Put/Call 成交量比，极端值作反向指标")
        for sym, pcr, sc, sig, exp in _opt_rows:
            exp_s = f" 近月{exp}" if exp else ""
            print(f"  {sym}: PCR {pcr:.2f}  得分{sc:+.2f}{exp_s}")
            if sig:
                print(f"      {sig}")

    if _sm_rows:
        print("\n[聪明钱]  资金流口径：当日主力净流入（亿元）")
        for sym, net, trend, sc, sig in _sm_rows:
            net_s = f"{net:+.2f}亿" if net is not None else "n/a"
            print(f"  {sym}: {net_s}  {trend}  得分{sc:+.2f}")
            if sig:
                print(f"      {sig}")

    if _conf_rows:
        print("\n[共振提示]")
        for sym, note in _conf_rows:
            print(f"  {sym}: {note}")

    if _val_rows:
        print("\n[同业估值]")
        for sym, note in _val_rows:
            print(f"  {sym}: {note}")
    out = BASE / "output" / "scan_latest.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"market": mkt, "rows": rows}, ensure_ascii=False,
                              indent=2, default=str), encoding="utf-8")
    log = append_signal_log(rows, mkt)
    print(f"\n已保存：{out}\n已留痕：{log}")


if __name__ == "__main__":
    main()
