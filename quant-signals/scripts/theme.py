"""主题动量与拥挤度

解决一个问题：行业排名粒度太细（轮胎橡胶、商业印刷都会排在前面），
捕捉不到「安全板块集体大涨」这种主题级共振。

做法：手工维护主题分组（config/themes.json），测三件事：
  1. 主题动量   —— 成分股 N 日涨幅的中位数（抗个别 outlier）
  2. 内部一致性 —— 有多少比例的成分股同向上涨（真共振还是个别带动）
  3. 主题拥挤度 —— 内部相关性 + 波动率突变 + 换手分位

**三个必须明白的限制：**

  ⚠️ 主题分组是主观的、手工维护的。Longbridge 没有主题分类接口。
  ⚠️ 无法回测。今天的分组是事后归因，用它回测昨天等于偷看答案。
  ⚠️ 只测量「现在热不热」，不预测「下一个是什么」。

用法：
    python3 theme.py --list                       # 列出所有主题当前热度
    python3 theme.py --theme cybersecurity        # 单个主题明细
    python3 theme.py --theme cybersecurity --symbol NVDA.US   # 看个股相对主题强弱
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_sys = sys
_sys.path.insert(0, str(Path(__file__).resolve().parent))
import _bootstrap as _bs  # noqa: E402
_bs.ensure_paths("signals", Path(__file__).resolve().parent.parent)

import statistics  # noqa: E402
from typing import Dict, List, Optional  # noqa: E402

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from data_adapter import DataError, completed_bars, get_provider  # noqa: E402

BASE = Path(__file__).resolve().parent.parent
CFG = BASE / "config" / "themes.json"

# 拥挤度阈值
CORR_CROWDED = 0.80
VOL_RATIO_CROWDED = 1.50
BREADTH_STRONG = 0.70        # ≥70% 成分股上涨 = 真共振


def load_themes() -> dict:
    if not CFG.exists():
        return {"themes": {}}
    try:
        return json.loads(CFG.read_text(encoding="utf-8"))
    except Exception:
        return {"themes": {}}


def _closes(symbol: str, bars: int = 120) -> Optional[pd.Series]:
    try:
        df = completed_bars(get_provider().kline(symbol, "day", bars))
        s = df["close"].copy()
        # 规范化为「日期」并去重：不同标的的原始 index 带时分秒/时区差异，
        # 直接合并会触发 "duplicate labels" 错误
        s.index = pd.to_datetime(s.index).normalize().tz_localize(None)
        s = s[~s.index.duplicated(keep="last")]
        return s.sort_index()
    except (DataError, Exception):
        return None


def _ret(closes: pd.Series, days: int) -> Optional[float]:
    if closes is None or len(closes) <= days:
        return None
    return float((closes.iloc[-1] / closes.iloc[-1 - days] - 1) * 100)


def theme_stats(key: str, days: int = 20) -> dict:
    """计算单个主题的动量与拥挤度。"""
    cfg = load_themes()
    t = (cfg.get("themes") or {}).get(key)
    if not t:
        return {"theme": key, "error": f"未找到主题 {key}"}

    rows: List[dict] = []
    series_map: Dict[str, pd.Series] = {}

    # 去重：配置里可能有重复代码（手工维护难免），不改配置只在这里兜住
    symbols = list(dict.fromkeys(t.get("symbols", [])))
    for sym in symbols:
        c = _closes(sym)
        if c is None or len(c) < days + 2:
            rows.append({"symbol": sym, "data_ok": False})
            continue
        series_map[sym] = c
        rows.append({
            "symbol": sym,
            "data_ok": True,
            "ret_1d": _ret(c, 1),
            "ret_5d": _ret(c, 5),
            "ret_20d": _ret(c, days),
            "close": float(c.iloc[-1]),
        })

    valid = [r for r in rows if r.get("data_ok") and r.get("ret_20d") is not None]
    if not valid:
        return {"theme": key, "name": t.get("name"), "error": "无有效成分股数据"}

    rets = [r["ret_20d"] for r in valid]
    median_ret = statistics.median(rets)
    breadth = sum(1 for x in rets if x > 0) / len(rets)

    # 内部相关性
    avg_corr = None
    if len(series_map) >= 3:
        df = pd.DataFrame(series_map).dropna().tail(60)
        if len(df) >= 20:
            corr = df.pct_change().dropna().corr()
            vals = [corr.iloc[i, j] for i in range(len(corr))
                    for j in range(i + 1, len(corr))]
            if vals:
                avg_corr = round(float(np.nanmean(vals)), 3)

    # 平均波动率突变
    ratios = []
    for sym, c in series_map.items():
        r = c.pct_change().dropna()
        if len(r) > 70:
            short, long = r.tail(10).std(), r.tail(60).std()
            if long and long > 0:
                ratios.append(float(short / long))
    avg_vol_ratio = round(float(np.mean(ratios)), 2) if ratios else None

    # 拥挤度判定
    flags = []
    if avg_corr is not None and avg_corr >= CORR_CROWDED:
        flags.append(f"内部相关性 {avg_corr}（>0.8）")
    if avg_vol_ratio is not None and avg_vol_ratio >= VOL_RATIO_CROWDED:
        flags.append(f"波动率突变 {avg_vol_ratio}（>1.5）")

    if len(flags) >= 2:
        crowd = "危险"
    elif len(flags) == 1:
        crowd = "拥挤"
    else:
        crowd = "正常"

    # 状态判定
    if median_ret > 10 and breadth >= BREADTH_STRONG:
        state = "强势共振"
    elif median_ret > 3:
        state = "温和上行"
    elif median_ret < -3 and breadth <= 0.3:
        state = "集体下跌"
    elif median_ret < 0:
        state = "偏弱"
    else:
        state = "横盘"

    # 排序
    valid_sorted = sorted(valid, key=lambda x: -(x["ret_20d"] or 0))
    return {
        "theme": key,
        "name": t.get("name", key),
        "note": t.get("note", ""),
        "count": len(valid_sorted),
        "missing": [r["symbol"] for r in rows if not r.get("data_ok")],
        "median_ret_20d": round(median_ret, 2),
        "median_ret_5d": round(statistics.median(
            [r["ret_5d"] for r in valid if r.get("ret_5d") is not None]), 2),
        "breadth_pct": round(breadth * 100, 1),
        "avg_corr": avg_corr,
        "avg_vol_ratio": avg_vol_ratio,
        "crowding": crowd,
        "crowding_flags": flags,
        "state": state,
        "leaders": [{"symbol": r["symbol"], "ret": round(r["ret_20d"], 2)}
                    for r in valid_sorted[:3]],
        "laggards": [{"symbol": r["symbol"], "ret": round(r["ret_20d"], 2)}
                     for r in valid_sorted[-3:]],
        "rows": valid_sorted,
    }


def all_themes(days: int = 20) -> dict:
    """所有主题按动量排序。"""
    cfg = load_themes()
    keys = list((cfg.get("themes") or {}).keys())
    out = []
    for k in keys:
        st = theme_stats(k, days)
        if "error" not in st:
            out.append(st)
    out.sort(key=lambda x: -x["median_ret_20d"])
    return {"as_of": pd.Timestamp.now().strftime("%Y-%m-%d %H:%M"),
            "days": days, "themes": out}


def relative_to_theme(symbol: str, theme: str, days: int = 20) -> dict:
    """个股相对主题的强弱。"""
    st = theme_stats(theme, days)
    if "error" in st:
        return st
    row = next((r for r in st["rows"] if r["symbol"] == symbol), None)
    if row is None:
        return {"error": f"{symbol} 不在主题 {theme} 的成分股中"}
    diff = row["ret_20d"] - st["median_ret_20d"]
    if diff > 3:
        verdict = "强于主题（领涨）"
    elif diff < -3:
        verdict = "弱于主题（滞涨/掉队）"
    else:
        verdict = "与主题同步"
    return {
        "symbol": symbol, "theme": theme, "theme_name": st["name"],
        "symbol_ret_20d": round(row["ret_20d"], 2),
        "theme_median_ret_20d": st["median_ret_20d"],
        "diff": round(diff, 2),
        "verdict": verdict,
        "theme_state": st["state"],
        "theme_crowding": st["crowding"],
    }


# ---------------------------------------------------------------- 输出

def render_all(r: dict) -> str:
    lines = [f"# 主题热度 · {r['as_of']}（{r['days']} 日）", "",
             "| 主题 | 20日中位% | 5日% | 广度 | 相关性 | 波动突变 | 状态 | 拥挤 |",
             "|---|---|---|---|---|---|---|---|"]
    for t in r["themes"]:
        corr = t["avg_corr"] if t["avg_corr"] is not None else "—"
        vr = t["avg_vol_ratio"] if t["avg_vol_ratio"] is not None else "—"
        lines.append(
            f"| {t['name']} | {t['median_ret_20d']:+.2f} | {t['median_ret_5d']:+.2f} | "
            f"{t['breadth_pct']:.0f}% | {corr} | {vr} | {t['state']} | {t['crowding']} |")
    lines += ["",
              "**广度** = 成分股中 20 日上涨的比例。≥70% 说明是整体共振，不是个别带动。",
              "**相关性** = 成分股间平均相关系数，>0.8 说明情绪驱动、个股分化消失。",
              "**波动突变** = 短期(10日)/长期(60日)波动率，>1.5 说明环境正在剧变。",
              "",
              "> ⚠️ 主题分组为手工维护，**无法回测**。本表只测量「现在热不热」，不预测下一个热点。"]
    return "\n".join(lines)


def render_one(r: dict) -> str:
    if "error" in r:
        return f"⚠️ {r.get('theme')}：{r['error']}"

    lines = [f"## {r['name']}", ""]
    if r.get("note"):
        lines.append(f"> {r['note']}")
        lines.append("")
    lines += [
        f"- 20 日涨幅中位：**{r['median_ret_20d']:+.2f}%**（{r['count']} 只成分股）",
        f"- 5 日涨幅中位：{r['median_ret_5d']:+.2f}%",
        f"- 广度：{r['breadth_pct']:.0f}% 成分股上涨",
        f"- 状态：**{r['state']}**｜拥挤度：**{r['crowding']}**",
    ]
    if r["crowding_flags"]:
        lines.append(f"- 拥挤信号：{'、'.join(r['crowding_flags'])}")
    if r["missing"]:
        lines.append(f"- 数据缺失：{', '.join(r['missing'][:5])}")

    lines += ["", "**成分股表现（20 日）**", "",
              "| 代码 | 现价 | 1日% | 5日% | 20日% |", "|---|---|---|---|---|"]
    for row in r["rows"]:
        lines.append(
            f"| {row['symbol']} | {row['close']:.2f} | {row['ret_1d']:+.2f} | "
            f"{row['ret_5d']:+.2f} | {row['ret_20d']:+.2f} |")

    _fmt = lambda x: f"{x['symbol']}({x['ret']:+.1f}%)"  # noqa: E731 – 3.11 兼容：避免 3.12+ 的 f-string 嵌套同引号
    lines += ["", f"**领涨**：{', '.join(_fmt(x) for x in r['leaders'])}"]
    lines += [f"**掉队**：{', '.join(_fmt(x) for x in r['laggards'])}"]
    lines += ["", "> ⚠️ 分组手工维护、无法回测。仅供参考，不构成投资建议。"]
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", action="store_true", help="列出所有主题热度")
    ap.add_argument("--theme", help="单个主题明细")
    ap.add_argument("--symbol", help="与 --theme 配合：看个股相对主题强弱")
    ap.add_argument("--days", type=int, default=20)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    if args.theme and args.symbol:
        r = relative_to_theme(args.symbol, args.theme, args.days)
        if args.json:
            print(json.dumps(r, ensure_ascii=False, indent=2))
        elif "error" in r:
            print(f"⚠️ {r['error']}")
        else:
            print(f"## {r['symbol']} 相对 {r['theme_name']}")
            print(f"- 个股 20 日：{r['symbol_ret_20d']:+.2f}%")
            print(f"- 主题中位：{r['theme_median_ret_20d']:+.2f}%")
            print(f"- 差值：**{r['diff']:+.2f}pp** → **{r['verdict']}**")
            print(f"- 主题状态：{r['theme_state']}｜拥挤度：{r['theme_crowding']}")
        return

    if args.theme:
        r = theme_stats(args.theme, args.days)
        print(json.dumps(r, ensure_ascii=False, indent=2) if args.json else render_one(r))
        return

    r = all_themes(args.days)
    print(json.dumps(r, ensure_ascii=False, indent=2) if args.json else render_all(r))


if __name__ == "__main__":
    main()
