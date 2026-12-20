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


def atr_percent(df: pd.DataFrame, n: int = 14) -> pd.Series:
    """ATR 占股价百分比。短线看「一天正常能波动多少」，比绝对 ATR 可跨标的比较。"""
    return atr(df, n) / df["close"] * 100


def bb_percent_b(s: pd.Series, n: int = 20, k: float = 2.0) -> pd.Series:
    """布林带 %B：(价 − 下轨) / (上轨 − 下轨)。0 贴下轨，1 贴上轨，>1 突破上轨。"""
    b = bollinger(s, n, k)
    width = (b["upper"] - b["lower"]).replace(0, np.nan)
    return (s - b["lower"]) / width


def keltner(df: pd.DataFrame, n: int = 20, k: float = 2.0) -> pd.DataFrame:
    """肯特纳通道：EMA(n) ± k×ATR(n)。比布林带更抗单日剧烈波动。"""
    mid = ema(df["close"], n)
    a = atr(df, n)
    return pd.DataFrame({"mid": mid, "upper": mid + k * a, "lower": mid - k * a})


def supertrend(df: pd.DataFrame, n: int = 10, mult: float = 3.0) -> pd.DataFrame:
    """Supertrend：ATR 跟踪止损线，direction=1 多头 / −1 空头。"""
    h, l, c = df["high"].values, df["low"].values, df["close"].values
    a = atr(df, n).values
    upper = (h + l) / 2 + mult * a
    lower = (h + l) / 2 - mult * a
    st = np.full(len(df), np.nan)
    direction = np.full(len(df), np.nan)
    fu, fl = upper.copy(), lower.copy()
    for i in range(1, len(df)):
        if np.isnan(a[i]):
            continue
        fu[i] = min(upper[i], fu[i - 1]) if c[i - 1] <= fu[i - 1] else upper[i]
        fl[i] = max(lower[i], fl[i - 1]) if c[i - 1] >= fl[i - 1] else lower[i]
        if np.isnan(st[i - 1]):
            direction[i] = 1.0 if c[i] >= fu[i] else -1.0
            st[i] = fl[i] if direction[i] > 0 else fu[i]
        elif direction[i - 1] > 0:
            direction[i] = 1.0 if c[i] >= fl[i] else -1.0
            st[i] = fl[i] if direction[i] > 0 else fu[i]
        else:
            direction[i] = -1.0 if c[i] <= fu[i] else 1.0
            st[i] = fl[i] if direction[i] > 0 else fu[i]
    return pd.DataFrame({"st": st, "direction": direction}, index=df.index)


def stoch_rsi(s: pd.Series, n: int = 14, k: int = 3, d: int = 3) -> pd.DataFrame:
    """随机相对强弱（StochRSI）：RSI 在自身 n 日区间的位置，再平滑。0–1。"""
    r = rsi(s, n)
    lo = r.rolling(n, min_periods=n).min()
    hi = r.rolling(n, min_periods=n).max()
    raw = ((r - lo) / (hi - lo).replace(0, np.nan)).clip(0, 1)
    kk = raw.rolling(k, min_periods=1).mean()
    dd = kk.rolling(d, min_periods=1).mean()
    return pd.DataFrame({"k": kk, "d": dd})


def mfi(df: pd.DataFrame, n: int = 14) -> pd.Series:
    """资金流量指标 MFI（带成交量的 RSI）。0–100。"""
    tp = (df["high"] + df["low"] + df["close"]) / 3
    mf = tp * df["volume"]
    pos = mf.where(tp.diff() > 0, 0.0).rolling(n, min_periods=n).sum()
    neg = mf.where(tp.diff() < 0, 0.0).rolling(n, min_periods=n).sum()
    mr = pos / neg.replace(0, np.nan)
    return (100 - 100 / (1 + mr)).fillna(50.0)


def cmf(df: pd.DataFrame, n: int = 20) -> pd.Series:
    """蔡金额流（Chaikin Money Flow）：多空资金流强度，−1~1。"""
    rng = (df["high"] - df["low"]).replace(0, np.nan)
    mfv = ((df["close"] - df["low"]) - (df["high"] - df["close"])) / rng * df["volume"]
    return mfv.rolling(n, min_periods=n).sum() / df["volume"].rolling(n, min_periods=n).sum().replace(0, np.nan)


def obv(df: pd.DataFrame) -> pd.Series:
    """能量潮 OBV：涨日加量、跌日减量的累计值（只取方向，不看绝对值）。"""
    sign = np.sign(df["close"].diff()).fillna(0.0)
    return (sign * df["volume"]).cumsum()


def vwap(df: pd.DataFrame, n: int = 20) -> pd.Series:
    """滚动 VWAP（n 日均价按成交额加权）。0 表示当日缺数据。"""
    if "turnover" in df and pd.notna(df["turnover"]).any():
        pv = df["turnover"].rolling(n, min_periods=n).sum()
    else:
        pv = (df["close"] * df["volume"]).rolling(n, min_periods=n).sum()
    vol = df["volume"].rolling(n, min_periods=n).sum().replace(0, np.nan)
    return pv / vol


def vwap_dev(df: pd.DataFrame, n: int = 20) -> pd.Series:
    """收盘价相对 n 日 VWAP 的偏离百分比（短线回归/偏离判断）。"""
    v = vwap(df, n)
    return (df["close"] / v - 1) * 100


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


# ---------------------------------------------------------------- 方差比 / 缺口

def variance_ratio(close: pd.Series, q: int = 5) -> float:
    """方差比 VR(q) = Var(q 期收益) / (q × Var(1 期收益))。

    读法：VR>1 趋势延续（动量），VR<1 均值回归，=1 随机游走。
    之所以用它替代 Hurst 的 R/S 估计：R/S 在 250 点样本上系统性上偏
    （实测 H≤0.45 出现率 0%），等于恒定投趋势票；VR 有明确零假设、可解释。
    样本不足返回 nan。
    """
    x = np.asarray(close.dropna(), dtype=float)
    if len(x) < 60:
        return float("nan")
    r = np.diff(np.log(x))
    if len(r) <= q:
        return float("nan")
    rq = np.array([r[i:i + q].sum() for i in range(len(r) - q + 1)])
    v1 = r.var(ddof=1)
    vq = rq.var(ddof=1)
    if not np.isfinite(v1) or v1 <= 0:
        return float("nan")
    return float(vq / (q * v1))


def gap_stats(df: pd.DataFrame, lookback: int = 252, min_gap_pct: float = 0.5,
              fill_days: int = 3) -> dict:
    """隔夜跳空统计：跳空幅度、以及 N 日内是否回补（当日收盘前回到前收）。

    短线用途：判断「追跳空」的胜率，以及「等回补」的耐心。
    """
    d = df.tail(lookback + 1)
    if len(d) < 20:
        return {"n": 0}
    prev_close = d["close"].shift(1)
    gap_pct = (d["open"] / prev_close - 1) * 100
    res = {"n": int(len(d) - 1), "lookback": lookback, "fill_days": fill_days,
           "min_gap_pct": min_gap_pct, "mean_abs_gap_pct": round(float(gap_pct.abs().mean()), 2)}
    nxt_high = d["high"]
    nxt_low = d["low"]
    for label, sign in (("up", 1), ("down", -1)):
        mask = gap_pct > min_gap_pct if sign > 0 else gap_pct < -min_gap_pct
        idx = np.where(mask.values)[0]
        filled = 0
        for i in idx:
            if i + 1 >= len(d):
                continue
            w = d.iloc[i:i + fill_days]          # 含跳空当日
            if sign > 0:
                hit = (w["low"].values <= prev_close.values[i:i + fill_days]).any()
            else:
                hit = (w["high"].values >= prev_close.values[i:i + fill_days]).any()
            filled += int(hit)
        res[f"gap_{label}_n"] = int(len(idx))
        res[f"gap_{label}_fill_rate"] = round(filled / len(idx), 2) if len(idx) else None
    return res


def rsi2(s: pd.Series) -> pd.Series:
    """2 日 RSI（Connors 短线超跌反弹常用）。"""
    return rsi(s, 2)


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
    # —— 短线/波动类（2026-12-20 增补，均为向量化，不拖慢扫描）——
    out["rsi2"] = rsi2(out["close"])
    out["atr_pct"] = out["atr"] / out["close"] * 100
    out["bb_pctb"] = bb_percent_b(out["close"], 20, 2)
    sr = stoch_rsi(out["close"])
    out["stoch_k"], out["stoch_d"] = sr["k"], sr["d"]
    if "volume" in out and pd.notna(out["volume"]).any():
        out["mfi14"] = mfi(out, 14)
        out["cmf20"] = cmf(out, 20)
        out["vwap20"] = vwap(out, 20)
        out["vwap_dev20"] = vwap_dev(out, 20)
    return out
