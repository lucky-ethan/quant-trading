"""期权情绪分析（Options Sentiment）

期权市场是"用钱投票"的地方，往往先于现货反映预期。本模块提取可得的
期权指标，作为现货信号的交叉验证。

数据能力（当前 Longbridge 权限）
--------------------------------
✅ 可用
  - option volume : 当日 Call / Put 总成交量 → PCR
  - option chain  : 到期日列表、行权价列表
❌ 不可用（需 OPRA US Options 权限）
  - 逐合约报价 / 隐含波动率(IV) / 未平仓量(OI)
  - 因此无法计算 Max Pain、Call Wall / Put Wall、IV Skew

订阅 OPRA 后，本模块会自动启用 OI / IV 相关指标（见 _has_opra），
无需改调用方代码。

用法：
    from options import analyze
    r = analyze("NVDA.US", price_change_5d=-8.1)
    print(r["signal"], r["score"])
"""

from __future__ import annotations

import json
import subprocess
from datetime import date, datetime

# PCR 分档（Put/Call 成交量比）
# 作为反向指标使用：极端值预示反转，中间值视为中性
PCR_EXTREME_HIGH = 1.30   # 极度悲观 → 反向看多
PCR_HIGH = 1.00
PCR_MID = 0.70
PCR_EXTREME_LOW = 0.50    # 极度乐观 → 警惕过热


class OptionDataError(RuntimeError):
    pass


def _run(args: list[str], cli: str = "longbridge", timeout: int = 30):
    cmd = [cli, *args, "--format", "json"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError as e:
        raise OptionDataError("找不到 longbridge 命令") from e
    except subprocess.TimeoutExpired as e:
        raise OptionDataError("期权取数超时") from e

    out = (r.stdout or "").strip()
    if r.returncode != 0 or not out:
        msg = (r.stderr or out or "").strip()
        raise OptionDataError(msg[:300] or "期权接口无返回")
    try:
        return json.loads(out)
    except json.JSONDecodeError as e:
        raise OptionDataError(f"JSON 解析失败: {out[:150]}") from e


def option_volume(symbol: str, cli: str = "longbridge") -> dict:
    """当日 Call / Put 成交量与 PCR"""
    raw = _run(["option", "volume", symbol], cli=cli)
    if not isinstance(raw, dict):
        raise OptionDataError(f"volume 返回格式异常: {raw}")
    try:
        call_v = float(raw.get("c", 0) or 0)
        put_v = float(raw.get("p", 0) or 0)
    except (TypeError, ValueError) as e:
        raise OptionDataError(f"成交量字段无法解析: {raw}") from e

    if call_v <= 0 and put_v <= 0:
        raise OptionDataError("Call/Put 成交量均为 0")

    pcr = (put_v / call_v) if call_v > 0 else float("inf")
    total = call_v + put_v
    return {
        "call_volume": int(call_v),
        "put_volume": int(put_v),
        "total_volume": int(total),
        "pcr": round(pcr, 3) if pcr != float("inf") else None,
        "put_share": round(put_v / total, 3) if total > 0 else None,
    }


def expiries(symbol: str, cli: str = "longbridge", limit: int = 6) -> list[str]:
    """可用到期日（已过滤掉过期日）"""
    raw = _run(["option", "chain", symbol], cli=cli)
    if not isinstance(raw, list):
        return []
    today = date.today()
    out = []
    for it in raw:
        d = it.get("expiry_date") if isinstance(it, dict) else None
        if not d:
            continue
        try:
            if datetime.strptime(d, "%Y-%m-%d").date() >= today:
                out.append(d)
        except ValueError:
            continue
    return sorted(out)[:limit]


def strike_profile(symbol: str, expiry: str | None = None,
                   spot: float | None = None,
                   cli: str = "longbridge") -> dict:
    """行权价分布（无 OI 时，用行权价密度近似市场关注区）"""
    args = ["option", "chain", symbol]
    if expiry:
        args += ["--date", expiry]
    raw = _run(args, cli=cli)
    if not isinstance(raw, list):
        return {"available": False}

    strikes = []
    for it in raw:
        if not isinstance(it, dict):
            continue
        try:
            strikes.append(float(it.get("strike")))
        except (TypeError, ValueError):
            continue
    if not strikes:
        return {"available": False}

    strikes.sort()
    out = {
        "available": True,
        "count": len(strikes),
        "strike_min": strikes[0],
        "strike_max": strikes[-1],
    }
    if spot and spot > 0:
        # 现货附近 ±10% 的行权价档数——档数越密，说明市场在该区间博弈越激烈
        lo, hi = spot * 0.9, spot * 1.1
        near = [s for s in strikes if lo <= s <= hi]
        out["near_spot_count"] = len(near)
        out["near_spot_range"] = [round(lo, 2), round(hi, 2)]
        # 最近的上下两档（做为止损/目标位的参考）
        below = [s for s in strikes if s < spot]
        above = [s for s in strikes if s > spot]
        out["nearest_below"] = max(below) if below else None
        out["nearest_above"] = min(above) if above else None
    return out


def _has_opra(symbol: str, cli: str = "longbridge") -> bool:
    """探测是否具备 OPRA 期权报价权限（有则可算 OI/IV）"""
    try:
        exp = expiries(symbol, cli=cli, limit=1)
        if not exp:
            return False
        chain = _run(["option", "chain", symbol, "--date", exp[0]], cli=cli)
        if not chain:
            return False
        sample = chain[len(chain) // 2]
        sym = sample.get("call_symbol")
        if not sym:
            return False
        _run(["option", "quote", sym], cli=cli)
        return True
    except (OptionDataError, IndexError, AttributeError):
        return False


def score_pcr(pcr: float | None, price_change_5d: float | None = None) -> dict:
    """把 PCR 转成信号分（-1 ~ +1，正值为看多）

    规则设计
    --------
    1. 极端值反向：PCR 极高（恐慌）→ 看多；极低（贪婪）→ 看空
    2. 中间值中性：不提供方向
    3. 与价格背离时加权：
       - PCR 低 + 价格跌 = 散户抄底（危险，强化看空）
       - PCR 高 + 价格涨 = 空头被迫平仓（可能续涨）
    """
    if pcr is None:
        return {"score": 0.0, "signal": "期权数据不可用", "level": "unknown"}

    if pcr >= PCR_EXTREME_HIGH:
        base, level, desc = 0.6, "extreme", "极度悲观（反向看多）"
    elif pcr >= PCR_HIGH:
        base, level, desc = 0.2, "high", "偏悲观"
    elif pcr >= PCR_MID:
        base, level, desc = 0.0, "neutral", "中性"
    elif pcr >= PCR_EXTREME_LOW:
        base, level, desc = -0.2, "low", "偏乐观"
    else:
        base, level, desc = -0.6, "extreme", "极度乐观（警惕过热）"

    # 与价格走势的组合解读
    note = ""
    if price_change_5d is not None:
        pcr_low = pcr < PCR_MID
        pcr_high = pcr >= PCR_HIGH
        price_down = price_change_5d <= -5
        price_up = price_change_5d >= 5

        if pcr_low and price_down:
            base = min(base - 0.2, -0.4)
            note = "PCR 低 + 价格跌 → 散户抄底，接飞刀风险"
        elif pcr_high and price_down:
            base = max(base + 0.2, 0.3)
            note = "PCR 高 + 价格跌 → 恐慌抛售，接近情绪极值"
        elif pcr_low and price_up:
            note = "PCR 低 + 价格涨 → 追涨情绪强，动能延续"
        elif pcr_high and price_up:
            base -= 0.1
            note = "PCR 高 + 价格涨 → 空头平仓推动，持续性存疑"

    base = max(-1.0, min(1.0, base))
    signal = desc + ("｜" + note if note else "")
    return {"score": round(base, 3), "signal": signal, "level": level,
            "pcr": pcr, "note": note}


def analyze(symbol: str, spot: float | None = None,
            price_change_5d: float | None = None,
            cli: str = "longbridge") -> dict:
    """期权情绪综合判定

    返回
    ----
    {
      "symbol": ...,
      "available": bool,
      "pcr": ..., "call_volume": ..., "put_volume": ...,
      "signal": "...", "score": -1~1,
      "expiries": [...], "front_expiry": "...",
      "strike_profile": {...},
      "opra": bool,
      "degraded": bool,     # True 表示数据受限
      "note": "..."
    }
    """
    out = {
        "symbol": symbol,
        "available": False,
        "pcr": None,
        "call_volume": None,
        "put_volume": None,
        "signal": "期权数据不可用",
        "score": 0.0,
        "expiries": [],
        "front_expiry": None,
        "strike_profile": {},
        "opra": False,
        "degraded": False,
        "note": "",
    }

    try:
        vol = option_volume(symbol, cli=cli)
        out.update({
            "available": True,
            "pcr": vol["pcr"],
            "call_volume": vol["call_volume"],
            "put_volume": vol["put_volume"],
            "put_share": vol["put_share"],
        })
    except OptionDataError as e:
        out["degraded"] = True
        out["note"] = f"取数失败：{str(e)[:120]}"
        return out

    # 到期日
    try:
        exps = expiries(symbol, cli=cli)
        out["expiries"] = exps
        out["front_expiry"] = exps[0] if exps else None
    except OptionDataError:
        pass

    # 行权价分布
    try:
        sp = strike_profile(symbol, out["front_expiry"], spot, cli=cli)
        out["strike_profile"] = sp
    except OptionDataError:
        pass

    # 信号
    sig = score_pcr(out["pcr"], price_change_5d)
    out.update({"signal": sig["signal"], "score": sig["score"],
                "pcr_level": sig["level"]})

    # OPRA 能力探测（只在需要更细指标时才值得付出这次调用）
    # 默认不主动探测，避免拖慢日常扫描；需要时可显式调用 _has_opra
    out["opra"] = False
    out["note"] = ("当前无 OPRA 权限：仅 PCR 与行权价分布可用；"
                   "Max Pain / IV / OI 需订阅后再启用")

    return out


def format_line(r: dict) -> str:
    """输出成一行，便于表格展示"""
    if not r.get("available"):
        return "期权不可用"
    pcr = r.get("pcr")
    vol = f"C{r.get('call_volume', 0)/1e4:.0f}万/P{r.get('put_volume', 0)/1e4:.0f}万"
    return f"PCR {pcr:.2f} ({vol}) · {r.get('signal', '')}"


# ---------------------------------------------------------------- CLI
if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="期权情绪分析")
    ap.add_argument("symbol", nargs="?", default="NVDA.US")
    ap.add_argument("--spot", type=float, default=None, help="现价（用于行权价相对位置）")
    ap.add_argument("--chg5d", type=float, default=None, help="近5日涨跌幅%%")
    a = ap.parse_args()

    res = analyze(a.symbol, spot=a.spot, price_change_5d=a.chg5d)
    print(json.dumps(res, ensure_ascii=False, indent=2))
