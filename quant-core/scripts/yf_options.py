#!/usr/bin/env python3
"""期权链分析（Yahoo Finance / yfinance）——补「无 OPRA」的缺口

**职责边界**：只做「取数 + 确定性计算」，**不做判断**（同 options.py）。
输出的是事实 + 参照系：ATM IV、Put/Call OI、OI 墙、Max Pain、净 GEX 估算。

数据来源与边界（必须写进报告的数据边界）
----------------------------------------
- 来源：yfinance（Yahoo Finance 的非官方接口，**延迟约 15 分钟**，可能被限流 429）
- 字段：strike / lastPrice / bid / ask / impliedVolatility / openInterest / volume
- IV 对低流动性合约经常不可靠（stale / 异常大）；OI 是 OCC 每日更新一次的持仓
- GEX / Max Pain 是**按 OI 与 Black-Scholes 反推的估算**，不是交易所公布的数：
    · GEX 符号约定：做市商 long call / short put（指数常用假设；个股只是近似）
    · 只有单一日期的链（不含跨期持仓），不能当全市场 gamma 暴露
- 不含 Greeks 原值（delta 需从 IV 反推）；不含逐笔成交、做市商实际持仓

用法：
    python3 yf_options.py --symbol NVDA.US
    python3 yf_options.py --symbol NVDA.US --expiry 2027-01-15
    python3 yf_options.py --symbol NVDA.US --list
    python3 yf_options.py --symbol NVDA.US --json

作为模块：
    from yf_options import fetch, analyze, max_pain, net_gex_at
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import date, datetime
from statistics import NormalDist

try:
    import numpy as np
    import pandas as pd
except ImportError as e:  # pragma: no cover
    raise SystemExit(f"需要 numpy/pandas：{e}")

_SQRT2 = math.sqrt(2.0)
_N = NormalDist().cdf


class YfOptionsError(RuntimeError):
    """yfinance 取数失败 / 不支持的市场。"""


# 参照系（给模型做判断的锚点，不含结论）
REFERENCE = {
    "atm_iv": "平值隐含波动率（%）。与已实现波动率(RV)对比：IV>RV 说明期权贵，IV<RV 说明便宜",
    "iv_skew": "ATM Put IV − ATM Call IV（vol 点）。正=下行保护更贵（偏空/避险需求），负=上行更贵",
    "pcr_oi": "Put 持仓量 / Call 持仓量。>1 空头持仓偏重，<0.6 Call 偏重（拥挤多头）",
    "pcr_vol": "Put 成交量 / Call 成交量（当日）",
    "wall": "OI 最集中的行权价：call wall 在上方、put wall 在下方。是持仓分布，不是支撑/阻力的保证",
    "max_pain": "使到期期权买方总亏损最大的行权价（按 OI 加权）。到期日常被价格『钉住』的参考位，不是预测",
    "net_gex": "按 OI×BS Gamma 估算的做市商净 Gamma 敞口（$ 每 1% 标的波动）。正=做市商高抛低吸抑制波动，负=追涨杀跌放大波动",
    "gamma_flip": "净 GEX 由正转负的价格位。现价在其上方≈正 gamma 环境，下方≈负 gamma 环境",
    "note": "GEX 用「做市商 long call / short put」的简化符号约定；OI 为日度数据、IV 为 Yahoo 延迟值——只作结构参考，不是精确敞口",
}


# ---------------------------------------------------------------- 纯函数（可离线测试）

def _norm_symbol(symbol: str) -> str:
    """NVDA.US -> NVDA；非美股抛错（yfinance 代码体系不同）。"""
    s = str(symbol).strip().upper()
    if s.endswith(".US"):
        return s[:-3]
    if "." in s:
        raise YfOptionsError(f"yf_options 只支持美股代码（*.US），收到 {symbol}")
    return s


def clean_chain(df) -> "pd.DataFrame":
    """把 yfinance 的 calls/puts DataFrame 清洗成统一列（保留原行，不丢 OI=0）。"""
    out = pd.DataFrame()
    if df is None or len(df) == 0:
        return out
    def _num(col):
        if col in df.columns:
            return pd.to_numeric(df[col], errors="coerce")
        return pd.Series([float("nan")] * len(df), index=df.index)
    out["strike"] = _num("strike")
    out["iv"] = _num("impliedVolatility")
    out["oi"] = _num("openInterest").fillna(0.0)
    out["volume"] = _num("volume").fillna(0.0)
    out["last"] = _num("lastPrice")
    out["bid"] = _num("bid")
    out["ask"] = _num("ask")
    return out.dropna(subset=["strike"]).sort_values("strike").reset_index(drop=True)


def _as_clean(df) -> "pd.DataFrame":
    """接受 yfinance 原始 DataFrame 或已清洗的（含 oi/iv 列）的，统一成清洗后的。"""
    if df is None:
        return pd.DataFrame(columns=["strike", "iv", "oi", "volume", "last", "bid", "ask"])
    if "oi" not in getattr(df, "columns", []) or "iv" not in getattr(df, "columns", []):
        return clean_chain(df)
    return df


def atm_strike(strikes, spot: float) -> float:
    """离现价最近的行权价。"""
    ks = np.asarray(list(strikes), dtype=float)
    ks = ks[np.isfinite(ks)]
    if len(ks) == 0:
        raise YfOptionsError("没有可用行权价")
    return float(ks[np.argmin(np.abs(ks - spot))])


def max_pain(calls: "pd.DataFrame", puts: "pd.DataFrame") -> tuple[float, float]:
    """Max Pain：使期权买方总价值（按 OI 加权）最小的行权价。返回 (行权价, 总价值)。

    对每个候选 K：call 买方价值 = Σ callOI·max(K−Kc,0)；put 买方价值 = Σ putOI·max(Kp−K,0)。
    """
    calls, puts = _as_clean(calls), _as_clean(puts)
    ck = calls["strike"].to_numpy(dtype=float) if len(calls) else np.array([])
    pk = puts["strike"].to_numpy(dtype=float) if len(puts) else np.array([])
    co = calls["oi"].to_numpy(dtype=float) if len(calls) else np.array([])
    po = puts["oi"].to_numpy(dtype=float) if len(puts) else np.array([])
    ks = np.unique(np.concatenate([ck, pk]))
    if len(ks) == 0:
        return float("nan"), float("nan")
    best_k, best_v = None, None
    for k in ks:
        v = float(np.sum(co * np.maximum(k - ck, 0.0)) + np.sum(po * np.maximum(pk - k, 0.0)))
        if best_v is None or v < best_v:
            best_k, best_v = float(k), v
    return best_k, best_v


def _gamma_rows(df: "pd.DataFrame", S: float, T: float, r: float) -> tuple[np.ndarray, np.ndarray]:
    """返回 (strike, gamma×OI×100×S²×0.01) —— 每 1% 波动的 dollar gamma 敞口。"""
    df = _as_clean(df)
    if len(df) == 0 or T <= 0:
        return np.array([]), np.array([])
    K = df["strike"].to_numpy(dtype=float)
    iv = df["iv"].to_numpy(dtype=float)
    oi = df["oi"].to_numpy(dtype=float)
    m = np.isfinite(iv) & (iv > 0.01) & (iv < 5.0) & (oi > 0) & (K > 0)
    if not m.any():
        return np.array([]), np.array([])
    K, iv, oi = K[m], iv[m], oi[m]
    srt = math.sqrt(T)
    d1 = (np.log(S / K) + (r + 0.5 * iv * iv) * T) / (iv * srt)
    phi = np.exp(-0.5 * d1 * d1) / math.sqrt(2.0 * math.pi)
    gamma = phi / (S * iv * srt)
    return K, gamma * oi * 100.0 * S * S * 0.01


def net_gex_at(S: float, calls: "pd.DataFrame", puts: "pd.DataFrame",
               T: float, r: float = 0.04) -> float:
    """某现货价下的净 GEX（美元 / 每 1% 波动）。

    符号约定：call 为正（做市商 long call → 正 gamma），put 为负（short put → 负 gamma）。
    """
    _, gc = _gamma_rows(calls, S, T, r)
    _, gp = _gamma_rows(puts, S, T, r)
    return float(gc.sum() - gp.sum())


def gamma_flip(spot: float, calls: "pd.DataFrame", puts: "pd.DataFrame",
               T: float, r: float = 0.04, span: float = 0.25, step: float = 0.005):
    """在 spot±span 范围内扫描净 GEX 的零交叉（插值），返回最靠近 spot 的翻转价。

    无零交叉返回 None。注：这是「按当前 OI/IV 固定、只变 S」的估算。
    """
    lo, hi = spot * (1 - span), spot * (1 + span)
    grid = np.arange(lo, hi + step * spot, step * spot)
    vals = [net_gex_at(float(s), calls, puts, T, r) for s in grid]
    crosses = []
    for i in range(1, len(grid)):
        a, b = vals[i - 1], vals[i]
        if a == 0 or (a < 0 < b) or (a > 0 > b):
            t = abs(a) / (abs(a) + abs(b)) if (abs(a) + abs(b)) else 0.0
            crosses.append(float(grid[i - 1] + t * (grid[i] - grid[i - 1])))
    if not crosses:
        return None
    return min(crosses, key=lambda x: abs(x - spot))


def analyze(calls: "pd.DataFrame", puts: "pd.DataFrame", spot: float,
            expiry: str, dte: int, r: float = 0.04) -> dict:
    """由清洗后的 calls/puts 计算全部结构性指标（不取数、可离线测试）。"""
    calls = clean_chain(calls) if "iv" not in getattr(calls, "columns", []) else calls
    puts = clean_chain(puts) if "iv" not in getattr(puts, "columns", []) else puts
    T = max(dte, 0.5) / 365.0

    all_strikes = np.unique(np.concatenate([calls["strike"].to_numpy(float),
                                            puts["strike"].to_numpy(float)])) if (len(calls) or len(puts)) else np.array([])
    k_atm = atm_strike(all_strikes, spot) if len(all_strikes) else float("nan")

    def _iv_at(df, k):
        row = df[np.isclose(df["strike"].to_numpy(float), k)]
        if not len(row):
            return float("nan")
        v = row["iv"].to_numpy(float)
        v = v[np.isfinite(v) & (v > 0)]
        return float(v.mean()) if len(v) else float("nan")

    atm_call_iv, atm_put_iv = _iv_at(calls, k_atm), _iv_at(puts, k_atm)
    iv_parts = [x for x in (atm_call_iv, atm_put_iv) if np.isfinite(x)]
    atm_iv = float(np.mean(iv_parts)) if iv_parts else float("nan")
    skew = (atm_put_iv - atm_call_iv) if (np.isfinite(atm_put_iv) and np.isfinite(atm_call_iv)) else float("nan")

    call_oi = float(calls["oi"].sum()) if len(calls) else 0.0
    put_oi = float(puts["oi"].sum()) if len(puts) else 0.0
    call_vol = float(calls["volume"].sum()) if len(calls) else 0.0
    put_vol = float(puts["volume"].sum()) if len(puts) else 0.0
    pcr_oi = round(put_oi / call_oi, 3) if call_oi > 0 else None
    pcr_vol = round(put_vol / call_vol, 3) if call_vol > 0 else None

    def _top(df, n=5):
        if not len(df):
            return []
        t = df.sort_values("oi", ascending=False).head(n)
        return [{"strike": float(x.strike), "oi": int(x.oi),
                 "iv_pct": round(float(x.iv) * 100, 1) if np.isfinite(x.iv) else None}
                for x in t.itertuples() if x.oi > 0]

    top_calls, top_puts = _top(calls), _top(puts)
    call_wall = {"strike": top_calls[0]["strike"], "oi": top_calls[0]["oi"]} if top_calls else None
    put_wall = {"strike": top_puts[0]["strike"], "oi": top_puts[0]["oi"]} if top_puts else None

    mp, mp_val = max_pain(calls, puts)
    ngex = net_gex_at(spot, calls, puts, T, r)
    gflip = gamma_flip(spot, calls, puts, T, r)
    # GEX 按行权价的贡献（前 5 名，用于看 gamma 墙）
    def _gex_by_strike(df, sign):
        K, g = _gamma_rows(df, spot, T, r)
        if len(K) == 0:
            return {}
        out: dict[float, float] = {}
        for k, v in zip(K, g):
            out[float(k)] = out.get(float(k), 0.0) + float(sign * v)
        return out
    gdf = {}
    for d in (_gex_by_strike(calls, 1.0), _gex_by_strike(puts, -1.0)):
        for k, v in d.items():
            gdf[k] = gdf.get(k, 0.0) + v
    top_gamma = sorted([{"strike": k, "gex_bn": round(v / 1e9, 3)} for k, v in gdf.items()],
                       key=lambda x: -abs(x["gex_bn"]))[:5]

    return {
        "expiry": expiry, "dte": int(dte), "spot": round(float(spot), 2),
        "n_strikes": int(len(all_strikes)),
        "atm_strike": round(float(k_atm), 2) if np.isfinite(k_atm) else None,
        "atm_iv": round(atm_iv * 100, 1) if np.isfinite(atm_iv) else None,
        "atm_iv_call": round(atm_call_iv * 100, 1) if np.isfinite(atm_call_iv) else None,
        "atm_iv_put": round(atm_put_iv * 100, 1) if np.isfinite(atm_put_iv) else None,
        "iv_skew_pts": round(skew * 100, 1) if np.isfinite(skew) else None,
        "call_oi": int(call_oi), "put_oi": int(put_oi),
        "pcr_oi": pcr_oi, "pcr_vol": pcr_vol,
        "call_wall": call_wall, "put_wall": put_wall,
        "top_call_oi": top_calls, "top_put_oi": top_puts,
        "max_pain": round(mp, 2) if np.isfinite(mp) else None,
        "max_pain_vs_spot_pct": round((mp / spot - 1) * 100, 1) if np.isfinite(mp) else None,
        "net_gex_usd_per_1pct": round(ngex, 1),
        "net_gex_bn": round(ngex / 1e9, 3),
        "gamma_flip": round(gflip, 2) if gflip is not None else None,
        "top_gamma_strikes": top_gamma,
        "reference": REFERENCE,
    }


# ---------------------------------------------------------------- 取数（yfinance）

def _yf():
    try:
        import yfinance as yf
    except ImportError as e:  # pragma: no cover
        raise YfOptionsError("未安装 yfinance：pip install yfinance") from e
    return yf


def list_expiries(symbol: str) -> list[str]:
    """可用到期日（升序，来自 Yahoo）。"""
    t = _yf().Ticker(_norm_symbol(symbol))
    try:
        exps = list(t.options or [])
    except Exception as e:  # noqa: BLE001
        raise YfOptionsError(f"获取到期日失败：{type(e).__name__}: {str(e)[:120]}") from e
    # 过滤已过期（Yahoo 偶尔还列着昨天到期的）
    today = date.today()
    return [e for e in exps if _dte(e, today) >= 0]


def _dte(expiry: str, today: date | None = None) -> int:
    d = datetime.strptime(expiry, "%Y-%m-%d").date()
    return (d - (today or date.today())).days


def _pick_expiry(expiries: list[str], expiry: str | None = None, dte_min: int = 1) -> str:
    if not expiries:
        raise YfOptionsError("没有可用到期日")
    if expiry:
        if expiry not in expiries:
            raise YfOptionsError(f"{expiry} 不在可用到期日中：{expiries[:8]}…")
        return expiry
    for e in expiries:
        if _dte(e) >= dte_min:
            return e
    return expiries[-1]


def _spot_of(t, symbol: str, override: float | None = None) -> float:
    if override is not None:
        return float(override)
    try:
        fi = t.fast_info
        px = fi["last_price"] if hasattr(fi, "__getitem__") else fi.last_price
        if px and px > 0:
            return float(px)
    except Exception:
        pass
    try:
        h = t.history(period="5d")
        if len(h):
            return float(h["Close"].iloc[-1])
    except Exception:
        pass
    raise YfOptionsError("取不到现价（fast_info / history 都失败），请用 spot= 传入")


def fetch(symbol: str, expiry: str | None = None, dte_min: int = 1,
          spot: float | None = None, r: float = 0.04) -> dict:
    """拉一条期权链并算结构指标（ATM IV / OI / 墙 / MaxPain / GEX 估算）。

    失败抛 YfOptionsError。返回 dict 含 reference（口径说明）。
    """
    yf = _yf()
    t = yf.Ticker(_norm_symbol(symbol))
    exps = list_expiries(symbol)
    exp = _pick_expiry(exps, expiry, dte_min)
    try:
        ch = t.option_chain(exp)
    except Exception as e:  # noqa: BLE001
        raise YfOptionsError(f"拉取 {exp} 期权链失败：{type(e).__name__}: {str(e)[:120]}") from e
    calls = clean_chain(getattr(ch, "calls", None))
    puts = clean_chain(getattr(ch, "puts", None))
    if not len(calls) and not len(puts):
        raise YfOptionsError(f"{exp} 期权链为空")
    px = _spot_of(t, symbol, spot)
    res = analyze(calls, puts, px, exp, _dte(exp), r)
    res.update({
        "symbol": str(symbol).upper(),
        "as_of": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "expiries": exps,
        "source": "yfinance（Yahoo Finance 非官方接口，约 15 分钟延迟；IV/OI 仅供参考）",
    })
    return res


# ---------------------------------------------------------------- 展示

def format_report(r: dict) -> str:
    L = [f"📊 {r.get('symbol', '')} 期权链 · 到期 {r.get('expiry')}（{r.get('dte')} 天）"
         f" ｜ 现价 {r.get('spot')} ｜ {r.get('as_of', '')}"]
    L.append(f"  行权价 {r.get('n_strikes')} 档 ｜ 平值 {r.get('atm_strike')} ｜ "
             f"ATM IV {r.get('atm_iv')}%（Call {r.get('atm_iv_call')} / Put {r.get('atm_iv_put')}）"
             f" ｜ Skew {r.get('iv_skew_pts')} pt")
    L.append(f"  OI：Call {r.get('call_oi', 0):,} / Put {r.get('put_oi', 0):,} ｜ "
             f"PCR(OI) {r.get('pcr_oi')} ｜ PCR(量) {r.get('pcr_vol')}")
    cw, pw = r.get("call_wall"), r.get("put_wall")
    L.append("  OI 墙："
             + (f"Call {cw['strike']}（OI {cw['oi']:,}）" if cw else "Call —")
             + " ｜ " + (f"Put {pw['strike']}（OI {pw['oi']:,}）" if pw else "Put —"))
    mp = r.get("max_pain")
    L.append(f"  Max Pain：{mp}（距现价 {r.get('max_pain_vs_spot_pct')}%）")
    L.append(f"  净 GEX ≈ {r.get('net_gex_bn')} bn$/1%（{('正 gamma 环境' if (r.get('net_gex_bn') or 0) > 0 else '负 gamma 环境')}，估算）"
             f" ｜ Gamma 翻转价：{r.get('gamma_flip')}")
    tg = r.get("top_gamma_strikes") or []
    if tg:
        L.append("  Gamma 贡献前 5 档：" + "、".join(f"{x['strike']}（{x['gex_bn']}bn）" for x in tg))
    L.append("  ⚠️ 边界：Yahoo 延迟 15 分钟、非官方接口；IV 对低流动性合约不可靠；"
             "GEX/MaxPain 为按 OI+BS 反推的估算（做市商 long call/short put 简化约定），非交易所公布值")
    return "\n".join(L)


def main() -> int:
    ap = argparse.ArgumentParser(description="期权链结构指标（Yahoo/yfinance，无 OPRA 时的替代）")
    ap.add_argument("--symbol", required=True, help="美股代码，如 NVDA.US")
    ap.add_argument("--expiry", default=None, help="到期日 YYYY-MM-DD（默认最近一个 dte>=1 的）")
    ap.add_argument("--dte-min", type=int, default=1, dest="dte_min", help="默认到期日的最小剩余天数（默认 1）")
    ap.add_argument("--spot", type=float, default=None, help="手动指定现价（可选）")
    ap.add_argument("--list", action="store_true", help="只列可用到期日")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    try:
        if a.list:
            exps = list_expiries(a.symbol)
            for e in exps:
                print(f"{e}  (dte {_dte(e)})")
            return 0
        r = fetch(a.symbol, expiry=a.expiry, dte_min=a.dte_min, spot=a.spot)
        if a.json:
            print(json.dumps(r, ensure_ascii=False, indent=2))
        else:
            print(format_report(r))
        return 0
    except YfOptionsError as e:
        print(f"❌ {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
