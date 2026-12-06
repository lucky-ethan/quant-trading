"""战法 2：截面动量轮动（含绝对动量过滤 + 拥挤度降级）"""
from __future__ import annotations

import numpy as np
import pandas as pd


def rank_momentum(panel: pd.DataFrame, lookback: int = 20,
                  ma_filter: int = 200) -> pd.DataFrame:
    """对收盘价面板做截面动量排名。

    panel: 行=日期，列=代码
    返回：按动量分数降序的 DataFrame（score, above_ma, eligible）
    """
    panel = panel.dropna(how="all")
    if len(panel) < lookback + 1:
        return pd.DataFrame()

    score = panel.iloc[-1] / panel.iloc[-1 - lookback] - 1
    ma = panel.tail(ma_filter).mean() if len(panel) >= ma_filter else panel.mean()
    above = panel.iloc[-1] > ma

    out = pd.DataFrame({
        "score": score * 100,
        "above_ma": above,
    }).sort_values("score", ascending=False)
    out["eligible"] = out["above_ma"]
    out["rank"] = np.arange(1, len(out) + 1)
    return out


def pick_top(panel: pd.DataFrame, top_n: int = 3, lookback: int = 20,
             ma_filter: int = 200, crowd: pd.Series | None = None,
             crowd_limit: float = 0.40) -> dict:
    """选出前 top_n，拥挤度超限则降级到次强。"""
    r = rank_momentum(panel, lookback, ma_filter)
    if r.empty:
        return {"picks": [], "ranking": r}

    picks = []
    for sym in r.index:
        if not r.loc[sym, "eligible"]:
            continue
        if crowd is not None and sym in crowd.index and crowd[sym] > crowd_limit:
            continue
        picks.append(sym)
        if len(picks) >= top_n:
            break

    return {
        "picks": picks,
        "ranking": r.head(15),
        "lookback": lookback,
        "note": "仅选价格在 MA%d 上方的标的；拥挤度 >%.0f%% 自动跳过" % (ma_filter, crowd_limit * 100),
    }


def dual_momentum(panel: pd.DataFrame, lookback: int = 20,
                  ma_filter: int = 200) -> dict:
    """双动量：相对动量排名 + 绝对动量过滤（空仓开关）。

    若最强标的自身也在 MA200 下方 → 整体空仓（避免熊市里硬做多）。
    """
    r = rank_momentum(panel, lookback, ma_filter)
    if r.empty:
        return {"hold": False, "reason": "数据不足"}
    top = r.index[0]
    if not bool(r.loc[top, "eligible"]):
        return {"hold": False, "reason": f"最强标的 {top} 也在 MA{ma_filter} 下方，空仓", "top": top}
    return {"hold": True, "top": top, "score": float(r.loc[top, "score"]), "reason": "相对+绝对动量均通过"}


def crowding(turnover_panel: pd.DataFrame) -> pd.Series:
    """拥挤度 = 各标的成交额 / 全市场合计。"""
    last = turnover_panel.iloc[-1]
    total = last.sum()
    return (last / total) if total else last * 0
