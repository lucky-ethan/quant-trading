"""技术指标库（pandas 实现，供各战法复用）

所有函数输入输出均为 pandas Series / DataFrame，索引为时间。
"""
from __future__ import annotations

import numpy as np
import pandas as pd


# ---------------------------------------------------------------- 均线

def sma(s: pd.Series, n: int) -> pd.Series:
    return s.rolling(n, min_periods=n).mean()


def ema(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(span=n, adjust=False).mean()


def wilder_rma(s: pd.Series, n: int) -> pd.Series:
    """Wilder 平滑：首值用前 n 期 SMA 作种，之后 rma = (prev*(n-1)+x)/n。"""
    x = s.astype(float).copy()
    out = pd.Series(np.nan, index=x.index, dtype=float)
    if len(x) < n:
        return out
    seed = x.iloc[:n].mean()
    out.iloc[n - 1] = seed
    prev = seed
    for i in range(n, len(x)):
        prev = (prev * (n - 1) + x.iloc[i]) / n
        out.iloc[i] = prev
    return out


# ---------------------------------------------------------------- 波动

def true_range(df: pd.DataFrame) -> pd.Series:
    h, l, c = df["high"], df["low"], df["close"]
    pc = c.shift(1)
    tr = pd.concat([h - l, (h - pc).abs(), (l - pc).abs()], axis=1).max(axis=1)
    tr.iloc[0] = h.iloc[0] - l.iloc[0]
    return tr


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    return wilder_rma(true_range(df), n)


def bollinger(s: pd.Series, n: int = 20, k: float = 2.0) -> pd.DataFrame:
    mid = sma(s, n)
    sd = s.rolling(n, min_periods=n).std(ddof=0)
    return pd.DataFrame({"mid": mid, "upper": mid + k * sd, "lower": mid - k * sd})


def donchian(df: pd.DataFrame, n: int = 20) -> pd.DataFrame:
    """唐奇安通道：上轨=过去 n 日最高（不含当日），下轨=过去 n 日最低。"""
    upper = df["high"].shift(1).rolling(n, min_periods=n).max()
    lower = df["low"].shift(1).rolling(n, min_periods=n).min()
    return pd.DataFrame({"upper": upper, "lower": lower})


# ---------------------------------------------------------------- 动量

def rsi(s: pd.Series, n: int = 14) -> pd.Series:
    d = s.diff()
    gain = d.clip(lower=0)
    loss = (-d).clip(lower=0)
    ag = wilder_rma(gain, n)
    al = wilder_rma(loss, n)
    rs = ag / al.replace(0, np.nan)
    out = 100 - 100 / (1 + rs)
    return out.fillna(100.0).where(al.notna(), np.nan)


def macd(s: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9) -> pd.DataFrame:
    dif = ema(s, fast) - ema(s, slow)
    dea = ema(dif, signal)
    hist = (dif - dea) * 2
    return pd.DataFrame({"dif": dif, "dea": dea, "hist": hist})


def efficiency_ratio(s: pd.Series, n: int = 10) -> pd.Series:
    """考夫曼效率系数 ER = 位移 / 路程，0~1。"""
    direction = (s - s.shift(n)).abs()
    volatility = s.diff().abs().rolling(n, min_periods=n).sum()
    return (direction / volatility.replace(0, np.nan)).clip(0, 1)


# ---------------------------------------------------------------- ADX

def adx(df: pd.DataFrame, n: int = 14) -> pd.DataFrame:
    """Wilder ADX。返回 adx / pdi / mdi / atr。前 2n 根为空。"""
    h, l, c = df["high"], df["low"], df["close"]
    up = h.diff()
    dn = -l.diff()

    pdm = pd.Series(np.where((up > dn) & (up > 0), up, 0.0), index=df.index)
    mdm = pd.Series(np.where((dn > up) & (dn > 0), dn, 0.0), index=df.index)
    pdm.iloc[0] = mdm.iloc[0] = 0.0

    tr_s = wilder_rma(true_range(df), n)
    pdm_s = wilder_rma(pdm, n)
    mdm_s = wilder_rma(mdm, n)

    pdi = 100 * pdm_s / tr_s.replace(0, np.nan)
    mdi = 100 * mdm_s / tr_s.replace(0, np.nan)
    tot = (pdi + mdi).replace(0, np.nan)
    dx = (100 * (pdi - mdi).abs() / tot).fillna(0.0)

    # 对 DX 再做一次 Wilder 平滑。
    # DX 首个有效值在 n-1；首个 ADX = 前 n 个 DX 的均值，落在 2n-2。
    adx_v = pd.Series(np.nan, index=df.index, dtype=float)
    start = n - 1
    if len(dx) >= 2 * n - 1:
        seed = dx.iloc[start:start + n].mean()
        adx_v.iloc[2 * n - 2] = seed
        prev = seed
        for i in range(2 * n - 1, len(dx)):
            prev = (prev * (n - 1) + dx.iloc[i]) / n
            adx_v.iloc[i] = prev

    return pd.DataFrame({"adx": adx_v, "pdi": pdi, "mdi": mdi, "atr": tr_s})


# ---------------------------------------------------------------- Hurst

def hurst(series: pd.Series, max_lag: int = 100) -> float:
    """R/S 分析估计赫斯特指数。

    H≈0.5 随机游走；H>0.5 趋势/持久；H<0.5 均值回归。
    样本不足返回 nan。
    """
    x = np.asarray(series.dropna(), dtype=float)
    if len(x) < 60:
        return float("nan")
    ret = np.diff(np.log(x))
    if len(ret) < 50:
        return float("nan")

    max_lag = min(max_lag, len(ret) // 2)
    lags, rs = [], []
    for lag in range(10, max_lag + 1):
        chunks = len(ret) // lag
        if chunks < 1:
            continue
        vals = []
        for i in range(chunks):
            seg = ret[i * lag:(i + 1) * lag]
            dev = np.cumsum(seg - seg.mean())
            r = dev.max() - dev.min()
            s = seg.std(ddof=1)
            if s > 0:
                vals.append(r / s)
        if vals:
            lags.append(lag)
            rs.append(np.mean(vals))
    if len(lags) < 5:
        return float("nan")
    slope = np.polyfit(np.log(lags), np.log(rs), 1)[0]
    return float(np.clip(slope, 0.0, 1.0))


# ---------------------------------------------------------------- 汇总

def enrich(df: pd.DataFrame) -> pd.DataFrame:
    """给 K 线追加常用指标列，便于各战法直接使用。"""
    out = df.copy()
    for n in (5, 10, 20, 50, 200):
        out[f"ma{n}"] = sma(out["close"], n)
    a = adx(out, 14)
    out["adx"], out["pdi"], out["mdi"], out["atr"] = a["adx"], a["pdi"], a["mdi"], a["atr"]
    out["rsi14"] = rsi(out["close"], 14)
    m = macd(out["close"])
    out["macd_dif"], out["macd_dea"], out["macd_hist"] = m["dif"], m["dea"], m["hist"]
    out["er10"] = efficiency_ratio(out["close"], 10)
    b = bollinger(out["close"], 20, 2)
    out["bb_mid"], out["bb_up"], out["bb_low"] = b["mid"], b["upper"], b["lower"]
    d = donchian(out, 20)
    out["dc_up20"], out["dc_low20"] = d["upper"], d["lower"]
    d10 = donchian(out, 10)
    out["dc_up10"], out["dc_low10"] = d10["upper"], d10["lower"]
    out["vol_ma20"] = sma(out["volume"], 20) if "volume" in out else np.nan
    return out
