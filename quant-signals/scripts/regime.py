"""市场状态判定（Regime Detection）

三指标：ADX（趋势强度）+ Hurst（长记忆）+ VIX（系统性风险）
输出：TREND_UP / TREND_DOWN / RANGE / CRISIS / NEUTRAL

用法：
    python3 regime.py --symbol SPY.US
    from regime import detect
    r = detect(df, vix=19.8)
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

import pandas as pd

import indicators as ind
from data_adapter import completed_bars, get_provider

# 市况判定阈值（2026-12-20 校准：原 25/20/0.35/0.2 过于严苛，趋势市况仅 ~26% 交易日）
ADX_TREND = 20.0
ADX_RANGE = 18.0
ER_TREND = 0.30
ER_RANGE = 0.20


def trend_direction(pdi, mdi, close, ma20):
    """趋势方向只能有一个依据：优先 +DI/-DI（方向性运动的定义），缺失时才退回均线。

    两者冲突时返回 conflict=True，由调用方下调置信度。
    禁止用「站上 MA20」去覆盖 −DI > +DI 的下跌方向——那会把下跌趋势误判成 TREND_UP。

    返回：(direction_up, 依据说明, 是否方向分歧)
    """
    if pd.notna(pdi) and pd.notna(mdi):
        direction_up = bool(pdi > mdi)
        src = "+DI/-DI"
        conflict = bool(pd.notna(ma20) and ((close > ma20) != direction_up))
        return direction_up, src, conflict
    if pd.notna(ma20):
        return bool(close > ma20), "收盘价vsMA20", False
    return True, "无方向依据", False


def detect(df: pd.DataFrame, vix: float | None = None,
           rates: dict | None = None) -> dict:
    """判定市场状态。

    df : 日线 K 线（会内部丢弃未完成的最后一根）
    vix: 当前 VIX；None 时跳过危机判定
    rates: 宏观利率快照（macro_fed.snapshot()，可缺省）。**只下调置信度，
           不改 regime 标签**——12-31 教训：利率/纪要冲击只能压低可信度，
           真正改方向仍靠价格结构
    """
    df = completed_bars(df)
    if len(df) < 60:
        return {"regime": "UNKNOWN", "reason": "K线不足 60 根，无法判定"}

    e = ind.enrich(df)
    last = e.iloc[-1]
    adx_v = float(last["adx"]) if pd.notna(last["adx"]) else float("nan")
    pdi = float(last["pdi"]) if pd.notna(last["pdi"]) else float("nan")
    mdi = float(last["mdi"]) if pd.notna(last["mdi"]) else float("nan")
    h = ind.hurst(df["close"].tail(250))
    er = float(last["er10"]) if pd.notna(last["er10"]) else float("nan")
    ma20 = float(last["ma20"]) if pd.notna(last["ma20"]) else float("nan")
    ma50 = float(last["ma50"]) if pd.notna(last["ma50"]) else float("nan")
    close = float(last["close"])

    votes = {"trend": 0, "range": 0}

    # ADX（2026-12-20 校准：25/20 → 25 强趋势 3 票 / 20 趋势形成 2 票 / <18 震荡 2 票。
    # 原设定 ADX≥25 与 ADX<20 各 2 票，去掉 Hurst 偏置后强趋势（ADX 31）只能打平，
    # 所以给 ADX≥25 提权到 3：ADX 是方向性运动的最直接度量。）
    if adx_v >= 25:
        votes["trend"] += 3
    elif adx_v >= ADX_TREND:
        votes["trend"] += 2
    elif adx_v < ADX_RANGE:
        votes["range"] += 2

    # Hurst：只报数、不投票。
    # 原因：R/S 估计在 250 点样本系统上偏（实测 H≤0.45 出现率 0%），
    # 它过去等价于恒定投「trend +1」，是偏置不是信号。
    # 是否趋势/回归，交给 ER + 方向性运动 + 均线排列判断。

    # ER
    if pd.notna(er):
        if er >= ER_TREND:
            votes["trend"] += 1
        elif er < ER_RANGE:
            votes["range"] += 1

    # 均线排列
    if pd.notna(ma20) and pd.notna(ma50):
        if close > ma20 > ma50:
            votes["trend"] += 1
        elif close < ma20 < ma50:
            votes["trend"] += 1
        else:
            votes["range"] += 1

    # 方差比（只报数，不投票：日线 VR 长期均值 ~0.85，阈值需按标的校准）
    vr = ind.variance_ratio(df["close"].tail(250), 5)

    # 危机优先
    if vix is not None and pd.notna(vix) and vix > 30:
        regime = "CRISIS"
        conf = min(0.95, 0.6 + (vix - 30) / 50)
        reason = f"VIX={vix:.1f} > 30，系统性风险，停止做多"
    elif votes["trend"] >= votes["range"] and votes["trend"] >= 3:
        direction_up, dir_src, dir_conflict = trend_direction(pdi, mdi, close, ma20)
        regime = "TREND_UP" if direction_up else "TREND_DOWN"
        conf = min(0.95, 0.45 + 0.1 * votes["trend"])
        if dir_conflict:
            conf = round(max(0.35, conf - 0.15), 4)
        reason = (f"ADX={adx_v:.1f}，ER={er:.2f}，"
                  f"+DI={pdi:.1f}/-DI={mdi:.1f}（方向依据：{dir_src}）→ 趋势{'向上' if direction_up else '向下'}")
        if dir_conflict:
            reason += f"；⚠️ 方向分歧：收盘价{close:.2f} 与 MA20 {ma20:.2f} 的关系与 DI 方向相反，置信度下调"
    elif votes["range"] >= 3:
        regime = "RANGE"
        conf = min(0.9, 0.45 + 0.1 * votes["range"])
        reason = f"ADX={adx_v:.1f}<{ADX_RANGE}，ER={er:.2f} → 震荡/均值回归"
    else:
        regime = "NEUTRAL"
        conf = 0.4
        reason = f"ADX={adx_v:.1f}，ER={er:.2f} → 信号不明确，半仓观察"

    # 利率/贴现率环境（2027-01-01）：高利率 + 鹰派 = 高久期成长股估值逆风
    # 只往下调置信度，不把 TREND_UP 直接改判 TREND_DOWN（避免把利率当方向信号）
    if rates:
        fed_stance = ((rates.get("fed") or {}).get("stance") or "").upper()
        chg = rates.get("chg_bp") or {}
        ten_y = chg.get("10y")
        # 2027-01-02 修「美联储双计」：偏鹰的惩罚已经由 gates 的 fed_mult（×0.85）做了，
        # 这里不再重复扣置信度（否则同一件事压两次）。只保留「10y 单日急升」这一条
        # 价格层面的利率逆风信号（与 fed_stance 不是同一件事）。
        if ten_y is not None and ten_y >= 10:
            conf = round(max(0.35, conf - 0.10), 2)
            reason += f"；⚠️ 利率急升逆风（10y 单日 +{ten_y:.0f}bp），置信度下调"
        elif fed_stance == "DOVISH":
            conf = round(min(0.95, conf + 0.05), 2)
            reason += "；利率环境顺风（偏鸽），置信度小幅上调"
    return {
        "regime": regime,
        "confidence": round(conf, 2),
        "adx": round(adx_v, 2),
        "pdi": round(pdi, 2),
        "mdi": round(mdi, 2),
        "hurst": round(h, 3) if pd.notna(h) else None,
        "vr": round(vr, 3) if pd.notna(vr) else None,
        "er": round(er, 3) if pd.notna(er) else None,
        "vix": vix,
        "close": round(close, 2),
        "ma20": round(ma20, 2) if pd.notna(ma20) else None,
        "ma50": round(ma50, 2) if pd.notna(ma50) else None,
        "votes": votes,
        "reason": reason,
        "as_of": str(df.index[-1]),
    }


def route(regime: str) -> dict:
    """市况 → 策略路由。"""
    table = {
        "TREND_UP":   {"primary": ["trend", "momentum"], "secondary": ["confluence"],
                       "avoid": ["grid"], "note": "趋势向上：海龟/动量为主，回调找共振买点"},
        "TREND_DOWN": {"primary": ["short", "cash"], "secondary": ["microstructure"],
                       "avoid": ["grid", "dip_buy"], "note": "趋势向下：空仓或做空，禁止抄底"},
        "RANGE":      {"primary": ["grid"], "secondary": ["chan"],
                       "avoid": ["trend"], "note": "震荡：网格/布林带为主，禁用趋势突破"},
        "CRISIS":     {"primary": ["cash"], "secondary": ["hedge"],
                       "avoid": ["all_long"], "note": "危机：现金为王，停止一切多头"},
        "NEUTRAL":    {"primary": ["watch"], "secondary": ["microstructure"],
                       "avoid": ["leverage"], "note": "中性：半仓观察，等确认"},
    }
    return table.get(regime, table["NEUTRAL"])


def short_route(regime: str) -> dict:
    """短线（1–5 日）路由。

    与波段不同：短线不被「趋势向下」一票否决——下跌趋势里存在超跌反弹和做空
    两类短线机会，但仓位预算减半、只做确认过的信号。
    唯一硬否决是 CRISIS（VIX>30）。
    """
    table = {
        "TREND_UP":   {"allowed": True, "bias": "long", "size_mult": 1.0,
                       "note": "顺势短线：回调买 / 突破跟"},
        "TREND_DOWN": {"allowed": True, "bias": "short_or_bounce", "size_mult": 0.5,
                       "note": "只做反抽/做空，半仓，不追多"},
        "RANGE":      {"allowed": True, "bias": "both", "size_mult": 0.75,
                       "note": "区间：高抛低吸，止损收窄"},
        "NEUTRAL":    {"allowed": True, "bias": "both", "size_mult": 0.75,
                       "note": "中性：等 15m/60m 共振确认再动"},
        "CRISIS":     {"allowed": False, "bias": "cash", "size_mult": 0.0,
                       "note": "VIX>30：停止一切短线"},
    }
    return table.get(regime, table["NEUTRAL"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbol", default="SPY.US")
    ap.add_argument("--vix", type=float, default=None, help="不传则自动取 .VIX.US")
    ap.add_argument("--with-rates", action="store_true", dest="with_rates",
                    help="附带利率/美联储定调（macro_fed）评估")
    args = ap.parse_args()

    p = get_provider()
    df = p.kline(args.symbol, "day", 300)
    vix = args.vix
    if vix is None:
        try:
            vix = p.quote([".VIX.US"])[0]["last"]
        except Exception:
            vix = None
    rates = None
    if args.with_rates:
        try:
            import macro_fed
            rates = macro_fed.snapshot()
        except Exception:
            rates = None
    r = detect(df, vix=vix, rates=rates)
    r["route"] = route(r["regime"])
    print(json.dumps(r, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
