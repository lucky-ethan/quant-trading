"""资金流与市场情绪数据（Smart Money Data）

**职责边界**：只做「取数 + 确定性聚合」，**不做判断**。

把「净流入 -7 亿」直接翻译成「看空」是危险的——同样的数字在
下跌初期是恐慌出逃，在下跌末期可能是主力最后洗盘。判断需要结合
趋势阶段、价格位置、消息面，这些是模型该干的活。

本模块只提供：
    - 当日主力净流入（绝对值）
    - 分时段拆分（开盘/午盘/尾盘）——这是机构行为的时间特征
    - 日内趋势（前半段 vs 后半段）
    - 市场情绪温度及其历史（0-100，含估值分与情绪分）

解读框架见 references/analysis-framework.md。

数据口径
--------
capital --flow 返回**分钟级累计净流入**，因此：
    - 末值       = 当日净流入
    - 首尾差     = 全天累计
    - 区间差值   = 该时段内的净流入

用法：
    from smart_money import fetch
    d = fetch("NVDA.US")
    print(d["flow"]["net_yi"], d["temperature"]["temperature"])
"""

from __future__ import annotations

import json
import subprocess
import threading
import time
from datetime import datetime, timezone

# 参照系（锚点，不含结论）
REFERENCE = {
    "net_yi": "当日主力净流入，单位亿元。绝对值需结合个股流通市值判断",
    "open_30m": "开盘 30 分钟净流入。机构建仓/出逃常集中在此",
    "close_30m": "尾盘 30 分钟净流入。护盘或调仓的信号",
    "temperature": "市场情绪温度 0-100。>80 过热，<20 过冷；变化方向比绝对值重要",
    "valuation": "估值分 0-100。越高越贵（该指标为市场整体，非个股）",
    "sentiment": "情绪分 0-100。越高越亢奋",
}


class FlowDataError(RuntimeError):
    pass


# 市场温度是「市场级」数据，与单个标的无关。
# 每次分析个股都重取会浪费 8 秒/次（含历史序列两个 CLI 调用）。
# 这里做进程级缓存（TTL 内复用），14 个标的只取一次。
_TEMP_CACHE: dict = {}
_TEMP_LOCK = threading.Lock()
_TEMP_TTL_SECONDS = 300


def _run(args: list[str], cli: str = "longbridge", timeout: int = 30):
    cmd = [cli, *args, "--format", "json"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError as e:
        raise FlowDataError("找不到 longbridge 命令") from e
    except subprocess.TimeoutExpired as e:
        raise FlowDataError("资金流取数超时") from e

    out = (r.stdout or "").strip()
    if r.returncode != 0 or not out:
        msg = (r.stderr or out or "").strip()
        raise FlowDataError(msg[:300] or "资金流接口无返回")
    try:
        return json.loads(out)
    except json.JSONDecodeError as e:
        raise FlowDataError(f"JSON 解析失败: {out[:150]}") from e


def capital_flow(symbol: str, cli: str = "longbridge") -> dict:
    """当日资金流：净额、分时段、日内趋势（纯聚合，不含判断）"""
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
        """取 [a,b) 比例区间的净流入"""
        if n < 20:
            return None
        i, j = int(n * a), max(int(n * b), int(n * a) + 1)
        if j >= n:
            return pts[-1][1] - pts[i][1]
        return pts[j][1] - pts[i][1]

    open_30m = seg(0.0, 0.08)
    close_30m = seg(0.92, 1.0)
    midday = seg(0.3, 0.7)

    # 日内趋势描述（事实陈述，非判断）
    half = n // 2
    first_half = pts[half][1] - first
    second_half = net - pts[half][1]
    if first_half < 0 and second_half > 0:
        trend = "前半段流出，后半段回流"
    elif first_half > 0 and second_half < 0:
        trend = "前半段流入，后半段转出"
    elif first_half < 0 and second_half < 0:
        trend = "全天持续流出"
    elif first_half > 0 and second_half > 0:
        trend = "全天持续流入"
    else:
        trend = "进出均衡"

    return {
        "available": True,
        "net": net,
        "net_yi": round(net / 1e8, 2),
        "open_30m_yi": round(open_30m / 1e8, 2) if open_30m is not None else None,
        "close_30m_yi": round(close_30m / 1e8, 2) if close_30m is not None else None,
        "midday_yi": round(midday / 1e8, 2) if midday is not None else None,
        "intraday_pattern": trend,
        "points": n,
    }


def market_temperature(market: str = "US", history_days: int = 10,
                       cli: str = "longbridge", use_cache: bool = True) -> dict:
    """市场情绪温度（0-100）+ 近 N 日序列

    历史接口给 temperature / valuation / sentiment 三项。

    带进程级缓存（默认 5 分钟）：市场温度是市场级数据，与个股无关，
    批量扫描时不应每个标的都重取。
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


def fetch(symbol: str, market: str | None = None,
          cli: str = "longbridge") -> dict:
    """取齐资金流与情绪事实数据。

    不返回「看多/看空」结论。
    """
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
        return "资金流数据不可用"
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


# ---------------------------------------------------------------- CLI
if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="资金流与情绪事实数据（仅供模型解读）")
    ap.add_argument("symbol", nargs="?", default="NVDA.US")
    a = ap.parse_args()

    print(json.dumps(fetch(a.symbol), ensure_ascii=False, indent=2))
