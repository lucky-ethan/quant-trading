"""聪明钱（Smart Money）

"聪明钱"不是一个指标，而是一组观察角度：大资金往哪走、情绪到哪了、
盘口谁在挂单。本模块把它们收敛成一个 -1~+1 的信号分。

三个维度
--------
1. 资金流（capital）   ：当日净流入、开盘/尾盘异动、日内趋势
2. 情绪温度（market-temp）：市场整体温度、估值分、情绪分及其变化
3. 盘口（depth，可选）  ：买卖档挂单失衡

核心判断：**背离才是信息，同向只是确认。**
  - 价跌 + 资金流入  = 有人接货（看多）
  - 价涨 + 资金流出  = 有人派发（看空）
  - 同向            = 趋势确认，不提供额外 alpha

用法：
    from smart_money import analyze
    r = analyze("NVDA.US", price_change_1d=-0.5, price_change_5d=-8.1)
"""

from __future__ import annotations

import json
import subprocess
from datetime import datetime, timezone


class FlowDataError(RuntimeError):
    pass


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
    """当日资金流：净额、分时段、日内趋势

    capital --flow 返回分钟级**累计**净流入，因此：
      - 最后一个点 = 当日净流入
      - 首尾差 = 全天累计
      - 分段差 = 某时段内的净流入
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

    def seg(a: float, b: float) -> float:
        """取 [a,b) 比例区间内的净流入（相对全天）"""
        i, j = int(n * a), max(int(n * b), int(n * a) + 1)
        if j >= n:
            return pts[-1][1] - pts[i][1]
        return pts[j][1] - pts[i][1]

    open_30m = seg(0.0, 0.08) if n >= 20 else None      # 开盘约 30 分钟
    close_30m = seg(0.92, 1.0) if n >= 20 else None     # 尾盘约 30 分钟
    midday = seg(0.3, 0.7) if n >= 20 else None

    # 日内趋势：后半段净流入 vs 前半段
    half = n // 2
    first_half = pts[half][1] - first
    second_half = net - pts[half][1]
    if first_half < 0 and second_half > 0:
        trend = "流出收敛（后半段转流入）"
    elif first_half > 0 and second_half < 0:
        trend = "流入衰减（后半段转流出）"
    elif first_half < 0 and second_half < 0:
        trend = "持续流出"
    elif first_half > 0 and second_half > 0:
        trend = "持续流入"
    else:
        trend = "均衡"

    return {
        "available": True,
        "net": net,
        "net_yi": round(net / 1e8, 2),          # 亿元
        "open_30m_yi": round(open_30m / 1e8, 2) if open_30m is not None else None,
        "close_30m_yi": round(close_30m / 1e8, 2) if close_30m is not None else None,
        "midday_yi": round(midday / 1e8, 2) if midday is not None else None,
        "trend": trend,
        "points": n,
    }


def market_temperature(market: str = "US", history_days: int = 10,
                       cli: str = "longbridge") -> dict:
    """市场情绪温度（0-100，越高越乐观）+ 近期变化

    历史接口返回 temperature / valuation / sentiment 三项，
    取 temperature 看整体，valuation 看估值贵贱，sentiment 看情绪冷热。
    """
    # 当前快照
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

    # 近 N 日趋势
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

    return {
        "available": temp is not None,
        "market": market,
        "temperature": temp,
        "description": desc,
        "change": change,
        "series": series,
    }


def score_flow(net_yi: float | None, price_change_1d: float | None = None,
               price_change_5d: float | None = None,
               close_30m_yi: float | None = None) -> dict:
    """资金流打分（-1~+1，正值看多）"""
    if net_yi is None:
        return {"score": 0.0, "signal": "资金流不可用"}

    # 基础：净流入绝对值（以亿元为单位，按个股体量粗调）
    if net_yi >= 10:
        base = 0.6
    elif net_yi >= 3:
        base = 0.3
    elif net_yi > -3:
        base = 0.0
    elif net_yi > -10:
        base = -0.3
    else:
        base = -0.6

    signal = f"净流入 {net_yi:+.2f} 亿"
    note = ""

    # 背离判断（核心）
    if price_change_5d is not None:
        if price_change_5d <= -3 and net_yi > 0:
            base = max(base + 0.3, 0.4)
            note = "价跌钱进 → 资金吸筹（底部特征）"
        elif price_change_5d >= 3 and net_yi < 0:
            base = min(base - 0.3, -0.4)
            note = "价涨钱出 → 资金派发（顶部特征）"
        elif price_change_5d <= -3 and net_yi < -10:
            note = "价跌钱出 → 趋势确认，暂无明显支撑"
        elif price_change_5d >= 3 and net_yi > 10:
            note = "价涨钱进 → 趋势确认，动能延续"

    # 尾盘异动
    if close_30m_yi is not None and abs(close_30m_yi) >= 2:
        if close_30m_yi > 0:
            base += 0.1
            note = (note + "｜" if note else "") + f"尾盘净流入 {close_30m_yi:+.1f} 亿（机构建仓/护盘）"
        else:
            base -= 0.1
            note = (note + "｜" if note else "") + f"尾盘净流出 {close_30m_yi:+.1f} 亿（尾盘走弱）"

    base = max(-1.0, min(1.0, base))
    if note:
        signal += "｜" + note

    return {"score": round(base, 3), "signal": signal, "note": note}


def score_temperature(temp_info: dict) -> dict:
    """情绪温度打分（-1~+1，正值看多）"""
    t = temp_info.get("temperature")
    if t is None:
        return {"score": 0.0, "signal": "情绪温度不可用"}

    # 温度本身：极冷（<20）是反向看多机会，极热（>80）要警惕
    if t <= 20:
        base, desc = 0.5, "极冷（反向看多）"
    elif t <= 35:
        base, desc = 0.2, "偏冷"
    elif t <= 65:
        base, desc = 0.0, "中性"
    elif t <= 80:
        base, desc = -0.2, "偏热"
    else:
        base, desc = -0.5, "过热（警惕）"

    # 趋势修正
    chg = temp_info.get("change")
    trend_note = ""
    if chg is not None:
        if chg <= -10:
            trend_note = f"且 10 日内降温 {chg}点（加速转冷）"
            if base > 0:
                base += 0.1  # 更冷 → 反向机会更大
        elif chg >= 10:
            trend_note = f"且 10 日内升温 +{chg}点（加速转热）"
            if base <= 0:
                base -= 0.1

    base = max(-1.0, min(1.0, base))
    signal = f"温度 {t:.0f}｜{desc}{trend_note}"
    return {"score": round(base, 3), "signal": signal}


def analyze(symbol: str, price_change_1d: float | None = None,
            price_change_5d: float | None = None,
            market: str | None = None,
            cli: str = "longbridge") -> dict:
    """聪明钱综合判定

    返回
    ----
    {
      "symbol": ...,
      "flow": {...}, "temperature": {...},
      "flow_score": ..., "temp_score": ...,
      "score": 综合分 -1~1,
      "signal": 一句话结论,
      "available": bool
    }
    """
    out = {
        "symbol": symbol,
        "available": False,
        "flow": {},
        "temperature": {},
        "flow_score": 0.0,
        "temp_score": 0.0,
        "score": 0.0,
        "signal": "数据不可用",
    }

    # 资金流
    try:
        flow = capital_flow(symbol, cli=cli)
        out["flow"] = flow
        fs = score_flow(flow.get("net_yi"), price_change_1d, price_change_5d,
                        flow.get("close_30m_yi"))
        out["flow_score"] = fs["score"]
        out["flow_signal"] = fs["signal"]
    except FlowDataError as e:
        out["flow_error"] = str(e)[:120]
        fs = {"score": 0.0, "signal": "资金流不可用"}

    # 情绪温度（按标的推断市场）
    if market is None:
        market = "US" if symbol.upper().endswith(".US") else (
            "HK" if symbol.upper().endswith(".HK") else "CN")
    try:
        temp = market_temperature(market, cli=cli)
        out["temperature"] = temp
        ts = score_temperature(temp)
        out["temp_score"] = ts["score"]
        out["temp_signal"] = ts["signal"]
    except FlowDataError as e:
        out["temp_error"] = str(e)[:120]
        ts = {"score": 0.0, "signal": "情绪温度不可用"}

    # 综合：资金流权重 0.7，情绪 0.3
    total = fs["score"] * 0.7 + ts["score"] * 0.3
    out["score"] = round(max(-1.0, min(1.0, total)), 3)
    out["available"] = bool(out["flow"]) or bool(out["temperature"])
    out["signal"] = f"{fs['signal']}｜{ts['signal']}" if out["available"] else "数据不可用"
    return out


def format_line(r: dict) -> str:
    """一行摘要，便于表格"""
    if not r.get("available"):
        return "聪明钱不可用"
    f = r.get("flow", {})
    t = r.get("temperature", {})
    parts = []
    if f.get("net_yi") is not None:
        parts.append(f"资金 {f['net_yi']:+.2f}亿")
    if f.get("trend"):
        parts.append(f["trend"])
    if t.get("temperature") is not None:
        parts.append(f"情绪 {t['temperature']:.0f}")
    return " · ".join(parts) + f"｜{r.get('score', 0):+.2f}"


# ---------------------------------------------------------------- CLI
if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="聪明钱分析")
    ap.add_argument("symbol", nargs="?", default="NVDA.US")
    ap.add_argument("--chg1d", type=float, default=None)
    ap.add_argument("--chg5d", type=float, default=None)
    a = ap.parse_args()

    res = analyze(a.symbol, price_change_1d=a.chg1d, price_change_5d=a.chg5d)
    print(json.dumps(res, ensure_ascii=False, indent=2))
