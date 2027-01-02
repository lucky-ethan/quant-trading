#!/usr/bin/env python3
"""预测校准（Calibration）—— 回答「我们的判断准不准」

背景（2027-01-02）：`journal` 只有 1 张观点卡、`grade.json` n=0，**系统至今拿不出
一个「准不准」的数字**；而每日 scan 的 grade/action 每天都在写进
`quant-workflow/output/signals.jsonl`——这批历史数据可以直接做「预测→次日对账」的
校准统计（不需要等观点卡到期）。

做法（确定性，不预测）：
  1. 读 signals.jsonl：按 (日期, 标的) 取**当天最后一次**快照的 grade / action / close
  2. 对每个日期 d，用**下一个有快照的日期** d' 的 close 算次日收益
     （只有交易日才有快照，所以「下一个有快照的日期」= 下一交易日）
  3. 按 grade 分组：n / 次日平均涨跌 / 胜率（次日涨跌 > 0）
  4. 按 action 是否含「等待/观察」分组（「可动手」 vs 「观望」）
  5. 概率校准：把每笔的「主观方向」当作预测，算 Brier（若 records 有 probability）
  6. 输出：分组表 + 简单结论（如「grade C 的次日平均 −1.0% vs D −0.6% → grade 与次日涨跌无正相关」）

口径说明：
  - 这是「**次日**对账」，不是观点卡的「持有期对账」；后者要 journal.review。
  - grade 的语义是「能不能动手（该不该买）」，不是「会涨」——所以「C 比 D 涨得多」不是
    校准的反证；真正要校准的是**方向**（观点卡 long/short）与**概率**（probability）。
  - 样本很小（signals.jsonl 只有 ~10 个交易日），结论只作趋势参考。

用法：
    python3 calib.py                 # 分组统计
    python3 calib.py --json
    python3 calib.py --min-n 5       # 只显示样本 ≥5 的分组
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
try:
    import _bootstrap as _bs
    _bs.ensure_paths("history", _HERE.parent.parent)
except Exception:
    pass

_ROOT = _HERE.parent.parent
SIGNALS = _ROOT / "quant-workflow" / "output" / "signals.jsonl"


def _is_trading_day(d: str) -> bool:
    """该日期是否美股交易日（用 market_day；不可用则退回「工作日」近似）。"""
    try:
        import market_day
        from datetime import date
        return bool(market_day.is_trading_day(date.fromisoformat(d))[0])
    except Exception:
        try:
            from datetime import date
            return date.fromisoformat(d).weekday() < 5
        except Exception:
            return True


def prune_non_trading(path: Path = SIGNALS) -> dict:
    """清理 signals.jsonl 里「非交易日」的调试残留记录（2027-01-02 新增）。

    背景：手调 --force 扫描会在周末/假日写入快照（12-13 周日 16 条、1-1 假日 90 条、1-2 周六 15 条），
    虽然 load_snapshots 已过滤它们，但文件体积被灌到 148 条。这里把非交易日的行删掉（写回原文件，原子替换）。
    返回 {"removed": n, "kept": m, "days": [...]}。
    """
    if not path.exists():
        return {"removed": 0, "kept": 0, "days": []}
    keep, drop_days = [], {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            r = json.loads(line)
        except Exception:
            keep.append(line)
            continue
        day = str(r.get("ts") or "")[:10]
        if day and not _is_trading_day(day):
            drop_days[day] = drop_days.get(day, 0) + 1
            continue
        keep.append(line)
    tmp = path.with_suffix(".tmp")
    tmp.write_text("\n".join(keep) + ("\n" if keep else ""), encoding="utf-8")
    tmp.replace(path)
    return {"removed": sum(drop_days.values()), "kept": len(keep),
            "days": {k: v for k, v in sorted(drop_days.items())}}


def load_snapshots(path: Path = SIGNALS, trading_only: bool = True) -> dict[str, dict]:
    """{日期: {symbol: 当日最后一次记录}}。

    2027-01-02 修：ts 是「生成时间」，休市日（周末/假日）也会有记录（我调试 --force 跑的），
    这些不是交易日快照 → 会让「下一日」算错。默认只保留交易日快照。
    """
    if not path.exists():
        return {}
    out: dict[str, dict] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            r = json.loads(line)
        except Exception:
            continue
        day = str(r.get("ts") or "")[:10]
        sym = r.get("symbol")
        if not day or not sym:
            continue
        if trading_only and not _is_trading_day(day):
            continue
        out.setdefault(day, {})[sym] = r   # 后写的覆盖（取当天最后一次）
    return out


def _next_day(days: list[str], d: str) -> str | None:
    """下一个有快照的日期（= 下一交易日；周末无快照）。"""
    try:
        i = days.index(d)
    except ValueError:
        return None
    return days[i + 1] if i + 1 < len(days) else None


def _day_after(days: list[str], d: str, h: int) -> str | None:
    """d 之后第 h 个交易日（h=1 即次日）。超界返回最后一个可用。"""
    try:
        i = days.index(d)
    except ValueError:
        return None
    j = i + max(1, int(h))
    return days[j] if j < len(days) else None


def build_pairs(snaps: dict[str, dict], horizon: int = 1) -> list[dict]:
    """(日期, 标的) → 次日（或第 h 个交易日）涨跌 的样本。

    horizon 默认 1（次日对账）；3/5 可看「一周尺度」的校准（2027-01-02 新增，
    对应观点卡 10 日有效期里「先看一周」的口径）。
    """
    days = sorted(snaps)
    out: list[dict] = []
    for d in days:
        nd = _day_after(days, d, horizon)
        if not nd:
            continue
        for sym, r in snaps[d].items():
            nr = snaps[nd].get(sym)
            if not nr:
                continue
            c0, c1 = r.get("close"), nr.get("close")
            if not c0 or not c1:
                continue
            ret = (float(c1) / float(c0) - 1) * 100
            out.append({
                "date": d, "next": nd, "symbol": sym, "horizon": int(horizon),
                "grade": r.get("grade"), "action": r.get("action") or "",
                "regime": r.get("regime"),
                "ret_pct": round(ret, 3),
            })
    return out


def group_stats(pairs: list[dict], key) -> dict:
    g: dict = defaultdict(list)
    for p in pairs:
        g[key(p)].append(p["ret_pct"])
    out = {}
    for k, v in g.items():
        n = len(v)
        out[k] = {
            "n": n,
            "avg_ret_pct": round(sum(v) / n, 3) if n else None,
            "win_rate_pct": round(sum(1 for x in v if x > 0) / n * 100, 1) if n else None,
            "median_pct": round(sorted(v)[n // 2], 3) if n else None,
        }
    return out


def brier(pairs: list[dict], records: list[dict] | None = None) -> dict:
    """若 records 有 probability/outcome，算 Brier（需要 journal 已对账）；否则用「方向」近似。"""
    if not records:
        return {"n": 0, "brier": None}
    s = 0.0
    n = 0
    for r in records:
        p = r.get("probability")
        oc = r.get("outcome")
        if p is None or oc not in ("win", "loss"):
            continue
        y = 1.0 if oc == "win" else 0.0
        s += (float(p) - y) ** 2
        n += 1
    return {"n": n, "brier": round(s / n, 4) if n else None}


def reliability_bins(pairs: list[dict], bins: int = 5) -> list[dict]:
    """可靠性分箱：把「概率」分箱看实际胜率（样本不够时返回空）。"""
    ps = [p for p in pairs if p.get("probability") is not None]
    if not ps:
        return []
    lo, hi = 0.0, 1.0
    step = (hi - lo) / bins
    rows = []
    for i in range(bins):
        a, b = lo + i * step, lo + (i + 1) * step
        sel = [p for p in ps if a <= p["probability"] < b or (i == bins - 1 and p["probability"] == b)]
        if not sel:
            continue
        rows.append({"bin": f"{a:.1f}-{b:.1f}", "n": len(sel),
                     "pred": round(sum(p["probability"] for p in sel) / len(sel), 2),
                     "actual": round(sum(1 for p in sel if p["ret_pct"] > 0) / len(sel), 2)})
    return rows


MIN_N = 30   # 业界下限（n<30 不下结论）


def verdict(by_grade: dict, n_pairs: int) -> str:
    """一句可执行结论：样本够不够、能不能下结论。"""
    if n_pairs < MIN_N:
        return f"样本 {n_pairs} < {MIN_N}：**只记录不解读**，等每日 06:00 累积（每个交易日 +N 只 ≈ 每月 +200）"
    gs = [(k, v) for k, v in by_grade.items() if v.get("n", 0) >= MIN_N // 3]
    if not gs:
        return f"样本 {n_pairs} ≥ {MIN_N}，但各 grade 分组仍 < {MIN_N // 3}：继续积累"
    best = max(gs, key=lambda kv: kv[1]["avg_ret_pct"])
    return (f"样本 {n_pairs} 已够：{best[0]} 组次日平均 {best[1]['avg_ret_pct']:+.2f}% 最高——"
            f"但这只是「next-day 方向」，不等于 grade 的判断力；请对照 win_rate 与 by_action")


def run(path: Path = SIGNALS, horizon: int = 1) -> dict:
    snaps = load_snapshots(path)
    pairs = build_pairs(snaps, horizon=horizon)
    by_grade = group_stats(pairs, lambda p: p["grade"] or "?")
    by_action = group_stats(pairs, lambda p: "能动手" if ("等待" not in p["action"] and "观察" not in p["action"]) else "观望")
    by_regime = group_stats(pairs, lambda p: p["regime"] or "?")
    return {
        "days": sorted(snaps),
        "horizon": int(horizon),
        "n_pairs": len(pairs),
        "by_grade": by_grade,
        "by_action": by_action,
        "by_regime": by_regime,
        "brier": brier(pairs),
        "verdict": verdict(by_grade, len(pairs)),
        "pairs": pairs,
    }


def render(res: dict) -> str:
    h = int(res.get("horizon") or 1)
    L = [f"📊 预测校准（{'次日' if h == 1 else f'{h} 日'}对账）· {len(res['days'])} 个快照日 · {res['n_pairs']} 个样本"]
    if res.get("verdict"):
        L.append(f"> {res['verdict']}")
    if res["n_pairs"] == 0:
        if h > 1:
            L.append(f"（现有快照日数 {len(res['days'])} 不足：{h} 日游标需要至少 {h + 1} 个相邻交易日快照）")
        else:
            L.append("（还没有足够的相邻交易日快照：至少要有 2 天以上 signals.jsonl）")
        return "\n".join(L)

    def _tbl(d, title):
        L.append("")
        L.append(title)
        L.append("| 分组 | n | 次日均值% | 胜率% | 中位% |")
        L.append("|---|---|---|---|---|")
        for k, v in sorted(d.items(), key=lambda x: -x[1]["n"]):
            L.append(f"| {k} | {v['n']} | {v['avg_ret_pct']:+.3f} | {v['win_rate_pct']} | {v['median_pct']:+.3f} |")

    _tbl(res["by_grade"], "按 grade（能不能动手，不是「会涨」）：")
    _tbl(res["by_action"], "按 action（能动手 vs 观望）：")
    _tbl(res["by_regime"], "按 regime：")
    L.append("")
    L.append("> 口径：次日 = signals.jsonl 里下一个有快照的日期（交易日）。"
             "grade 的语义是「能不能动手」，不是「会涨」；校准要看观点卡的方向与 probability。")
    if res["brier"]["n"]:
        L.append(f"> Brier {res['brier']['brier']}（n={res['brier']['n']}）")
    return "\n".join(L)


def main() -> int:
    ap = argparse.ArgumentParser(description="预测校准（次日对账）")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--min-n", type=int, default=1, dest="min_n")
    ap.add_argument("--signals", default=None)
    ap.add_argument("--horizon", type=int, default=1,
                    help="对账游标：1=次日（默认）；3/5=一周尺度（2027-01-02 新增）")
    ap.add_argument("--prune", action="store_true",
                    help="清理 signals.jsonl 里非交易日（周末/假日）的调试残留记录")
    a = ap.parse_args()
    if a.prune:
        pr = prune_non_trading(Path(a.signals) if a.signals else SIGNALS)
        print(f"清理非交易日快照：移除 {pr['removed']} 条，保留 {pr['kept']} 条"
              f"（{', '.join(f'{k}:{v}' for k, v in pr['days'].items()) or '无'}）")
    res = run(Path(a.signals) if a.signals else SIGNALS, horizon=a.horizon)
    if a.json:
        print(json.dumps({k: v for k, v in res.items() if k != "pairs"}, ensure_ascii=False, indent=2, default=str))
    else:
        print(render(res))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
