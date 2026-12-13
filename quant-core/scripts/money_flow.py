"""资金面（Money Flow）

三层数据，只取数与确定性计算，**不做判断**：

1. **盘口微结构** —— 流动性、买卖压力、挂单墙（美股 L2 需订阅，无则用 K 线代理）
2. **资金流** —— 当日主力净流入、开盘/尾盘分时段、日内形态
3. **市场情绪** —— 情绪温度 0-100（市场级，非个股），带历史序列

原 `smart_money.py`（资金流 + 温度）与 `strategies/microstructure.py`（盘口）
合并而来。语义上都属于"资金面"，放在 core 层（数据与基础计算）。

为什么不做判断：同样的净流出 7 亿，在下跌初期是恐慌出逃，在末期可能是
最后洗盘。判断需要结合趋势阶段与消息面，那是模型的事。

**本模块的输出里不允许出现：score / signal / 方向结论 / 买卖动作。**
解读框架（自然语言策略）见 `quant-workflow/references/analysis-framework.md`。

用法：
    import money_flow as mf
    mf.liquidity_check(df)              # 流动性过滤
    mf.buy_sell_pressure(df)            # 买卖压力（K线代理）
    mf.fetch("NVDA.US")                 # 资金流 + 温度
"""

from __future__ import annotations

import json
import subprocess
import threading
import time
from datetime import datetime, timezone

import pandas as pd


# ================================================================
# 参照系（给模型的锚点，不含结论）
# ================================================================
# 只描述「这个数是什么、单位是什么」。
# 「多少算高、意味着什么」属于策略，写在
# quant-workflow/references/analysis-framework.md，由模型判断。
REFERENCE = {
    "net_yi": "当日主力净流入，单位亿元（负值为净流出）",
    "open_30m": "开盘 30 分钟内的净流入，单位亿元",
    "close_30m": "尾盘 30 分钟内的净流入，单位亿元",
    "midday": "盘中段（约 30%–70% 交易时间）净流入，单位亿元",
    "temperature": "市场情绪温度，0-100，市场级指标（非个股）",
    "valuation": "估值分，0-100，市场整体",
    "sentiment": "情绪分，0-100，市场整体",
    "pressure": "买卖压力，0-1，近 20 日收盘价在当日区间位置的均值",
    "turnover": "20 日均成交额，美元",
    "pcr": "Put 成交量 / Call 成交量",
    "put_share": "Put 成交量占总成交量的比例",
}


class FlowDataError(RuntimeError):
    pass


def _run(args: list[str], cli: str = "longbridge", timeout: int = 30):
    cmd = [cli, *args, "--format", "json"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError as e:
        raise FlowDataError("找不到 longbridge 命令") from e
    except subprocess.TimeoutExpired as e:
        raise FlowDataError("取数超时") from e

    out = (r.stdout or "").strip()
    if r.returncode != 0 or not out:
        msg = (r.stderr or out or "").strip()
        raise FlowDataError(msg[:300] or "接口无返回")
    try:
        return json.loads(out)
    except json.JSONDecodeError as e:
        raise FlowDataError(f"JSON 解析失败: {out[:150]}") from e


# ================================================================
# 一、盘口微结构（原 microstructure）
# ================================================================
# ⚠️ 以下 4 个函数（depth_walls / order_imbalance / spoof_filter / iceberg_check）
# 需要 Level 2 逐笔与挂单数据。美股 L2 需额外订阅，当前**未启用**，
# 仅保留以备扩展。不要误以为它们在现有数据下可用。
# 现有可用的盘口替代：buy_sell_pressure（K 线位置代理）、liquidity_check。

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


def iceberg_check(traded_at_price: float, displayed: float,
                  ratio: float = 10.0) -> dict:
    """冰山单：同价累计成交量相对显示挂单量的倍数（事实，不含建议）。

    只回答「是不是冰山、倍数多少」，至于"要不要因此不买"是策略，交模型。
    """
    if displayed <= 0:
        return {"available": False}
    r = traded_at_price / displayed
    return {
        "available": True,
        "iceberg": r >= ratio,
        "ratio": round(r, 1),
        "threshold": ratio,
    }


def buy_sell_pressure(df: pd.DataFrame, n: int = 20) -> dict:
    """用 K 线位置近似买卖压力（无 L2 时的替代）。

    收盘在当日区间的位置越高，说明买方越强。
    """
    d = df.tail(n).copy()
    rng = (d["high"] - d["low"]).replace(0, float("nan"))
    pos = ((d["close"] - d["low"]) / rng).fillna(0.5)
    pressure = float(pos.mean())          # 0~1，收盘价在区间的位置均值
    vol_weighted = float((pos * d["volume"]).sum() / d["volume"].sum()) if d["volume"].sum() else pressure
    return {
        "pressure": round(pressure, 3),
        "vol_weighted": round(vol_weighted, 3),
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


# ================================================================
# 二、资金流
# ================================================================

def capital_flow(symbol: str, cli: str = "longbridge") -> dict:
    """当日资金流：净额、分时段、日内形态（纯聚合，不含判断）

    capital --flow 返回分钟级**累计**净流入，因此：
        末值     = 当日净流入
        首尾差   = 全天累计
        区间差值 = 该时段内的净流入
    """
    raw = _run(["capital", symbol, "--flow"], cli=cli)
    if not isinstance(raw, list) or not raw:
        raise FlowDataError(f"资金流数据为空: {symbol}")

    pts = []
    for it in raw:
        if not isinstance(it, dict):
            continue
        try:
            t = it.get("time")
            v = float(it.get("inflow", 0) or 0)
        except (TypeError, ValueError):
            continue
        if t:
            pts.append((t, v))

    if len(pts) < 2:
        raise FlowDataError(f"资金流数据点过少: {len(pts)}")

    pts.sort(key=lambda x: x[0])
    net = pts[-1][1]
    first = pts[0][1]
    n = len(pts)

    def seg(a: float, b: float) -> float | None:
        if n < 20:
            return None
        i, j = int(n * a), max(int(n * b), int(n * a) + 1)
        if j >= n:
            return pts[-1][1] - pts[i][1]
        return pts[j][1] - pts[i][1]

    open_30m = seg(0.0, 0.08)
    close_30m = seg(0.92, 1.0)
    midday = seg(0.3, 0.7)

    half = n // 2
    first_half = pts[half][1] - first
    second_half = net - pts[half][1]
    if first_half < 0 and second_half > 0:
        pattern = "前半段流出，后半段回流"
    elif first_half > 0 and second_half < 0:
        pattern = "前半段流入，后半段转出"
    elif first_half < 0 and second_half < 0:
        pattern = "全天持续流出"
    elif first_half > 0 and second_half > 0:
        pattern = "全天持续流入"
    else:
        pattern = "进出均衡"

    return {
        "available": True,
        "net": net,
        "net_yi": round(net / 1e8, 2),
        "open_30m_yi": round(open_30m / 1e8, 2) if open_30m is not None else None,
        "close_30m_yi": round(close_30m / 1e8, 2) if close_30m is not None else None,
        "midday_yi": round(midday / 1e8, 2) if midday is not None else None,
        "intraday_pattern": pattern,
        "points": n,
    }


# ================================================================
# 三、市场情绪温度（带进程级缓存）
# ================================================================

# 市场温度是「市场级」数据，与单个标的无关。
# 每次分析个股都重取会浪费 8 秒/次（含历史序列两个 CLI 调用）。
_TEMP_CACHE: dict = {}
_TEMP_LOCK = threading.Lock()
_TEMP_TTL_SECONDS = 300


def market_temperature(market: str = "US", history_days: int = 10,
                       cli: str = "longbridge", use_cache: bool = True) -> dict:
    """市场情绪温度（0-100）+ 近 N 日序列

    历史接口给 temperature / valuation / sentiment 三项。
    带进程级缓存（默认 5 分钟），批量扫描时只取一次。
    """
    key = f"{market}|{history_days}"
    if use_cache:
        with _TEMP_LOCK:
            hit = _TEMP_CACHE.get(key)
            if hit and time.time() - hit[0] < _TEMP_TTL_SECONDS:
                return hit[1].copy() if isinstance(hit[1], dict) else hit[1]

    cur = _run(["market-temp", market], cli=cli)
    temp = None
    desc = ""
    if isinstance(cur, list):
        for it in cur:
            if not isinstance(it, dict):
                continue
            f = (it.get("field") or "").lower()
            if f == "temperature":
                try:
                    temp = float(it.get("value"))
                except (TypeError, ValueError):
                    pass
            elif f == "description":
                desc = it.get("value") or ""

    change = None
    series = []
    try:
        from datetime import timedelta
        end = datetime.now(timezone.utc).date()
        start = end - timedelta(days=history_days * 2)
        hist = _run(["market-temp", market, "--history",
                     "--start", start.isoformat(), "--end", end.isoformat()], cli=cli)
        if isinstance(hist, list) and hist:
            for it in hist:
                if not isinstance(it, dict):
                    continue
                try:
                    series.append({
                        "date": (it.get("time") or "")[:10],
                        "temperature": float(it.get("temperature")),
                        "valuation": float(it.get("valuation") or 0),
                        "sentiment": float(it.get("sentiment") or 0),
                    })
                except (TypeError, ValueError):
                    continue
            series.sort(key=lambda x: x["date"])
            series = series[-history_days:]
            if len(series) >= 2:
                change = round(series[-1]["temperature"] - series[0]["temperature"], 1)
    except FlowDataError:
        pass

    result = {
        "available": temp is not None,
        "market": market,
        "temperature": temp,
        "description": desc,
        "change": change,
        "series": series,
    }
    if use_cache:
        with _TEMP_LOCK:
            _TEMP_CACHE[key] = (time.time(), result)
    return result


# ================================================================
# 统一入口
# ================================================================

def fetch(symbol: str, market: str | None = None,
          cli: str = "longbridge") -> dict:
    """取齐资金面事实数据（资金流 + 情绪温度），不含判断。"""
    out = {
        "symbol": symbol,
        "available": False,
        "flow": {},
        "temperature": {},
        "reference": REFERENCE,
    }

    try:
        out["flow"] = capital_flow(symbol, cli=cli)
    except FlowDataError as e:
        out["flow_error"] = str(e)[:120]

    if market is None:
        u = symbol.upper()
        market = "US" if u.endswith(".US") else ("HK" if u.endswith(".HK") else "CN")
    try:
        out["temperature"] = market_temperature(market, cli=cli)
    except FlowDataError as e:
        out["temp_error"] = str(e)[:120]

    out["available"] = bool(out["flow"]) or bool(out["temperature"].get("available"))
    return out


def brief(d: dict) -> str:
    """一行事实摘要（不含判断）"""
    if not d.get("available"):
        return "资金面数据不可用"
    f = d.get("flow", {})
    t = d.get("temperature", {})
    parts = []
    if f.get("net_yi") is not None:
        parts.append(f"净流入 {f['net_yi']:+.2f}亿")
    if f.get("intraday_pattern"):
        parts.append(f["intraday_pattern"])
    if t.get("temperature") is not None:
        parts.append(f"情绪 {t['temperature']:.0f}")
    return " · ".join(parts)


# ================================================================
# CLI
# ================================================================
if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="资金面事实数据（仅供模型解读）")
    ap.add_argument("symbol", nargs="?", default="NVDA.US")
    a = ap.parse_args()
    print(json.dumps(fetch(a.symbol), ensure_ascii=False, indent=2))
