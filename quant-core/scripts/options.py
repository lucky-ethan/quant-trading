"""期权市场数据（Options Data）

**职责边界**：本模块只做「取数 + 确定性计算」，**不做判断**。

为什么不做判断：PCR 是高是低、意味着什么，取决于当时的市场环境、价格走势、
持仓结构，这些只有大模型结合上下文才能判断。把阈值写死在代码里
（如 `if pcr < 0.5: 看空`）等于用脚本替代分析，会丢掉模型的判断力。

本模块输出的是**事实 + 参照系**：
    {"pcr": 0.641, "reference": "1.0 为均衡，>1.3 恐慌，<0.5 贪婪"}

怎么解读由调用方（模型）决定，见 references/analysis-framework.md。

数据能力（当前 Longbridge 权限）
--------------------------------
✅ option volume : Call / Put 总成交量 → PCR
✅ option chain  : 到期日、行权价列表
❌ 逐合约报价 / IV / OI（需 OPRA US Options 权限）
   → 订阅后 _has_opra() 返回 True，可扩展 MaxPain / Wall / Skew

用法：
    from options import fetch
    d = fetch("NVDA.US")
    print(d["pcr"], d["call_volume"], d["put_volume"])
"""

from __future__ import annotations

import json
import subprocess
from datetime import date, datetime

# 参照系（给模型做判断时的锚点，不含结论）
REFERENCE = {
    "pcr": "Put/Call 成交量比。1.0 为多空均衡；>1.3 恐慌区间；<0.5 贪婪区间",
    "put_share": "Put 成交量占总成交的比例。>0.5 偏空，<0.35 偏多",
    "strike_density": "现货 ±10% 内的行权价档数。档数越密，该区间博弈越激烈",
}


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
        data = json.loads(out)
    except json.JSONDecodeError as e:
        raise OptionDataError(f"JSON 解析失败: {out[:150]}") from e
    # 退出码 0 但响应体是 {"error": ...} —— 不能当成功（否则 _has_opra 会误判有权限）
    if isinstance(data, dict) and "error" in data:
        raise OptionDataError(str(data["error"])[:300])
    return data


def option_volume(symbol: str, cli: str = "longbridge") -> dict:
    """Call / Put 成交量与 PCR（纯计算，不含判断）"""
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

    total = call_v + put_v
    return {
        "call_volume": int(call_v),
        "put_volume": int(put_v),
        "total_volume": int(total),
        "pcr": round(put_v / call_v, 3) if call_v > 0 else None,
        "put_share": round(put_v / total, 3) if total > 0 else None,
    }


def expiries(symbol: str, cli: str = "longbridge",
             limit: int | None = 6) -> list[str]:
    """可用到期日（已过滤过期日）。

    limit=None 返回全部（含月度/远月）。默认只给最近 6 个，是为了扫描表里
    的「近月」字段；但只取 6 个会让 12 月底的 NVDA 只看到周度合约、看不到
    2027-01-15 这类月度——分析买 Call 时会被误导成「只有周度」，所以
    fetch 里额外给了完整列表。
    """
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
    out = sorted(out)
    return out if limit is None else out[:limit]


def strike_profile(symbol: str, expiry: str | None = None,
                   spot: float | None = None,
                   cli: str = "longbridge") -> dict:
    """行权价分布（无 OI 时，用行权价密度反映市场关注区）"""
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
        lo, hi = spot * 0.9, spot * 1.1
        near = [s for s in strikes if lo <= s <= hi]
        out["near_spot_count"] = len(near)
        out["near_spot_range"] = [round(lo, 2), round(hi, 2)]
        below = [s for s in strikes if s < spot]
        above = [s for s in strikes if s > spot]
        out["nearest_below"] = max(below) if below else None
        out["nearest_above"] = min(above) if above else None
    return out


def _has_opra(symbol: str, cli: str = "longbridge") -> bool:
    """探测是否具备 OPRA 期权报价权限（有则可扩展 OI / IV 指标）"""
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


def fetch(symbol: str, spot: float | None = None,
          cli: str = "longbridge") -> dict:
    """取齐期权事实数据，附带参照系。

    不返回任何「看多/看空」结论——那是模型该做的。
    """
    out = {
        "symbol": symbol,
        "available": False,
        "pcr": None,
        "call_volume": None,
        "put_volume": None,
        "put_share": None,
        "expiries": [],
        "near_expiries": [],
        "expiry_count": 0,
        "front_expiry": None,
        "strike_profile": {},
        "opra": False,
        "reference": REFERENCE,
        "note": "",
    }

    try:
        vol = option_volume(symbol, cli=cli)
    except OptionDataError as e:
        out["note"] = f"取数失败：{str(e)[:120]}"
        return out

    out.update({
        "available": True,
        "pcr": vol["pcr"],
        "call_volume": vol["call_volume"],
        "put_volume": vol["put_volume"],
        "put_share": vol["put_share"],
    })

    try:
        exps = expiries(symbol, cli=cli, limit=None)   # 全部到期日（含月度/远月）
        out["expiries"] = exps
        out["near_expiries"] = exps[:6]
        out["expiry_count"] = len(exps)
        out["front_expiry"] = exps[0] if exps else None
    except OptionDataError:
        pass

    try:
        out["strike_profile"] = strike_profile(
            symbol, out["front_expiry"], spot, cli=cli)
    except OptionDataError:
        pass

    out["note"] = ("无 OPRA 权限：仅 PCR 与行权价分布；"
                   "IV / OI / MaxPain 需订阅后启用")
    return out


def brief(d: dict) -> str:
    """一行事实摘要（不含判断）"""
    if not d.get("available"):
        return "期权数据不可用"
    parts = [f"PCR {d['pcr']:.2f}" if d.get("pcr") is not None else "PCR n/a"]
    if d.get("call_volume") is not None:
        parts.append(f"C{d['call_volume']/1e4:.0f}万/P{d['put_volume']/1e4:.0f}万")
    if d.get("front_expiry"):
        parts.append(f"近月{d['front_expiry']}")
    return " · ".join(parts)


# ---------------------------------------------------------------- CLI
if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="期权事实数据（仅供模型解读）")
    ap.add_argument("symbol", nargs="?", default="NVDA.US")
    ap.add_argument("--spot", type=float, default=None)
    a = ap.parse_args()

    print(json.dumps(fetch(a.symbol, spot=a.spot), ensure_ascii=False, indent=2))
