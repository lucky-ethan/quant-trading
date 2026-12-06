"""战法 4/5：多周期共振 + 缠论结构（可编码简化版）

流程：包含处理 → 分型 → 笔 → 中枢 → MACD 背驰
"""
from __future__ import annotations

import pandas as pd

import indicators as ind


# ---------------------------------------------------------------- 1. 包含处理

def merge_bars(df: pd.DataFrame) -> pd.DataFrame:
    """K 线包含处理：上升取"高高"，下降取"低低"。"""
    bars: list[dict] = []
    direction = 1  # 1=向上，-1=向下

    for ts, row in df.iterrows():
        h, l = float(row["high"]), float(row["low"])
        if not bars:
            bars.append({"time": ts, "high": h, "low": l, "n": 1})
            continue

        last = bars[-1]
        contained = (h <= last["high"] and l >= last["low"]) or (h >= last["high"] and l <= last["low"])
        if contained:
            if direction == 1:
                last["high"] = max(last["high"], h)
                last["low"] = max(last["low"], l)
            else:
                last["high"] = min(last["high"], h)
                last["low"] = min(last["low"], l)
            last["time"] = ts
            last["n"] += 1
        else:
            if h > last["high"] and l > last["low"]:
                direction = 1
            elif h < last["high"] and l < last["low"]:
                direction = -1
            bars.append({"time": ts, "high": h, "low": l, "n": 1})

    out = pd.DataFrame(bars)
    out.index = pd.to_datetime(out["time"])
    return out


# ---------------------------------------------------------------- 2. 分型

def find_fractals(merged: pd.DataFrame) -> list[dict]:
    """顶/底分型，并强制类型交替（相邻同类只保留更极端者）。"""
    raw = []
    h, l = merged["high"].values, merged["low"].values
    for i in range(1, len(merged) - 1):
        if h[i] > h[i - 1] and h[i] > h[i + 1]:
            raw.append({"i": i, "type": "top", "price": float(h[i]), "time": merged.index[i]})
        elif l[i] < l[i - 1] and l[i] < l[i + 1]:
            raw.append({"i": i, "type": "bottom", "price": float(l[i]), "time": merged.index[i]})

    out: list[dict] = []
    for f in raw:
        if not out:
            out.append(f)
        elif out[-1]["type"] == f["type"]:
            better = (f["price"] > out[-1]["price"]) if f["type"] == "top" else (f["price"] < out[-1]["price"])
            if better:
                out[-1] = f
        else:
            out.append(f)
    return out


# ---------------------------------------------------------------- 3. 笔

def build_strokes(fractals: list[dict], min_gap: int = 4) -> list[dict]:
    """连接顶底分型成笔：至少隔 min_gap 根合并 K 线，且方向有效。"""
    strokes = []
    for f in fractals:
        if not strokes:
            strokes.append(f)
            continue
        last = strokes[-1]
        if f["type"] == last["type"]:
            better = (f["price"] > last["price"]) if f["type"] == "top" else (f["price"] < last["price"])
            if better:
                strokes[-1] = f
            continue
        if f["i"] - last["i"] < min_gap:
            continue
        if last["type"] == "bottom" and f["price"] <= last["price"]:
            continue
        if last["type"] == "top" and f["price"] >= last["price"]:
            continue
        strokes.append(f)
    return strokes


# ---------------------------------------------------------------- 4. 中枢

def find_pivots(strokes: list[dict]) -> list[dict]:
    """连续三笔重叠区间 = 中枢；后续笔仍重叠则延伸。"""
    pivots = []
    i = 0
    while i + 2 < len(strokes):
        seg = strokes[i:i + 3]
        highs = [s["price"] for s in seg if s["type"] == "top"]
        lows = [s["price"] for s in seg if s["type"] == "bottom"]
        if not highs or not lows:
            i += 1
            continue
        zg, zd = min(highs), max(lows)
        if zg <= zd:
            i += 1
            continue
        end = i + 3
        while end < len(strokes):
            p = strokes[end]["price"]
            if zd <= p <= zg:
                end += 1
            else:
                break
        pivots.append({
            "start": seg[0]["time"], "end": strokes[end - 1]["time"],
            "zg": round(zg, 2), "zd": round(zd, 2),
            "stroke_from": i, "stroke_to": end - 1,
        })
        i = end
    return pivots


# ---------------------------------------------------------------- 5. 背驰

def macd_divergence(df: pd.DataFrame, strokes: list[dict]) -> dict:
    """用 MACD 柱面积比较相邻同向两笔，判断背驰。"""
    d = ind.enrich(df)
    bottoms = [s for s in strokes if s["type"] == "bottom"]
    if len(bottoms) < 2:
        return {"divergence": None, "reason": "底分型不足两个"}

    b1, b2 = bottoms[-2], bottoms[-1]
    seg1 = d.loc[b1["time"]:b2["time"]]
    # 取与最后一笔对应的区间
    seg2 = d.loc[b2["time"]:]
    if len(seg1) < 3 or len(seg2) < 3:
        return {"divergence": None, "reason": "区间过短"}

    area1 = float(seg1["macd_hist"].clip(upper=0).abs().sum())
    area2 = float(seg2["macd_hist"].clip(upper=0).abs().sum())

    if b2["price"] < b1["price"] and area2 < area1 * 0.8:
        return {"divergence": "bullish", "price_low": round(b2["price"], 2),
                "area_prev": round(area1, 3), "area_now": round(area2, 3),
                "reason": "价格创新低但 MACD 绿柱面积缩小 → 底背驰"}
    return {"divergence": None, "area_prev": round(area1, 3), "area_now": round(area2, 3),
            "reason": "无背驰"}


# ---------------------------------------------------------------- 6. 结构汇总

def chan_structure(df: pd.DataFrame) -> dict:
    merged = merge_bars(df)
    frac = find_fractals(merged)
    strokes = build_strokes(frac)
    pivots = find_pivots(strokes)
    div = macd_divergence(df, strokes)

    last_close = float(df["close"].iloc[-1])
    pos = "未知"
    if pivots:
        p = pivots[-1]
        if last_close > p["zg"]:
            pos = "中枢上方（突破/趋势）"
        elif last_close < p["zd"]:
            pos = "中枢下方（可能超跌）"
        else:
            pos = "中枢内部（震荡）"

    return {
        "merged_bars": len(merged),
        "fractals": len(frac),
        "strokes": len(strokes),
        "pivots": pivots[-2:],
        "position": pos,
        "divergence": div,
        "last_fractal": frac[-1] if frac else None,
    }


# ---------------------------------------------------------------- 7. 多周期共振

def multi_tf_confluence(daily: pd.DataFrame, h60: pd.DataFrame,
                        m15: pd.DataFrame) -> dict:
    """日线定方向 → 60m 等回调 → 15m 找底分型。"""
    D = ind.enrich(daily)
    H = ind.enrich(h60)
    d, h = D.iloc[-1], H.iloc[-1]

    ma20_slope = float(D["ma20"].iloc[-1] - D["ma20"].iloc[-6]) if len(D) >= 6 else 0.0

    checks = {}
    checks["日线多头"] = bool(d["close"] > d["ma50"] and ma20_slope > 0)
    checks["日线趋势强度"] = bool(pd.notna(d["adx"]) and d["adx"] >= 20)
    checks["60m站稳MA50"] = bool(h["close"] > h["ma50"])
    checks["60m回调至MA20附近"] = bool(h["close"] <= h["ma20"] * 1.03)

    m15_struct = chan_structure(m15)
    checks["15m底分型"] = bool(m15_struct["last_fractal"] and m15_struct["last_fractal"]["type"] == "bottom")

    score = sum(checks.values())
    grade = "A" if score >= 4 else ("B" if score == 3 else "C")

    return {
        "checks": checks,
        "score": score,
        "grade": grade,
        "action": "可入场" if grade == "A" else ("观察，等 15m 底分型" if grade == "B" else "不做"),
        "detail_15m": m15_struct,
    }
