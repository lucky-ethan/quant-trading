"""多因子选股器

设计原则：
  1. 候选不是"全市场扫描"，而是从 Longbridge signals + industry-rank 出发
  2. 概念标签不可靠 → 不做。改用 signals 自带的 key_catalyst（有真实来源）
  3. 硬过滤先于打分：涨停买不到、流动性不够、价格太低，一律剔除
  4. 打分只做排序，最终是否可交易由 scan + 三道闸门决定

因子权重（可在 config/screener.json 调整）：
  动量 40% · 行业 25% · 低波 20% · 流动性 10% · 估值 5%

用法：
    python3 screener.py --market US
    python3 screener.py --market CN --source signals --days 7
    python3 screener.py --market US --source industry --top-industries 5
    python3 screener.py --symbols NVDA.US AAPL.US   # 只给池子做打分
"""

from __future__ import annotations


# --- 跨 skill 路径引导（勿删）---
import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _bootstrap as _bs
_bs.ensure_paths("research", _Path(__file__).resolve().parent.parent)
# --- end ---

import argparse
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

import indicators as ind
from data_adapter import DataError, completed_bars, get_provider

BASE = Path(__file__).resolve().parent.parent
OUT = BASE / "output"
CFG_PATH = BASE / "config" / "screener.json"

# 目标价相对现价的涨幅上限：超过这个数视为信号方过度乐观，盈亏比不可用
MAX_TARGET_UPSIDE = 0.60

DEFAULT_CFG = {
    "weights": {"momentum": 0.40, "industry": 0.25, "low_vol": 0.20,
                "liquidity": 0.10, "valuation": 0.05},
    "momentum_days": 20,
    "vol_days": 252,
    "min_turnover_usd": 50_000_000,
    "min_turnover_hkd": 100_000_000,
    "min_turnover_cny": 200_000_000,
    "min_price": {"US": 5.0, "HK": 1.0, "CN": 3.0},
    "max_candidates": 40,
    "max_score_to_scan": 12,
}


def load_cfg() -> dict:
    if CFG_PATH.exists():
        try:
            return {**DEFAULT_CFG, **json.loads(CFG_PATH.read_text(encoding="utf-8"))}
        except Exception:
            pass
    else:
        CFG_PATH.parent.mkdir(parents=True, exist_ok=True)
        CFG_PATH.write_text(json.dumps(DEFAULT_CFG, ensure_ascii=False, indent=2),
                            encoding="utf-8")
    return dict(DEFAULT_CFG)


# ---------------------------------------------------------------- 候选来源

def from_signals(market: str = "US", days: int = 7,
                 min_outlook: str = "Bullish", limit: int = 200) -> pd.DataFrame:
    """从 Longbridge 策略信号提取候选。

    只取近 N 天、观点看多的信号；同一标的保留最新一条。
    """
    p = get_provider()
    start = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d")
    try:
        raw = p._run(["signals", "--start", start, "--limit", str(limit)])
    except (DataError, AttributeError):
        return pd.DataFrame()

    items = raw.get("signals") if isinstance(raw, dict) else raw
    if not items:
        return pd.DataFrame()

    good = {"bullish", "strong bullish"}
    rows, seen = [], set()
    rank_outlook = {"strong bullish": 2, "bullish": 1}

    for s in items:
        sym = s.get("symbol", "")
        if not sym:
            continue
        # 市场匹配：A股的后缀是 .SH/.SZ/.BJ，不是 .CN
        try:
            from markets import detect_market
            if detect_market(sym) != market.upper():
                continue
        except ValueError:
            continue
        if str(s.get("outlook", "")).lower() not in good:
            continue
        if sym in seen:
            continue
        seen.add(sym)

        price = s.get("analysis_price") or 0
        cons = s.get("conservative_price") or 0
        opt = s.get("optimistic_price") or 0
        bench = s.get("benchmark_price") or 0
        upside = round((bench / price - 1) * 100, 2) if price else None
        # 盈亏比：保守目标价的上行空间 ÷ 波动率调整后的止损幅度
        # 关键修正：止损不能用固定 -10%，高波动股早就止损了
        #   止损幅度 = max(10%, 2 × 年化波动率 / √252 × √20)  ≈ 2 个 20 日波动
        payoff = None
        payoff_note = ""
        if price and cons and price > 0:
            gain = (cons - price) / price
            if gain > MAX_TARGET_UPSIDE or gain < 0:
                payoff = None
                payoff_note = ("目标价异常" if gain > MAX_TARGET_UPSIDE else "目标价低于现价")
            else:
                payoff = gain          # 先存"上行空间"，等 volatility 算出来再转盈亏比
                payoff_note = "pending"

        rows.append({
            "symbol": sym,
            "name": s.get("company_name", ""),
            "strategy": s.get("strategy_name", ""),
            "catalyst": s.get("key_catalyst", ""),
            "outlook": s.get("outlook", ""),
            "outlook_score": rank_outlook.get(str(s.get("outlook", "")).lower(), 0),
            "price": price,
            "target_bench": bench,
            "upside_pct": upside,
            "payoff": payoff,
            "payoff_note": payoff_note,
            "created_at": s.get("created_at", ""),
            "title": (s.get("title") or "")[:90],
        })

    return pd.DataFrame(rows)


def from_industry(market: str = "US", top_n: int = 5) -> pd.DataFrame:
    """从强势行业的领头企业提取候选。"""
    p = get_provider()
    try:
        raw = p._run(["industry-rank", "--market", market])
    except (DataError, AttributeError):
        return pd.DataFrame()

    rows = []
    for grp in (raw.get("items") or []):
        for it in (grp.get("lists") or []):
            ticker = it.get("leading_ticker")
            if not ticker:
                continue
            # A股的领先标的是 6 位代码，需要按首位判断交易所
            if market.upper() == "CN" and ticker.isdigit():
                suf = ".SH" if ticker.startswith(("6", "9", "5")) else ".SZ"
                sym = f"{ticker}{suf}"
            else:
                sym = f"{ticker}.{market.upper()}"
            rows.append({
                "symbol": sym,
                "name": it.get("leading_name", ""),
                "industry": it.get("name", ""),
                "industry_chg": float(it.get("chg") or 0) * 100,
                "price": float(it.get("leading_last_done") or 0),
            })

    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows).drop_duplicates("symbol")
    return df.sort_values("industry_chg", ascending=False).head(top_n * 3)


MIN_INDUSTRY_STOCKS = 8      # 行业成分股下限：太小的行业流动性差，涨幅易失真
# industry-valuation 每次只返回 3 家同业 → 候选池天然很小。
# 因此行业树路径定位为「定向扫描」：验证某个行业里谁最强，而非全市场选股。


def from_industry_tree(market: str = "US", top_industries: int = 3,
                       depth: int = 2, min_stocks: int = MIN_INDUSTRY_STOCKS) -> pd.DataFrame:
    """从强势行业下钻：行业排名 → 子行业树 → 成分股。

    关键约束：行业排名第一的往往是「微小行业」（如轮胎橡胶只有 4 只），
    涨幅高但成分股流动性极差。必须过滤掉成分股太少的行业。
    """
    import peers

    ranked = peers.industry_rank(market)
    if not ranked:
        return pd.DataFrame()

    # 用 industry-peers 取每个行业的股票数，过滤小行业
    filtered = []
    for ind in ranked:
        code = ind.get("symbol")
        if not code:
            continue
        try:
            tree = peers.industry_tree(code, max_depth=0)
            n = tree.get("tree", {}).get("stock_num", 0)
        except Exception:
            n = 0
        if n >= min_stocks:
            filtered.append({**ind, "stock_num": n})
        if len(filtered) >= top_industries:
            break

    if not filtered:
        return pd.DataFrame()

    rows = []
    for ind in filtered:
        code = ind.get("symbol")
        name = ind.get("name")
        if not code:
            continue

        # 取该行业的成分股：
        # 1) 领头企业本身
        # 2) 各子行业的领头企业
        members = []
        mkt = code.split(".")[-1]
        if ind.get("leading"):
            members.append(f"{ind['leading']}.{mkt}")
        try:
            tree = peers.industry_tree(code, max_depth=1)
            for ch in (tree.get("tree", {}).get("children") or []):
                sub_sym = ch.get("code")
                nsub = ch.get("stock_num", 0)
                if nsub < 3:
                    continue
                # 子行业本身没有 leading，用 sector_members 探测
                sub_members = peers.sector_members(f"{sub_sym}", top_n=4, market=mkt)
                members.extend(sub_members)
        except Exception:
            pass
        try:
            members.extend(peers.sector_members(code, top_n=8, market=mkt))
        except Exception:
            pass
        # 去重保序
        seen_m = set()
        members = [x for x in members
                   if x and not (x in seen_m or seen_m.add(x))]

        # 补充子行业信息
        sub = []
        try:
            tree = peers.industry_tree(code, max_depth=1)
            for ch in (tree.get("tree", {}).get("children") or []):
                sub.append(f"{ch['name']}({ch['stock_num']})")
        except Exception:
            pass

        for sym in members:
            rows.append({
                "symbol": sym,
                "industry": name,
                "industry_chg": (ind.get("chg") or 0) * 100,
                "sub_industries": "、".join(sub[:3]),
            })

    if not rows:
        return pd.DataFrame()
    return pd.DataFrame(rows).drop_duplicates("symbol")


def industry_strength(market: str = "US") -> dict[str, float]:
    """行业名称 → 当日涨幅（%），用于行业因子打分。"""
    p = get_provider()
    try:
        raw = p._run(["industry-rank", "--market", market])
    except (DataError, AttributeError):
        return {}
    out = {}
    for grp in (raw.get("items") or []):
        for it in (grp.get("lists") or []):
            name = it.get("name")
            if name:
                out[name] = float(it.get("chg") or 0) * 100
    return out


# ---------------------------------------------------------------- 硬过滤

def hard_filter(df: pd.DataFrame, market: str, cfg: dict) -> tuple[pd.DataFrame, list[str]]:
    """剔除不可交易标的。返回 (通过, 剔除原因汇总)。"""
    if df.empty:
        return df, []
    from markets import detect_market, is_limit_up, limit_pct

    key = {"US": "min_turnover_usd", "HK": "min_turnover_hkd", "CN": "min_turnover_cny"}[market]
    min_to = cfg[key]
    min_price = cfg["min_price"].get(market, 1.0)

    keep, reasons = [], []
    n_price = n_turn = n_limit = n_data = 0

    for _, r in df.iterrows():
        sym = r["symbol"]
        price = float(r.get("price") or 0)
        if price and price < min_price:
            n_price += 1
            continue
        keep.append(r)

    out = pd.DataFrame(keep)
    if out.empty:
        return out, ["全部被价格过滤剔除"]

    if n_price:
        reasons.append(f"价格过低剔除 {n_price} 只")
    return out, reasons


def enrich_metrics(df: pd.DataFrame, market: str, cfg: dict) -> pd.DataFrame:
    """补动量、波动、流动性、涨跌停状态。"""
    if df.empty:
        return df
    from markets import is_limit_up, limit_pct

    p = get_provider()
    mom_days = cfg["momentum_days"]
    vol_days = cfg["vol_days"]
    rows = []

    for _, r in df.iterrows():
        sym = r["symbol"]
        rec = dict(r)
        try:
            df_k = completed_bars(p.kline(sym, "day", max(vol_days + 20, 300)))
            closes = df_k["close"]
            n = len(closes)

            # 动量：N 日涨幅
            if n > mom_days:
                rec["mom_pct"] = round((closes.iloc[-1] / closes.iloc[-1 - mom_days] - 1) * 100, 2)
            else:
                rec["mom_pct"] = None

            # 是否站上 MA200
            rec["above_ma200"] = bool(n >= 200 and closes.iloc[-1] > closes.tail(200).mean())

            # 波动：日收益标准差（年化）
            rets = closes.pct_change().dropna().tail(vol_days)
            rec["vol_pct"] = round(float(rets.std() * np.sqrt(252) * 100), 2) if len(rets) > 30 else None

            # 流动性：20 日均成交额（用 turnover 近似）
            if "turnover" in df_k:
                rec["avg_turnover"] = float(df_k["turnover"].tail(20).mean())
            else:
                rec["avg_turnover"] = float((df_k["close"] * df_k["volume"]).tail(20).mean())

            # A股：是否涨停（买不到）
            prev = closes.shift(1)
            if limit_pct(sym) is not None and len(closes) > 1:
                rec["limit_up"] = is_limit_up(sym, float(closes.iloc[-1]), float(prev.iloc[-1]))
            else:
                rec["limit_up"] = False

            rec["data_ok"] = True
        except Exception:
            rec["data_ok"] = False
            rec.setdefault("limit_up", None)
        rows.append(rec)

    return pd.DataFrame(rows)


# ---------------------------------------------------------------- 打分

def _pct_rank(s: pd.Series, ascending: bool = True) -> pd.Series:
    """把序列转成 0-100 的百分位分。"""
    v = pd.to_numeric(s, errors="coerce")
    if v.notna().sum() == 0:
        return pd.Series(50.0, index=s.index)
    return v.rank(pct=True, ascending=ascending).fillna(0.5) * 100


def score(df: pd.DataFrame, cfg: dict, industry_chg: dict | None = None) -> pd.DataFrame:
    """五因子打分（0-100）。"""
    if df.empty:
        return df
    w = cfg["weights"]
    d = df.copy()

    # 把"上行空间"转成"盈亏比"：止损按波动率算，避免高波动股盈亏比虚高
    if "payoff" in d.columns and "vol_pct" in d.columns:
        def _to_payoff(r):
            if r.get("payoff_note") != "pending":
                return r.get("payoff")
            vol = r.get("vol_pct")
            if pd.isna(vol) or vol is None:
                return None
            # 20 日波动幅度 ≈ 年化波动率 / √252 × √20
            stop_pct = max(0.10, (vol / 100) * (20 ** 0.5) / (252 ** 0.5) * 2)
            return round(r["payoff"] / stop_pct, 2)
        d["payoff"] = d.apply(_to_payoff, axis=1)
        d["payoff_note"] = d["payoff_note"].replace("pending", "")

    d["f_momentum"] = _pct_rank(d.get("mom_pct"), ascending=True)
    d["f_low_vol"] = _pct_rank(d.get("vol_pct"), ascending=False)   # 波动越小分越高
    d["f_liquidity"] = _pct_rank(d.get("avg_turnover"), ascending=True)

    # 行业因子：所属行业涨幅的百分位；无行业信息给中性 50
    if industry_chg and "industry" in d.columns:
        d["industry_chg"] = d["industry"].map(industry_chg)
        d["f_industry"] = _pct_rank(d["industry_chg"], ascending=True)
    else:
        d["f_industry"] = 50.0

    # 估值因子：有 upside 就用 upside，没有给中性
    if "upside_pct" in d.columns and d["upside_pct"].notna().any():
        d["f_valuation"] = _pct_rank(d["upside_pct"], ascending=True)
    else:
        d["f_valuation"] = 50.0

    d["score"] = (
        d["f_momentum"] * w["momentum"]
        + d["f_industry"] * w["industry"]
        + d["f_low_vol"] * w["low_vol"]
        + d["f_liquidity"] * w["liquidity"]
        + d["f_valuation"] * w["valuation"]
    ).round(1)

    # 站上 MA200 加 5 分（趋势确认），涨停扣 10（买不到）
    if "above_ma200" in d.columns:
        d.loc[d["above_ma200"] == True, "score"] += 5
    if "limit_up" in d.columns:
        d.loc[d["limit_up"] == True, "score"] -= 10

    return d.sort_values("score", ascending=False)


def screen(market: str = "US", source: str = "both", days: int = 7,
           symbols: list[str] | None = None, top_industries: int = 5) -> dict:
    """完整选股流程：候选 → 过滤 → 打分。"""
    cfg = load_cfg()

    frames = []
    if symbols:
        frames.append(pd.DataFrame({"symbol": symbols}))
        src_used = "watchlist"
    else:
        src_used = source
        if source in ("signals", "both"):
            s = from_signals(market, days)
            if not s.empty:
                frames.append(s)
        if source in ("industry", "both"):
            i = from_industry(market, top_industries)
            if not i.empty:
                frames.append(i)
        if source == "industry-tree":
            frames.clear()
            t = from_industry_tree(market, top_industries)
            if not t.empty:
                frames.append(t)

    if not frames:
        return {"error": "没有候选（signals 与 industry 均无结果）", "market": market}

    df = pd.concat(frames, ignore_index=True).drop_duplicates("symbol")
    n_raw = len(df)

    df = enrich_metrics(df, market, cfg)
    n_enriched = len(df)

    # 硬过滤
    key = {"US": "min_turnover_usd", "HK": "min_turnover_hkd", "CN": "min_turnover_cny"}[market]
    min_to = cfg[key]
    df = df[df["data_ok"] == True] if "data_ok" in df.columns else df
    if "avg_turnover" in df.columns:
        df = df[df["avg_turnover"].fillna(0) >= min_to]
    min_price = cfg["min_price"].get(market, 1.0)
    if "price" in df.columns:
        df = df[df["price"].fillna(0) >= min_price]

    n_pass = len(df)
    if df.empty:
        return {"error": "候选全部被过滤（流动性或价格不达标）",
                "market": market, "raw": n_raw}

    ic = industry_strength(market) if market else {}
    df = score(df, cfg, ic)

    # 目标价可信度：与机构一致预期比对，偏离过大则不用其算盈亏比
    try:
        import verify
        for i in range(min(len(df), 8)):
            sym = df.iloc[i]["symbol"]
            tp = verify.target_price_check(sym)
            bad = [c for c in tp.get("conflicts", [])
                   if c.get("type") in ("target_divergence", "target_aggressive")]
            if bad:
                idx = df.index[i]
                df.loc[idx, "payoff"] = None
                df.loc[idx, "payoff_note"] = "目标价不可信"
    except Exception:
        pass

    # 附凯利建议（用中性胜率 0.55，仅供量级参考）
    try:
        import kelly
        df["kelly_pct"] = df.apply(
            lambda r: (kelly.suggest(0.55, r["payoff"], 100_000,
                                     vix=None, gate_mult=1.0, max_pct=0.2)["final_pct"]
                       if r.get("payoff") not in (None, 0) and pd.notna(r.get("payoff"))
                       else None), axis=1)
    except Exception:
        df["kelly_pct"] = None

    top = df.head(cfg["max_candidates"])
    return {
        "market": market,
        "source": src_used,
        "raw": n_raw,
        "enriched": n_enriched,
        "passed": n_pass,
        "candidates": top.to_dict("records"),
        "generated": datetime.now().strftime("%Y-%m-%d %H:%M"),
    }


# ---------------------------------------------------------------- 输出

def render(res: dict) -> str:
    if "error" in res:
        return f"⚠️ {res['error']}"
    lines = [f"# 候选股 · {res['market']} · {res['generated']}",
             "",
             f"来源 {res['source']}｜原始 {res['raw']} → 过滤后 {res['passed']}｜"
             f"展示 {len(res['candidates'])} 只",
             "",
             "| # | 代码 | 名称 | 评分 | 20日% | 年化波动% | MA200 | 盈亏比 | 凯利仓位% | 催化剂 | 涨停 |",
             "|---|---|---|---|---|---|---|---|---|---|---|"]
    for i, r in enumerate(res["candidates"], 1):
        lines.append(
            f"| {i} | {r['symbol']} | {str(r.get('name',''))[:14]} | {r.get('score')} | "
            f"{r.get('mom_pct')} | {r.get('vol_pct')} | "
            f"{'✅' if r.get('above_ma200') else '❌'} | "
            f"{'—' if pd.isna(r.get('payoff')) else r.get('payoff')}{'⚠️' if r.get('payoff_note') else ''} | "
            f"{round(r.get('kelly_pct'),1) if pd.notna(r.get('kelly_pct')) else '—'} | "
            f"{str(r.get('catalyst',''))[:14]} | "
            f"{'🚫' if r.get('limit_up') else ''} |")
    lines += ["", "> **评分高 ≠ 该买**：评分排的是强弱，凯利仓位排的是值不值得下注。",
              "> 凯利仓位为 0（盈亏比 < 1.2）的标的，即使评分再高也不应重仓。",
              "> 最终能否买入仍由 scan + 三道闸门决定。",
              "> 涨停标记 🚫 表示当日买不到，应剔除或等次日。"]
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--market", default="US", choices=["US", "CN", "HK"])
    ap.add_argument("--source", default="both",
                    choices=["signals", "industry", "both", "industry-tree"])
    ap.add_argument("--days", type=int, default=7, help="signals 时间窗")
    ap.add_argument("--symbols", nargs="*", help="只给指定池打分")
    ap.add_argument("--top-industries", type=int, default=5, dest="top_ind")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    res = screen(args.market, args.source, args.days, args.symbols, args.top_ind)

    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2, default=str))
    else:
        print(render(res))

    if "error" not in res:
        if not OUT.exists():
            OUT.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        p = OUT / f"candidates_{args.market}_{stamp}.md"
        p.write_text(render(res), encoding="utf-8")
        print(f"\n已保存：{p}")


if __name__ == "__main__":
    main()
