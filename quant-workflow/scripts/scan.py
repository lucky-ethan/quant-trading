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
import macro_fed
from data_adapter import kline_integrity, DataError, completed_bars, get_provider
import money_flow as mf
from strategies import chan, grid, momentum, trend

BASE = Path(__file__).resolve().parent.parent
CONFIG = BASE / "config" / "universe.json"


def load_watchlist(group: str = "all") -> tuple[list[str], dict[str, str]]:
    """从 config/watchlist.json 读取观察池，返回 (symbols, {symbol: 中文名})。"""
    cfg_path = Path(__file__).resolve().parent.parent / "config" / "watchlist.json"
    if not cfg_path.exists():
        return [], {}
    try:
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    except Exception:
        return [], {}
    syms: list[str] = []
    names: dict[str, str] = {}
    for gname, g in (cfg.get("groups") or {}).items():
        if group != "all" and gname != group:
            continue
        for sym, cn in (g.get("symbols") or {}).items():
            if sym not in names:
                syms.append(sym)
            names[sym] = cn
    return syms, names


def load_universe(kind: str = "core") -> list[str]:
    """兼容旧调用：股票池读取已下沉到 quant-core/scripts/universe.py

    run_daily 等仍调用 scan.load_universe()，这里保留同名转发，
    避免外部脚本 import 报错；新代码请直接用 from universe import load_universe。
    """
    from universe import load_universe as _load
    return _load(kind)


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

    from concurrent.futures import ThreadPoolExecutor

    bench = benchmark_of(market)
    vp = vix_proxy_of(market)

    # 主基准 + 辅助指数 + VIX 一起并行取（每次 CLI 调用约 3-4 秒，串行会叠加）
    aux = [s for s, _ in AUX_BENCHMARKS.get(market.upper(), []) if s != bench] \
        if cross_check else []
    want = [bench] + aux

    def _fetch_kline(sym):
        try:
            return sym, completed_bars(provider.kline(sym, "day", 300))
        except Exception:
            return sym, None

    def _fetch_vix():
        if not vp:
            return None
        try:
            return provider.quote([vp])[0]["last"]
        except Exception:
            return None

    frames: dict = {}
    vix = None
    with ThreadPoolExecutor(max_workers=min(5, len(want) + 1)) as ex:
        kfuts = {ex.submit(_fetch_kline, sym): sym for sym in want}
        vfut = ex.submit(_fetch_vix) if vp else None
        for f, sym in kfuts.items():
            try:
                k, d = f.result()
                frames[k] = d
            except Exception:
                frames[sym] = None
        if vfut is not None:
            try:
                vix = vfut.result()
            except Exception:
                vix = None

    idx = frames.get(bench)
    if idx is None or len(idx) < 60:
        raise RuntimeError(f"主基准 {bench} K 线不可用，无法判定市况")

    # 利率/美联储定调（2027-01-01）：只用于下调置信度，不改变 regime 标签
    rates = None
    if market.upper() == "US":
        try:
            rates = macro_fed.snapshot()
        except Exception:
            rates = None
    r = rg.detect(idx, vix=vix, rates=rates)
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
            d2 = frames.get(sym)
            if d2 is None or len(d2) < 60:
                continue
            try:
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
                   opt: bool = False, flow: bool = True,
                   temp_ctx: dict | None = None) -> dict:
    try:
        df = completed_bars(provider.kline(symbol, "day", 300))
    except DataError as e:
        return {"symbol": symbol, "error": str(e)[:120]}

    if len(df) < 60:
        # 次新股：上市不满 60 个交易日 → 指标不可算，标注原因而不是让调用方当故障
        return {"symbol": symbol, "error": f"次新股：上市仅 {len(df)} 个交易日（<60）",
                "new_listing": True, "bars": len(df)}

    # 数据可信度：两层检查，复用同一个 df，零额外取数
    #   ① kline_integrity — 截断 / 空值 / 非正价（取数层）
    #   ② verify.sanity_check — 插针 / 零成交量 / 数据陈旧（质量层）
    integ = kline_integrity(df, requested_count=300)
    sanity = None
    try:
        import verify as _verify
        sanity = _verify.sanity_check(df, symbol, check_fresh=True)
    except Exception:
        sanity = None

    liq = mf.liquidity_check(df)
    e = ind.enrich(df)
    last = e.iloc[-1]
    close = float(last["close"])
    chg = (close / float(e["close"].iloc[-2]) - 1) * 100 if len(e) > 1 else 0.0

    # 量比（当日量 / 20 日均量）——daily_brief 的「量比异动」用它
    vol_ratio = None
    try:
        if "volume" in df.columns:
            _v = pd.to_numeric(df["volume"], errors="coerce").astype(float)
            _m = float(_v.tail(20).mean())
            if _m > 0:
                vol_ratio = round(float(_v.iloc[-1]) / _m, 2)
    except Exception:
        vol_ratio = None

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
        "pressure": round(mf.buy_sell_pressure(df)["pressure"], 2),
        "volume_ratio": vol_ratio,
        "data_ok": integ["ok"],
    }

    # 合并两层检查的结论
    _issues = list(integ.get("issues") or [])
    if sanity:
        _issues += [i.get("msg", "") for i in sanity.get("issues", [])]
    trust = "可信"
    if not integ["ok"] or (sanity and not sanity.get("ok", True)):
        trust = "不可信"
    elif _issues:
        trust = "存疑"
    out["data_trust"] = trust
    if _issues:
        out["data_issues"] = "；".join(x for x in _issues if x)[:160]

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

    # 2027-01-02 修「grade 被改两次且丢 base」：记录原始评级与降级链
    out["base_grade"] = out.get("grade", "C")
    out["grade_reasons"] = []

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
        out["event_news_burst"] = bool(((event.get("news") or {}).get("burst") or {}).get("burst"))
        base = out.get("grade", "C")
        # 2027-01-02：多个事件同方向只降一次（取最严）——前面已拒绝连降
        if hasattr(ev_mod, "apply_all"):
            new_grade, note = ev_mod.apply_all(base, [
                {"penalty": event.get("penalty", 0), "reasons": event.get("reasons", [])}])
        else:
            new_grade, note = ev_mod.apply(base, event)
        if new_grade != base:
            out["grade"] = new_grade
            out["grade_reasons"] = [f"事件降级 {base}→{new_grade}: {note[:80]}"]
            out["action"] = "⚑事件降级：" + (note[:70] if note else "见事件清单")
            out["reason"] = (out.get("reason", "") + "｜事件：" + note)[:160]

    # 期权与资金流：只取事实数据，判断交给模型（见 references/analysis-framework.md）
    if opt:
        try:
            import options as opt_mod
            o = opt_mod.fetch(symbol, spot=close)
            if o.get("available"):
                out["opt_pcr"] = o.get("pcr")
                out["opt_put_share"] = o.get("put_share")
                out["opt_call_vol"] = o.get("call_volume")
                out["opt_put_vol"] = o.get("put_volume")
                out["opt_front_expiry"] = o.get("front_expiry")
                sp = o.get("strike_profile") or {}
                if sp.get("near_spot_count") is not None:
                    out["opt_strike_density"] = sp["near_spot_count"]
        except Exception as ex:      # 期权层失败不阻断主链
            out["opt_note"] = f"不可用:{type(ex).__name__}"

    if flow:
        try:
            r = mf.fetch(symbol)
            f = r.get("flow", {})
            if f.get("net_yi") is not None:
                out["flow_net_yi"] = f["net_yi"]
                out["flow_open30"] = f.get("open_30m_yi")
                out["flow_close30"] = f.get("close_30m_yi")
                out["flow_pattern"] = f.get("intraday_pattern", "")
        except Exception as ex:
            out["flow_note"] = f"不可用:{type(ex).__name__}"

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
    ap.add_argument("--watchlist", default=None,
                    help="观察池分组：all / ai_semis / mega_tech / high_beta")
    ap.add_argument("--mode", default="signal", choices=["signal", "momentum", "chan", "short"])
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
    ap.add_argument("--options", action="store_true", dest="with_options",
                    help="附加期权数据（PCR）；无 OPRA 权限时信息量有限，默认关闭")
    ap.add_argument("--no-smart-money", action="store_true", dest="no_sm",
                    help="跳过资金流与情绪温度")
    ap.add_argument("--workers", type=int, default=4,
                    help="并发处理标的数（默认 4；实测 6 并发未触发限流）")
    ap.add_argument("--serial", action="store_true",
                    help="串行处理，用于调试（不并发）")
    ap.add_argument("--news-audit", action="store_true", dest="news_audit",
                    help="附加新闻审计（抓正文+算密度+必读清单）；单标的默认开启，多标的需显式指定")
    ap.add_argument("--news-top", type=int, default=5, dest="news_top",
                    help="新闻审计每个标的抓正文的条数（默认 5）")
    ap.add_argument("--jin10", action="store_true",
                    help="新闻审计附带金十快讯（需已配置 jin10 MCP token；2026-12-28 新增）")
    ap.add_argument("--expectation", action="store_true",
                    help="附加「预期与筹码」摘要（Finnhub：分析师预期迁移/内部人/财报 surprise；"
                         "需 FINNHUB_API_KEY；单标的美股默认开启；2026-12-29 新增）")
    ap.add_argument("--force", action="store_true",
                    help="美股休市日也强制扫描（默认：周末/美国假日跳过）")
    args = ap.parse_args()

    if args.market == "US" and not args.force:
        try:
            import market_day
            _ok, _why = market_day.is_trading_day()
            if not _ok:
                print(f"[休市] {_why} → 跳过扫描（--force 可强制）", flush=True)
                return
        except ImportError:
            pass
        except Exception as e:
            print(f"[日历] 交易日判断失败，继续运行：{type(e).__name__}: {e}", flush=True)

    p = get_provider()
    mkt = market_context(p, args.market)
    print(f"[市况] {mkt['regime']} (置信度 {mkt['confidence']}) | {mkt['reason']}", flush=True)
    if mkt.get("cross_note"):
        mark = "✅" if mkt.get("cross_check") == "一致" else "⚠️"
        print(f"[大盘] {mark} {mkt['cross_note']}", flush=True)
    print(f"[路由] {mkt['route']['note']}", flush=True)
    # 利率与美联储定调（2027-01-01 新增）——只打印摘要，不改 grade/action
    try:
        _msnap = macro_fed.snapshot()
        print(f"[利率] {macro_fed.summarize(_msnap)}", flush=True)
        mkt["macro_rates"] = _msnap
    except Exception as e:
        print(f"[利率] ⚠️ 不可用：{type(e).__name__}", flush=True)

    # 大盘情绪温度（一次性取，全标的复用）
    temp_ctx = None
    if not args.no_sm:
        try:
            temp_ctx = mf.market_temperature(args.market)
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

    names: dict[str, str] = {}
    if args.watchlist:
        symbols, names = load_watchlist(args.watchlist)
        if not symbols:
            print(f"⚠️ 观察池「{args.watchlist}」为空，回退 universe")
            symbols = load_universe(args.universe)
        else:
            print(f"[观察池] {args.watchlist}：{len(symbols)} 个标的", flush=True)
    else:
        symbols = args.symbols or load_universe(args.universe)

    if args.mode == "short":
        from strategies import short_term as stm
        route = rg.short_route(mkt["regime"])
        print(f"[短线路由] allowed={route['allowed']} 方向={route['bias']} "
              f"乘数={route['size_mult']} —— {route['note']}", flush=True)
        print(f"{'symbol':9s} {'close':>8s} {'rsi2':>5s} {'atr%':>5s} {'p':>2s} {'b':>2s} "
              f"{'setup':>9s} {'stop':>8s} {'1R':>8s} {'2R':>8s}")
        for sym in symbols:
            try:
                r = stm.latest(completed_bars(p.kline(sym, "day", 500)))
            except Exception as e:
                print(f"{sym:9s} ERROR {type(e).__name__}: {str(e)[:50]}")
                continue
            lv = r["levels"]
            setup = ("pullback" if r["pullback"]["hit"]
                     else ("breakout" if r["breakout"]["hit"] else "-"))
            print(f"{sym:9s} {r['close']:>8.2f} {r['pullback']['rsi2'] or 0:>5.0f} "
                  f"{r['atr_pct'] or 0:>5.1f} {r['pullback']['score']:>2d} {r['breakout']['score']:>2d} "
                  f"{setup:>9s} {str(lv.get('stop')):>8s} {str(lv.get('target_1r')):>8s} "
                  f"{str(lv.get('target_2r')):>8s}")
        print("\n短线实盘：python3 short_daily.py --watchlist <组>（预览）→ --execute <确认码>")
        return

    # 事件闸门（批量，先统一取财报日历）
    evs = {}
    if not args.no_events:
        print("[事件] 检查财报日历与新闻红旗…", flush=True)
        try:
            evs = ev_mod.check(symbols)
        except Exception as e:      # 事件层失败不应阻断主链
            print(f"  ⚠️ 事件检查失败，跳过：{type(e).__name__}: {e}", flush=True)
            evs = {}

    def _work(sym):
        return analyze_symbol(p, sym, mkt, deep=args.deep,
                              event=evs.get(sym), valuation=args.valuation,
                              opt=args.with_options,
                              flow=not args.no_sm)

    rows = []
    if args.serial or len(symbols) <= 1:
        for sym in symbols:
            print(f"  · {sym}", flush=True)
            rows.append(_work(sym))
    else:
        from concurrent.futures import ThreadPoolExecutor, as_completed
        workers = max(1, min(args.workers, len(symbols)))
        print(f"  · {len(symbols)} 个标的，并发 {workers}", flush=True)
        with ThreadPoolExecutor(max_workers=workers) as ex:
            futs = {ex.submit(_work, sym): sym for sym in symbols}
            for fut in as_completed(futs):
                sym = futs[fut]
                try:
                    r = fut.result()
                except Exception as e:
                    r = {"symbol": sym, "error": f"{type(e).__name__}: {str(e)[:100]}"}
                rows.append(r)
                mark = "✗" if r.get("error") else "✓"
                print(f"  {mark} {sym}", flush=True)
        # 恢复传入顺序（后续按 grade 排序不受影响，但保持可预期）
        order = {sym: i for i, sym in enumerate(symbols)}
        rows.sort(key=lambda r: order.get(r.get("symbol"), 999))

    df = pd.DataFrame(rows)
    # 次新股（K线不足60）单独标记：不参与排序/表格，附「次新·跳过」说明
    if "new_listing" in df.columns:
        _nl = df[df["new_listing"] == True]  # noqa: E712
        for _, r in _nl.iterrows():
            print(f"【次新·跳过】{r.get('symbol')}：{r.get('error')}", flush=True)
        df = df[df["new_listing"] != True]  # noqa: E712
        df = df.drop(columns=[c for c in ("new_listing", "bars") if c in df.columns])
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

    if "data_trust" in df.columns:
        df["数据"] = df["data_trust"].map(
            lambda x: "" if x == "可信" else ("⚠️存疑" if x == "存疑" else "🚫不可信"))
        df = df.drop(columns=[c for c in ("data_ok", "data_trust", "data_issues")
                              if c in df.columns])

    if "event_block_new" in df.columns:
        df["事件"] = df["event_block_new"].map(lambda x: "🚫拦截" if x else "")
        df = df.drop(columns=[c for c in ("event_reasons", "event_block_new") if c in df.columns])
    if "event_news_burst" in df.columns:
        # 新闻密集只提示不拦：提醒模型必须去读 news_audit 的正文
        df["新闻"] = (df["event_news_burst"].fillna(False).astype(bool)
                      .map(lambda x: "📰密集" if x else ""))
        df = df.drop(columns=["event_news_burst"])
    # reason 过长会撑爆终端
    if "reason" in df.columns:
        df["reason"] = df["reason"].astype(str).str.slice(0, 40)
    if "action" in df.columns:
        df["action"] = df["action"].astype(str).str.slice(0, 22)
    # 期权/资金流明细从宽表摘出，表后以「事实」形式呈现（不给结论）
    _opt_rows = [(r["symbol"], r.get("opt_pcr"), r.get("opt_call_vol"),
                  r.get("opt_put_vol"), r.get("opt_strike_density"),
                  r.get("opt_front_expiry"))
                 for _, r in df.iterrows() if r.get("opt_pcr") is not None] \
        if "opt_pcr" in df.columns else []
    _flow_rows = [(r["symbol"], r.get("flow_net_yi"), r.get("flow_open30"),
                   r.get("flow_close30"), r.get("flow_pattern", ""))
                  for _, r in df.iterrows() if r.get("flow_net_yi") is not None] \
        if "flow_net_yi" in df.columns else []

    _drop = [c for c in ("opt_call_vol", "opt_put_vol", "opt_strike_density",
                         "opt_front_expiry", "opt_put_share", "opt_note",
                         "flow_open30", "flow_close30", "flow_pattern",
                         "flow_note") if c in df.columns]
    if _drop:
        df = df.drop(columns=_drop)

    print("\n" + df.to_string(index=False))

    if _opt_rows:
        print("\n[期权] 事实数据（如何解读见 references/analysis-framework.md）")
        for sym, pcr, cv, pv, dens, exp in _opt_rows:
            seg = [f"PCR {pcr:.2f}" if pcr is not None else "PCR n/a"]
            if cv is not None and pv is not None:
                seg.append(f"Call {cv/1e4:.0f}万 / Put {pv/1e4:.0f}万")
            if dens is not None:
                seg.append(f"±10%内 {dens} 档行权价")
            if exp:
                seg.append(f"近月 {exp}")
            print(f"  {sym}: " + " · ".join(seg))

    if _flow_rows:
        print("\n[资金流] 事实数据（单位：亿元）")
        for sym, net, o30, c30, pat in _flow_rows:
            seg = [f"当日净流入 {net:+.2f}" if net is not None else "当日 n/a"]
            if o30 is not None:
                seg.append(f"开盘30分 {o30:+.2f}")
            if c30 is not None:
                seg.append(f"尾盘30分 {c30:+.2f}")
            if pat:
                seg.append(pat)
            print(f"  {sym}: " + " · ".join(seg))

    if _val_rows:
        print("\n[同业估值]")
        for sym, note in _val_rows:
            print(f"  {sym}: {note}")

    # 新闻审计（2026-12-20 新增）：把「新闻突然密集 / 价格异动」的标的的正文摆到模型面前。
    # 背景：ANT 的两条爆炸新闻（9009 亿承诺支出、MITNC 代码级封锁）都不在标题关键词表里，
    # 只看标题永远漏；这里直接抓正文摘录，判断仍由模型完成（写进报告「重大新闻核对」）。
    _do_audit = args.news_audit or (len(symbols) <= 2 and not args.no_events)
    if _do_audit:
        try:
            import news_audit as na_mod
        except Exception as e:      # 审计失败不阻断主链
            print(f"\n[新闻审计] 模块不可用：{type(e).__name__}: {e}")
        else:
            print("\n" + "=" * 64)
            for sym in symbols:
                try:
                    print(na_mod.format_digest(na_mod.audit(sym, top=args.news_top,
                                                             with_jin10=args.jin10)))
                    print()
                except Exception as e:
                    print(f"[新闻审计] {sym} 失败：{type(e).__name__}: {str(e)[:80]}")

    # 预期与筹码（2026-12-29 新增）：卖方预期迁移 + 内部人交易 + 财报 surprise。
    # 仅美股（Finnhub 免费档限制）；单/双标的默认附带，多标的需 --expectation。
    _us = [s for s in symbols if str(s).upper().endswith(".US")]
    _do_exp = (args.expectation or len(symbols) <= 2) and bool(_us)
    if _do_exp:
        try:
            import expectation as exp_mod
        except Exception as e:      # 失败不阻断主链
            print(f"\n[预期与筹码] 模块不可用：{type(e).__name__}: {e}")
        else:
            print("\n" + "=" * 64)
            for sym in _us:
                try:
                    print(exp_mod.format_digest(exp_mod.analyze(sym)))
                    print()
                except Exception as e:
                    print(f"[预期与筹码] {sym} 失败：{type(e).__name__}: {str(e)[:100]}")
    out = BASE / "output" / "scan_latest.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    # 保护（2027-01-01）：单只/少量 --symbols 调试不要把全池快照覆盖成 1 行
    # （daily_brief 读 scan_latest，被覆盖后「今日重要变化」就只剩这几只）
    payload = json.dumps({"market": mkt, "rows": rows}, ensure_ascii=False,
                         indent=2, default=str)
    _full = bool(args.watchlist) or (not args.symbols)
    _n_old = 0
    if out.exists():
        try:
            _n_old = len(json.loads(out.read_text(encoding="utf-8")).get("rows") or [])
        except Exception:
            _n_old = 0
    if _full or len(rows) >= _n_old:
        out.write_text(payload, encoding="utf-8")
        print(f"已保存：{out}")
        log = append_signal_log(rows, mkt)
        print(f"已留痕：{log}")
    else:
        part = BASE / "output" / "scan_partial.json"
        part.write_text(payload, encoding="utf-8")
        print(f"已保存（部分扫描，未覆盖全池快照）：{part}")
        # 2027-01-02 修：部分扫描也不写 signals.jsonl，避免调试把快照灌成 60+ 条
        print("（部分扫描：不写 signals.jsonl 信号日志）")

    # 2027-01-02 新增：数据源降级提示（Longbridge 失败 → yfinance 日线兜底）
    try:
        from data_adapter import fallback_events
        _fb = fallback_events()
        if _fb:
            _fsyms = "、".join(sorted({x["symbol"] for x in _fb})[:5])
            print(f"⚠️ 数据源降级 {len(_fb)} 次（Longbridge → {_fb[0]['to']}）：{_fsyms} —— 日线口径，关键结论需复核")
    except Exception:  # noqa: BLE001
        pass


if __name__ == "__main__":
    main()
