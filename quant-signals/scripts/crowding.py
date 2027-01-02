"""拥挤度与动量崩溃预警

动量策略的死敌不是选错方向，而是「动量崩溃」——
 市场剧烈反转时，过去最强的和最弱的会同时反向，两头挨打。

四个可量化指标（都能用现有数据算）：
  1. 换手率分位    —— 个股当前换手率在过去 1 年的百分位，> 95% 说明想买的都买了
  2. 成交额占比    —— 行业成交额占全市场比重，> 40% 说明过度拥挤
  3. 市场相关性    —— 多标的同时上涨、相关性趋近 1，说明情绪驱动而非价值驱动
  4. 波动率突变    —— 短期波动率 / 长期波动率 > 1.5，说明环境正在剧变

用法：
    python3 crowding.py --symbol NVDA.US
    python3 crowding.py --industry semiconductor --market US
    python3 crowding.py --market-rhythm US      # 全市场情绪状态
    from crowding import assess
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
from pathlib import Path

import numpy as np
import pandas as pd

from data_adapter import DataError, completed_bars, get_provider

BASE = Path(__file__).resolve().parent.parent

# 阈值（经验值，可按市场与标的特性校准）
TURNOVER_PCT_WARN = 95      # 换手率 > 95 分位 → 拥挤
TURNOVER_PCT_DANGER = 99
CONCENTRATION_WARN = 0.40   # 单行业成交额占比 > 40% → 拥挤
CORRELATION_WARN = 0.80     # 相关性 > 0.8 → 情绪驱动
VOL_RATIO_WARN = 1.50       # 短/长波动率 > 1.5 → 环境剧变


def _series(df: pd.DataFrame) -> pd.Series:
    s = df["close"].copy()
    s.index = pd.to_datetime(s.index)
    return s


# ---------------------------------------------------------------- 1. 换手率分位

def turnover_percentile(symbol: str) -> dict:
    """个股当前换手率在过去 1 年的百分位。"""
    p = get_provider()
    try:
        df = completed_bars(p.kline(symbol, "day", 300))
    except DataError as e:
        return {"error": str(e)[:80]}

    if "turnover" not in df.columns or len(df) < 60:
        return {"error": "无换手率数据或样本不足"}

    tv = df["turnover"].astype(float)
    cur = float(tv.iloc[-1])
    pct = float((tv <= cur).mean() * 100)
    avg5 = float(tv.tail(5).mean())
    avg60 = float(tv.tail(60).mean())
    ratio = avg5 / avg60 if avg60 else None

    level = ("危险" if pct >= TURNOVER_PCT_DANGER
             else "拥挤" if pct >= TURNOVER_PCT_WARN
             else "正常")
    return {
        "indicator": "换手率分位",
        "current_pctile": round(pct, 1),
        "avg5_over_avg60": round(ratio, 2) if ratio else None,
        "level": level,
        "note": ("换手率处历史极值，想买的多已买入，剩余多为潜在卖家"
                 if pct >= TURNOVER_PCT_WARN else "换手正常"),
    }


# ---------------------------------------------------------------- 2. 行业集中度

def industry_concentration(symbols: list[str], target_symbols: list[str]) -> dict:
    """目标标的成交额占给定池子的比重（近似"行业占比"）。"""
    p = get_provider()
    total, target = 0.0, 0.0
    got = 0
    for s in symbols:
        try:
            df = completed_bars(p.kline(s, "day", 30))
            if "turnover" not in df.columns:
                continue
            to = float(df["turnover"].tail(5).mean())
            total += to
            if s in target_symbols:
                target += to
            got += 1
        except DataError:
            continue

    if got < 3 or total <= 0:
        return {"error": "样本不足，无法计算集中度"}

    share = target / total
    level = "危险" if share >= 0.55 else ("拥挤" if share >= CONCENTRATION_WARN else "正常")
    return {
        "indicator": "成交额集中度",
        "share": round(share * 100, 1),
        "sample": got,
        "level": level,
        "note": (f"目标标的占池子成交额 {share*100:.1f}%，"
                 + ("已达拥挤阈值（40%）" if share >= CONCENTRATION_WARN else "尚未拥挤")),
    }


# ---------------------------------------------------------------- 3. 市场相关性

def market_correlation(symbols: list[str], window: int = 60) -> dict:
    """平均两两相关系数。趋近 1 说明情绪驱动，个股差异消失。"""
    p = get_provider()
    closes = {}
    for s in symbols:
        try:
            closes[s] = _series(completed_bars(p.kline(s, "day", window + 30)))
        except DataError:
            continue
    if len(closes) < 3:
        return {"error": "有效标的不足 3 只"}

    df = pd.DataFrame(closes).dropna().tail(window)
    if len(df) < 20:
        return {"error": "共同交易日不足"}

    corr = df.pct_change().dropna().corr()
    vals = [corr.iloc[i, j] for i in range(len(corr))
            for j in range(i + 1, len(corr))]
    avg = float(np.mean(vals)) if vals else None
    level = "危险" if avg and avg >= 0.85 else ("拥挤" if avg and avg >= CORRELATION_WARN else "正常")
    return {
        "indicator": "平均相关性",
        "avg_corr": round(avg, 3) if avg else None,
        "symbols": len(closes),
        "level": level,
        "note": ("相关性极高，市场由情绪而非基本面驱动，反转风险上升"
                 if avg and avg >= CORRELATION_WARN else "相关性正常，个股分化尚存"),
    }


# ---------------------------------------------------------------- 4. 波动率突变

def volatility_shift(symbol: str) -> dict:
    """短期(10日)波动率 / 长期(60日)波动率。"""
    p = get_provider()
    try:
        s = _series(completed_bars(p.kline(symbol, "day", 200)))
    except DataError as e:
        return {"error": str(e)[:80]}

    rets = s.pct_change().dropna()
    if len(rets) < 70:
        return {"error": "样本不足"}

    short = float(rets.tail(10).std())
    long = float(rets.tail(60).std())
    ratio = short / long if long else None
    level = "危险" if ratio and ratio >= 2.0 else ("拥挤" if ratio and ratio >= VOL_RATIO_WARN else "正常")
    return {
        "indicator": "波动率突变",
        "short_vol_pct": round(short * np.sqrt(252) * 100, 1),
        "long_vol_pct": round(long * np.sqrt(252) * 100, 1),
        "ratio": round(ratio, 2) if ratio else None,
        "level": level,
        "note": ("短期波动显著放大，动量策略易失效"
                 if ratio and ratio >= VOL_RATIO_WARN else "波动结构稳定"),
    }


# ---------------------------------------------------------------- 综合

def assess(symbol: str, pool: list[str] | None = None,
           industry_pool: list[str] | None = None) -> dict:
    """对单个标的做完整的拥挤度评估。"""
    parts = [turnover_percentile(symbol), volatility_shift(symbol)]

    if industry_pool and len(industry_pool) >= 3:
        parts.append(industry_concentration(industry_pool, [symbol]))
    if pool and len(pool) >= 3:
        parts.append(market_correlation(pool))

    valid = [x for x in parts if "error" not in x]
    danger = sum(1 for x in valid if x.get("level") == "危险")
    crowded = sum(1 for x in valid if x.get("level") == "拥挤")

    if not valid:
        # 2027-01-02 修：所有指标都取数失败 → 不能当成「无拥挤」（假阴性）
        risk, advice = "未知", "拥挤度指标全部取数失败，无法评估（不要当成「无拥挤」）"
    elif danger >= 1 or crowded >= 3:
        risk, advice = "高", "动量策略应立即降仓或离场，崩溃概率显著上升"
    elif crowded >= 2:
        risk, advice = "中", "仓位减半，收紧止损，不加仓"
    elif crowded == 1:
        risk, advice = "偏低", "可持有，但需盯紧该指标"
    else:
        risk, advice = "低", "动量环境尚可"

    return {
        "symbol": symbol,
        "indicators": parts,
        "crowded_count": crowded,
        "danger_count": danger,
        "crash_risk": risk,
        "advice": advice,
    }


def render(r: dict) -> str:
    lines = [f"## {r['symbol']} 拥挤度评估", "",
             f"**动量崩溃风险：{r['crash_risk']}** —— {r['advice']}", "",
             "| 指标 | 读数 | 等级 | 说明 |", "|---|---|---|---|"]
    for x in r["indicators"]:
        if "error" in x:
            lines.append(f"| — | 数据不可用 | — | {x['error']} |")
            continue
        val = (x.get("current_pctile") or x.get("share")
               or x.get("avg_corr") or x.get("ratio"))
        lines.append(f"| {x['indicator']} | {val} | {x['level']} | {x['note']} |")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbol", help="评估单个标的")
    ap.add_argument("--pool", nargs="*", help="相关性计算用的标的池")
    ap.add_argument("--industry-pool", nargs="*", dest="ind_pool",
                    help="集中度计算用的同行业标的")
    ap.add_argument("--market-rhythm", dest="market", choices=["US", "CN", "HK"],
                    help="全市场情绪状态")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    if args.market:
        from universe import load_universe   # 股票池定义在 quant-core，别反向依赖 workflow
        pool = load_universe("core" if args.market == "US" else "sector")
        mc = market_correlation(pool)
        if args.json:
            print(json.dumps(mc, ensure_ascii=False, indent=2))
        else:
            print(f"## 市场情绪状态 · {args.market}")
            print(f"平均相关性 {mc.get('avg_corr')}｜{mc.get('level')}")
            print(mc.get("note", mc.get("error", "")))
        return

    if not args.symbol:
        ap.error("需要 --symbol 或 --market-rhythm")

    r = assess(args.symbol, args.pool, args.ind_pool)
    if args.json:
        print(json.dumps(r, ensure_ascii=False, indent=2, default=str))
    else:
        print(render(r))


if __name__ == "__main__":
    main()
