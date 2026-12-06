"""战法 6：盘口微观结构防御

A 股 L2 数据易得，美股 L2 需订阅。这里同时提供：
  - 真实盘口接口（若数据源支持 depth）
  - 用日线/分钟线构造的代理指标（买卖压力、成交额拥挤度）
"""
from __future__ import annotations

import pandas as pd


def depth_walls(snapshot: dict, k: float = 5.0) -> dict:
    """识别显著厚于邻近档位的挂单墙。

    snapshot: {"bids": [(price, volume), ...], "asks": [...]}
    """
    bids = snapshot.get("bids") or []
    asks = snapshot.get("asks") or []
    if not bids or not asks:
        return {"support": [], "resistance": [], "error": "无盘口数据"}

    def med(pairs):
        vs = sorted(v for _, v in pairs)
        return vs[len(vs) // 2] or 1

    mb, ma = med(bids), med(asks)
    return {
        "support": [(p, v) for p, v in bids if v > mb * k],
        "resistance": [(p, v) for p, v in asks if v > ma * k],
        "bid_median": mb,
        "ask_median": ma,
    }


def order_imbalance(bids: list[tuple], asks: list[tuple], levels: int = 1) -> float:
    """OI = (买量 − 卖量) / (买量 + 卖量)，−1~+1。"""
    b = sum(v for _, v in bids[:levels])
    a = sum(v for _, v in asks[:levels])
    return (b - a) / (b + a) if (b + a) > 0 else 0.0


def spoof_filter(events: list[dict], large_size: float = 10_000,
                 cancel_rate: float = 0.95, min_orders: int = 5) -> set:
    """按价位统计大单撤单率，返回疑似幌骗的价位集合。

    events: [{"price":..., "size":..., "cancel": True/False}, ...]
    """
    stats: dict[float, list[int]] = {}
    for e in events:
        if e.get("size", 0) >= large_size:
            s = stats.setdefault(e["price"], [0, 0])
            s[0] += 1
            s[1] += int(bool(e.get("cancel")))
    return {p for p, (n, c) in stats.items() if n >= min_orders and c / n >= cancel_rate}


def iceberg_check(traded_at_price: float, displayed: float, ratio: float = 10.0) -> dict:
    """冰山：同价累计成交量远超显示挂单量。"""
    if displayed <= 0:
        return {"iceberg": False}
    r = traded_at_price / displayed
    return {
        "iceberg": r >= ratio,
        "ratio": round(r, 1),
        "action": "STOP_BUY" if r >= ratio else "NORMAL",
        "note": "上方可能有隐藏卖压，等冰山融化再进" if r >= ratio else "",
    }


# ---------------------------------------------------------------- 代理指标

def buy_sell_pressure(df: pd.DataFrame, n: int = 20) -> dict:
    """用 K 线位置近似买卖压力（无 L2 时的替代）。

    收盘在当日区间的位置越高，说明买方越强。
    """
    d = df.tail(n).copy()
    rng = (d["high"] - d["low"]).replace(0, float("nan"))
    pos = ((d["close"] - d["low"]) / rng).fillna(0.5)
    pressure = float(pos.mean())          # 0~1，>0.6 偏多，<0.4 偏空
    vol_weighted = float((pos * d["volume"]).sum() / d["volume"].sum()) if d["volume"].sum() else pressure
    return {
        "pressure": round(pressure, 3),
        "vol_weighted": round(vol_weighted, 3),
        "bias": "偏多" if pressure > 0.6 else ("偏空" if pressure < 0.4 else "中性"),
    }


def liquidity_check(df: pd.DataFrame, min_turnover_usd: float = 20_000_000) -> dict:
    """日均成交额过滤：低于阈值不进入扫描。"""
    if "turnover" in df.columns:
        avg = float(df["turnover"].tail(20).mean())
    else:
        avg = float((df["close"] * df["volume"]).tail(20).mean())
    return {
        "avg_turnover": round(avg, 0),
        "pass": avg >= min_turnover_usd,
        "note": "流动性充足" if avg >= min_turnover_usd else "流动性不足，剔除",
    }
