#!/usr/bin/env python3
"""历史相似性分析（事件研究法）

核心问题：**历史上出现这个信号时，后来发生了什么？**

做法：
1. 在长历史里找出所有满足信号条件的时点
2. 统计每个时点之后 5/10/20/60 日的表现
3. 输出出现次数、胜率、平均收益、分布

回答的是概率问题，不是投资建议。

用法：
    python3 analogy.py --symbol NVDA.US --signal oversold_in_downtrend
    python3 analogy.py --symbol NVDA.US --signal all
    python3 analogy.py --symbol MU.US --expr "r250 > 1.5 and r60 < -0.15"
    python3 analogy.py --symbol NVDA.US --signal all --years 10 --json

⚠️ 五个必读警告见 references/analogy-method.md
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL_ROOT = HERE.parent
SIG_CFG = SKILL_ROOT / "config" / "signals.json"

# 复用 quant-core 的指标与数据
sys.path.insert(0, str(Path.home() / ".workbuddy" / "skills" / "quant-core" / "scripts"))
sys.path.insert(0, str(Path.home() / ".workbuddy" / "skills" / "quant-signals" / "scripts"))
sys.path.insert(0, str(Path.home() / ".workbuddy" / "skills" / "quant-workflow" / "scripts"))
try:
    import _bootstrap as _bs
    _bs.ensure_paths("workflow", Path.home() / ".workbuddy" / "skills" / "quant-workflow")
except Exception:
    pass

import numpy as np
import pandas as pd

import indicators as ind
from data_adapter import DataError, completed_bars, get_provider


def load_signals() -> dict:
    return json.loads(SIG_CFG.read_text(encoding="utf-8"))


def build_features(df: pd.DataFrame) -> pd.DataFrame:
    """准备 eval 可用的派生列"""
    e = ind.enrich(df).copy()
    c = e["close"]

    out = pd.DataFrame(index=e.index)
    out["close"] = c
    for col, src in (("adx", "adx"), ("rsi", "rsi14"),
                     ("ma20", "ma20"), ("ma50", "ma50"), ("atr", "atr")):
        out[col] = e[src]
    out["dev_ma20"] = c / e["ma20"] - 1
    out["dev_ma50"] = c / e["ma50"] - 1

    for n in (5, 20, 60, 250):
        out[f"r{n}"] = c / c.shift(n) - 1

    vol5 = e["volume"].rolling(5).mean()
    vol20 = e["volume"].rolling(20).mean()
    out["vol_ratio"] = vol5 / vol20
    return out


def find_hits(feat: pd.DataFrame, expr: str) -> pd.DatetimeIndex:
    """返回满足条件的日期索引"""
    mask = feat.eval(expr, engine="python")
    return feat.index[mask.fillna(False)]


def forward_stats(feat: pd.DataFrame, hits: pd.DatetimeIndex,
                  horizons: list[int], gap: int = 20) -> dict:
    """统计命中之后各窗口的表现。

    **关键：按「独立事件」统计，不按日计数。**

    连续多日满足同一条件（如连跌 12 天都超卖）在统计上只是 1 次事件，
    当成 12 个样本会严重高估可靠性。这里对每个事件只取首个命中日。
    """
    groups = dedupe_hits(hits, gap)
    entries = [g[0] for g in groups] if groups else []
    close = feat["close"]
    pos = {d: i for i, d in enumerate(feat.index)}
    res: dict = {"n": len(entries), "raw_hits": len(hits),
                 "events": len(entries), "horizons": {}}

    for h in horizons:
        rets, maes = [], []
        for d in entries:
            i = pos[d]
            if i + h >= len(close):
                continue
            entry, exit_ = close.iloc[i], close.iloc[i + h]
            r = exit_ / entry - 1
            # 期间最大不利波动（MAE）
            seg_low = close.iloc[i:i + h + 1].min()
            rets.append(r)
            maes.append(seg_low / entry - 1)

        if not rets:
            res["horizons"][h] = {"n": 0}
            continue

        a = np.array(rets)
        res["horizons"][h] = {
            "n": len(a),
            "win_rate": round(float((a > 0).mean()), 3),
            "mean": round(float(a.mean()), 4),
            "median": round(float(np.median(a)), 4),
            "best": round(float(a.max()), 4),
            "worst": round(float(a.min()), 4),
            "p25": round(float(np.percentile(a, 25)), 4),
            "p75": round(float(np.percentile(a, 75)), 4),
            "mean_mae": round(float(np.mean(maes)), 4) if maes else None,
        }
    return res


def load_group_symbols(group: str) -> list[str]:
    """从 quant-workflow 的 watchlist 读一组标的"""
    cfg = Path.home() / ".workbuddy/skills/quant-workflow/config/watchlist.json"
    if not cfg.exists():
        return []
    try:
        d = json.loads(cfg.read_text(encoding="utf-8"))
    except Exception:
        return []
    out = []
    for gname, g in (d.get("groups") or {}).items():
        if group != "all" and gname != group:
            continue
        out.extend((g.get("symbols") or {}).keys())
    return out


def pool_stats(symbols: list[str], spec: dict, horizons: list[int],
               years: int, gap: int = 20) -> dict:
    """跨标的多标的合并统计。

    关键处理：同一时期多个标的同时命中（如 2022-10 半导体全板块超卖）
    在统计上是**同一个宏观事件**，不能算 N 个独立样本。
    这里按命中日期跨标的去重：同一窗口内只取最早的那一次。

    局限：即便如此，同板块标的仍高度相关，样本独立性仍然打折。
    """
    p = get_provider()
    KLINE_CAP = 1000
    count = min(KLINE_CAP, max(300, years * 252))

    events: list[tuple[pd.Timestamp, str, float, float, float, float]] = []
    per_symbol = {}

    for sym in symbols:
        try:
            df = completed_bars(p.kline(sym, "day", count))
        except Exception:
            continue
        if len(df) < 300:
            continue
        feat = build_features(df)
        try:
            hits = find_hits(feat, spec["expr"])
        except Exception:
            continue
        groups = dedupe_hits(hits, gap)
        per_symbol[sym] = len(groups)

        close = feat["close"]
        pos = {d: i for i, d in enumerate(feat.index)}
        for g in groups:
            d = g[0]
            i = pos[d]
            rec = [d, sym]
            for h in horizons:
                if i + h < len(close):
                    rec.append(float(close.iloc[i + h] / close.iloc[i] - 1))
                else:
                    rec.append(None)
            rec.append(float(close.iloc[i:i + max(horizons) + 1].min() / close.iloc[i] - 1)
                       if i + 1 < len(close) else None)
            events.append(tuple(rec))

    # 跨标的按日期去重：同 gap 天内只保留最早一次
    events.sort(key=lambda x: x[0])
    kept = []
    for ev in events:
        if kept and (ev[0] - kept[-1][0]).days <= gap * 1.5:
            continue
        kept.append(ev)

    res = {"n": len(kept), "raw_events": len(events), "per_symbol": per_symbol,
           "horizons": {}}
    for hi, h in enumerate(horizons):
        vals = [ev[2 + hi] for ev in kept if ev[2 + hi] is not None]
        maes = [ev[2 + len(horizons)] for ev in kept
                if ev[2 + len(horizons)] is not None]
        if not vals:
            res["horizons"][h] = {"n": 0}
            continue
        a = np.array(vals)
        res["horizons"][h] = {
            "n": len(a),
            "win_rate": round(float((a > 0).mean()), 3),
            "mean": round(float(a.mean()), 4),
            "median": round(float(np.median(a)), 4),
            "best": round(float(a.max()), 4),
            "worst": round(float(a.min()), 4),
            "p25": round(float(np.percentile(a, 25)), 4),
            "p75": round(float(np.percentile(a, 75)), 4),
            "mean_mae": round(float(np.mean(maes)), 4) if maes else None,
        }
    return res


def dedupe_hits(hits: pd.DatetimeIndex, gap: int) -> list[pd.DatetimeIndex]:
    """把连续命中聚成「事件」——相隔 < gap 个交易日算同一次"""
    if len(hits) == 0:
        return []
    groups, cur = [], [hits[0]]
    for d in hits[1:]:
        # 用位置差近似
        if (d - cur[-1]).days <= gap * 1.5:
            cur.append(d)
        else:
            groups.append(cur)
            cur = [d]
    groups.append(cur)
    return groups


def pct(x, digits: int = 1) -> str:
    return f"{x * 100:+.{digits}f}%"


def render_one(sym: str, label: str, expr: str, why: str,
               st: dict, horizons: list[int], min_n: int) -> str:
    lines = [f"\n### {label}", f"> `{expr}`"]
    if why:
        lines.append(f"> 关注点：{why}")

    n = st["n"]
    if n < min_n:
        lines.append(f"\n⚠️ 全历史仅命中 **{n}** 次，低于 {min_n} 次门槛——"
                     f"**不足以形成结论**，仅供了解。")
        if n == 0:
            return "\n".join(lines)

    lines += ["", "| 窗口 | 样本 | 胜率 | 平均 | 中位 | 25分位 | 75分位 | 最好 | 最差 | 期间最大不利 |",
              "|---|---|---|---|---|---|---|---|---|---|"]
    for h in horizons:
        s = st["horizons"].get(h, {})
        if not s or s.get("n", 0) == 0:
            lines.append(f"| {h}日 | 0 | — | — | — | — | — | — | — | — |")
            continue
        mae = pct(s["mean_mae"]) if s.get("mean_mae") is not None else "—"
        lines.append(
            f"| {h}日 | {s['n']} | {s['win_rate']*100:.0f}% | {pct(s['mean'])} | "
            f"{pct(s['median'])} | {pct(s['p25'])} | {pct(s['p75'])} | "
            f"{pct(s['best'])} | {pct(s['worst'])} | {mae} |")

    # 一句话（概率语言）
    if n >= min_n:
        h20 = st["horizons"].get(20, {})
        if h20.get("n", 0) >= min_n:
            wr, mn = h20["win_rate"], h20["mean"]
            if wr >= 0.65 and mn > 0:
                tone = f"历史上偏向上涨（20日胜率 {wr*100:.0f}%，平均 {pct(mn)}）"
            elif wr <= 0.35 and mn < 0:
                tone = f"历史上偏向下跌（20日胜率 {wr*100:.0f}%，平均 {pct(mn)}）"
            else:
                tone = f"历史上无明确方向（20日胜率 {wr*100:.0f}%，平均 {pct(mn)}）"
            lines += ["", f"**观察**：{tone}。"]

    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description="历史相似性分析")
    ap.add_argument("--symbol", default=None, help="单个标的，如 NVDA.US")
    ap.add_argument("--group", default=None,
                    help="多标的合并：ai_semis / mega_tech / all（样本更多，但独立性打折）")
    ap.add_argument("--signal", default=None, help="config/signals.json 里的 key，或 all")
    ap.add_argument("--expr", default=None, help="自定义表达式（覆盖 --signal）")
    ap.add_argument("--years", type=int, default=4,
                    help="回看年数（默认 4；Longbridge 日线最多约 1000 根 ≈ 4 年）")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--with-current", action="store_true",
                    help="额外判断「当前是否命中」")
    a = ap.parse_args()

    cfg = load_signals()
    horizons = cfg.get("horizons", [5, 10, 20, 60])
    min_n = cfg.get("min_samples", 10)

    # ---------- 多标的合并模式 ----------
    if a.group:
        symbols = load_group_symbols(a.group)
        if not symbols:
            print(f"未找到分组 {a.group}", file=sys.stderr)
            return 2
        wanted: dict[str, dict] = {}
        if a.expr:
            wanted["custom"] = {"label": "自定义信号", "expr": a.expr, "why": ""}
        elif a.signal and a.signal != "all":
            wanted[a.signal] = cfg["signals"][a.signal]
        else:
            wanted = cfg["signals"]

        print(f"# 历史相似性分析 · 分组 {a.group}（{len(symbols)} 只合并）")
        print(f"\n> ⚠️ 跨标的合并：同板块高度相关，样本独立性打折；"
              f"同期的全板块命中已按日期去重。")
        print(f"> **这是概率统计，不是投资建议。**")

        for key, spec in wanted.items():
            st = pool_stats(symbols, spec, horizons, a.years)
            hit_cnt = sum(st["per_symbol"].values())
            print(f"\n### {spec.get('label', key)}")
            print(f"> `{spec['expr']}`")
            if spec.get("why"):
                print(f"> 关注点：{spec['why']}")
            print(f"\n各标的命中事件数："
                  f"{', '.join(f'{k} {v}' for k, v in st['per_symbol'].items())}")
            print(f"合并原始事件 {st['raw_events']} 个 → "
                  f"按日期去重后 **{st['n']}** 个独立事件")

            if st["n"] < min_n:
                print(f"\n⚠️ 独立事件仅 {st['n']} 个，低于 {min_n} 门槛——**不构成结论**")
            if st["n"] == 0:
                continue
            print("\n| 窗口 | 样本 | 胜率 | 平均 | 中位 | 25分位 | 75分位 | 最好 | 最差 | 期间最大不利 |")
            print("|---|---|---|---|---|---|---|---|---|---|")
            for h in horizons:
                x = st["horizons"].get(h, {})
                if not x or x.get("n", 0) == 0:
                    print(f"| {h}日 | 0 | — | — | — | — | — | — | — | — |")
                    continue
                mae = pct(x["mean_mae"]) if x.get("mean_mae") is not None else "—"
                print(f"| {h}日 | {x['n']} | {x['win_rate']*100:.0f}% | {pct(x['mean'])} | "
                      f"{pct(x['median'])} | {pct(x['p25'])} | {pct(x['p75'])} | "
                      f"{pct(x['best'])} | {pct(x['worst'])} | {mae} |")
            h20 = st["horizons"].get(20, {})
            if h20.get("n", 0) >= min_n:
                wr, mn = h20["win_rate"], h20["mean"]
                if wr >= 0.65 and mn > 0:
                    print(f"\n**观察**：历史上偏向上涨（20日胜率 {wr*100:.0f}%，平均 {pct(mn)}）")
                elif wr <= 0.35 and mn < 0:
                    print(f"\n**观察**：历史上偏向下跌（20日胜率 {wr*100:.0f}%，平均 {pct(mn)}）")
                else:
                    print(f"\n**观察**：历史上无明确方向（20日胜率 {wr*100:.0f}%，平均 {pct(mn)}）")

        print("\n" + "=" * 70)
        print("⚠️ 使用前必读：references/analogy-method.md 的五个陷阱")
        return 0

    if not a.symbol:
        print("必须给 --symbol 或 --group", file=sys.stderr)
        return 2

    p = get_provider()
    # Longbridge 日线单次上限约 1000 根（超出报 301607）
    KLINE_CAP = 1000
    count = min(KLINE_CAP, max(300, a.years * 252))
    try:
        df = completed_bars(p.kline(a.symbol, "day", count))
    except DataError as e:
        print(f"取数失败：{e}", file=sys.stderr)
        return 2

    if len(df) < 300:
        print(f"⚠️ {a.symbol} 仅 {len(df)} 根 K 线，历史太短", file=sys.stderr)

    feat = build_features(df)
    actual_years = round(len(feat) / 252, 1)

    # 组装要跑的信号
    wanted: dict[str, dict] = {}
    if a.expr:
        wanted["custom"] = {"label": "自定义信号", "expr": a.expr, "why": ""}
    elif a.signal and a.signal != "all":
        if a.signal not in cfg["signals"]:
            print(f"未知信号：{a.signal}。可选：{', '.join(cfg['signals'])}", file=sys.stderr)
            return 2
        wanted[a.signal] = cfg["signals"][a.signal]
    else:
        wanted = cfg["signals"]

    results = {}
    for key, spec in wanted.items():
        try:
            hits = find_hits(feat, spec["expr"])
        except Exception as e:
            print(f"信号 {key} 表达式有误：{e}", file=sys.stderr)
            continue
        st = forward_stats(feat, hits, horizons)
        groups = dedupe_hits(hits, 20)
        st["events"] = len(groups)
        st["last_hit"] = str(hits[-1].date()) if len(hits) else None
        results[key] = {"spec": spec, "stats": st}

    if a.json:
        print(json.dumps({"symbol": a.symbol, "years": actual_years,
                          "bars": len(feat), "results": results},
                         ensure_ascii=False, indent=2))
        return 0

    print(f"# 历史相似性分析 · {a.symbol}")
    print(f"\n> 数据：{len(feat)} 根日线（约 {actual_years} 年）｜ 前瞻窗口：{horizons} 日")
    if a.years > 4:
        print(f"> ⚠️ 请求 {a.years} 年，但受数据源限制最多约 4 年（1000 根）")
    print(f"> **这是概率统计，不是投资建议。**样本数、重叠、市况差异都会影响可靠性。")

    for key, r in results.items():
        spec, st = r["spec"], r["stats"]
        print(render_one(a.symbol, spec.get("label", key), spec["expr"],
                         spec.get("why", ""), st, horizons, min_n))
        print(f"\n全历史命中 {st['n']} 个交易日，聚为约 **{st['events']}** 次独立事件；"
              f"最近一次 {st['last_hit'] or '无'}。")

    # 当前状态
    if a.with_current and len(feat):
        print("\n## 当前是否命中")
        last = feat.iloc[-1]
        for key, r in results.items():
            try:
                hit = bool(feat.eval(r["spec"]["expr"], engine="python").iloc[-1])
            except Exception:
                continue
            mark = "✅ 命中" if hit else "—"
            print(f"  {mark}  {r['spec'].get('label', key)}")

    print("\n" + "=" * 70)
    print("⚠️ 使用前必读：references/analogy-method.md 的五个陷阱")
    print("   样本 <10 次、样本重叠、幸存者偏差、过拟合、状态依赖")
    return 0


if __name__ == "__main__":
    sys.exit(main())
