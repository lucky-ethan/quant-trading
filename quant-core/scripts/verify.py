"""数据校验与防投毒层

三类威胁：
  A. 数据错误   —— 接口脏数据、插针、停牌未剔除、涨跌停越界
  B. 恶意操纵   —— 假新闻、假信号、目标价虚高
  C. AI 被诱导  —— 输入里夹带隐含指令（这一层靠文档规则，见 references/input-guardrails.md）

本模块处理 A 和 B：
  sanity_check()       K 线体检：OHLC 合法性、跳变、断档、涨跌停越界、零成交量
  cross_validate()     三方比对：kline 收盘 vs quote 现价 vs calc-index
  news_trust()         新闻来源可信度分级 + 多源印证
  target_price_check() signals 目标价 vs institution-rating 偏差

设计原则：
  「单一来源的信息只能作为提示，不能作为交易依据。」
  可疑数据 → 标记而非静默修正。宁可少用一个数据点，不可用一个假数据点。

用法：
    python3 verify.py --symbol NVDA.US
    python3 verify.py --symbol 600519.SH --days 60
    from verify import sanity_check, cross_validate
"""
from __future__ import annotations

import argparse
import json
import re
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from data_adapter import DataError, completed_bars, get_provider

BASE = Path(__file__).resolve().parent.parent

# ---------------------------------------------------------------- 阈值

MAX_DAILY_JUMP = 0.40        # 单日涨跌超过 40% 视为可疑（美股无涨跌停）
MAX_ATR_JUMP = 6.0           # 单日变动超过 6 倍 ATR 视为疑似插针
MAX_MISSING_RATIO = 0.15     # 缺失交易日超过 15% 报警
PRICE_TOLERANCE = 0.02       # 跨源价格比对容差 2%
TARGET_DEVIATION = 0.50      # 目标价偏离机构一致预期 50% 以上视为异常

# 新闻来源分级（域名/媒体名 → 等级）
SOURCE_TIERS = {
    1: ["reuters", "bloomberg", "wsj", "wall street journal", "cnbc",
        "financial times", "nikkei", "associated press", "ap news",
        "barron", "the information"],
    2: ["benzinga", "marketwatch", "seekingalpha", "seeking alpha",
        "yahoo finance", "investopedia", "business insider", "fortune",
        "barrons", "morningstar", "zacks"],
    3: ["motley fool", "fool.com", "investorplace", "insider monkey",
        "thestreet", "24/7 wall st", "barchart", "simply wall st"],
    4: ["twitter", "x.com", "reddit", "stocktwits", "seekingalpha blog",
        "medium", "substack", "youtube", "tiktok"],
}


def source_tier(text: str) -> int:
    """从新闻标题/来源字段推断可信度等级。未识别默认 3（需验证）。"""
    low = (text or "").lower()
    for tier in (1, 2, 3, 4):
        for key in SOURCE_TIERS[tier]:
            if key in low:
                return tier
    return 3


# ---------------------------------------------------------------- A. K线体检

def sanity_check(df: pd.DataFrame, symbol: str = "",
                 check_fresh: bool = False) -> dict:
    """检查 K 线数据的合理性。返回问题清单，不修改数据。"""
    issues: list[dict] = []
    if df is None or df.empty:
        return {"symbol": symbol, "ok": False,
                "issues": [{"type": "empty", "msg": "数据为空"}], "score": 0}

    d = df.copy()
    need = {"open", "high", "low", "close"}
    if not need.issubset(d.columns):
        return {"symbol": symbol, "ok": False,
                "issues": [{"type": "schema", "msg": f"缺列：{need - set(d.columns)}"}],
                "score": 0}

    # 1) OHLC 合法性：high 应 >= max(open,close)，low 应 <= min(open,close)
    bad_ohlc = d[(d["high"] < d[["open", "close"]].max(axis=1) - 1e-6)
                 | (d["low"] > d[["open", "close"]].min(axis=1) + 1e-6)]
    if len(bad_ohlc):
        issues.append({
            "type": "bad_ohlc",
            "msg": f"{len(bad_ohlc)} 根 K 线 OHLC 关系不合法",
            "samples": [str(x.date()) for x in bad_ohlc.index[-3:]],
            "severity": "high",
        })

    # 2) 非正价格
    nonpos = d[(d[["open", "high", "low", "close"]] <= 0).any(axis=1)]
    if len(nonpos):
        issues.append({"type": "non_positive",
                       "msg": f"{len(nonpos)} 根价格 <= 0", "severity": "high"})

    # 3) 单日跳变
    ret = d["close"].pct_change()
    jumps = ret[ret.abs() > MAX_DAILY_JUMP]
    if len(jumps):
        issues.append({
            "type": "jump",
            "msg": f"{len(jumps)} 次单日涨跌超过 {MAX_DAILY_JUMP:.0%}",
            "samples": [f"{x.date()} {ret.loc[x]:+.1%}" for x in jumps.index[-3:]],
            "severity": "medium",
        })

    # 4) 疑似插针：单日振幅远超近期 ATR
    if "volume" in d.columns and len(d) > 30:
        tr = pd.concat([
            d["high"] - d["low"],
            (d["high"] - d["close"].shift()).abs(),
            (d["low"] - d["close"].shift()).abs(),
        ], axis=1).max(axis=1)
        atr = tr.rolling(20).mean()
        spike = d[(tr > atr * MAX_ATR_JUMP) & (atr > 0)]
        if len(spike):
            issues.append({
                "type": "spike",
                "msg": f"{len(spike)} 根疑似插针（振幅 > {MAX_ATR_JUMP} 倍 ATR）",
                "samples": [str(x.date()) for x in spike.index[-3:]],
                "severity": "medium",
            })

    # 5) 零成交量
    if "volume" in d.columns:
        zero = d[d["volume"] == 0]
        if len(zero):
            issues.append({"type": "zero_volume",
                           "msg": f"{len(zero)} 根成交量为 0（可能停牌）",
                           "samples": [str(x.date()) for x in zero.index[-3:]],
                           "severity": "medium"})

    # 6) 日期断档（相邻两根间隔 > 5 天视为可疑；跨长假期允许 10 天）
    if len(d.index) > 2:
        gaps = pd.Series(d.index).diff().dt.days.dropna()
        big = gaps[gaps > 5]
        if len(big) > 0:
            issues.append({
                "type": "gap",
                "msg": f"{len(big)} 处日期断档超过 5 天（可能缺数据或长假）",
                "samples": [f"{int(x)}天" for x in big.tail(3)],
                "severity": "low",
            })

    # 7) 涨跌停越界（A股）
    try:
        from markets import limit_pct
        pct = limit_pct(symbol) if symbol else None
        if pct:
            over = ret[ret.abs() > pct + 0.005]
            if len(over):
                issues.append({
                    "type": "limit_breach",
                    "msg": f"{len(over)} 次涨跌幅超出 {pct:.0%} 限制（数据可疑）",
                    "samples": [f"{x.date()} {ret.loc[x]:+.1%}" for x in over.index[-3:]],
                    "severity": "high",
                })
    except Exception:
        pass

    # 8) 数据新鲜度（仅当请求的是"最新数据"时才有意义）
    #    通过 check_fresh 控制，避免用历史区间回测时误报
    try:
        last = pd.to_datetime(d.index[-1])
        if last.tzinfo is None:
            last = last.tz_localize("UTC")
        age = (datetime.now(last.tzinfo) - last).days
        if check_fresh and age > 5:
            issues.append({"type": "stale",
                           "msg": f"最后一根 K 线距今 {age} 天，数据可能过期",
                           "severity": "medium"})
    except Exception:
        pass

    weights = {"high": 3, "medium": 2, "low": 1}
    penalty = sum(weights.get(i.get("severity", "low"), 1) for i in issues)
    score = max(0, 100 - penalty * 10)

    return {
        "symbol": symbol,
        "ok": not any(i.get("severity") == "high" for i in issues),
        "bars": len(d),
        "period": [str(d.index[0].date()), str(d.index[-1].date())],
        "issues": issues,
        "score": score,
    }


# ---------------------------------------------------------------- B. 交叉验证

def cross_validate(symbol: str) -> dict:
    """三方比对：kline 收盘 vs quote 现价 vs calc-index（换手率等）。"""
    p = get_provider()
    result = {"symbol": symbol, "checks": [], "conflicts": []}

    try:
        df = completed_bars(p.kline(symbol, "day", 10))
        kline_close = float(df["close"].iloc[-1])
        kline_date = str(df.index[-1].date())
    except DataError as e:
        return {"symbol": symbol, "error": f"K线获取失败：{str(e)[:60]}", "conflicts": []}

    # quote
    try:
        q = p.quote([symbol])[0]
        q_last = q.get("last")
        q_prev = q.get("prev_close")
        result["checks"].append({
            "source": "quote",
            "last": q_last, "prev_close": q_prev,
        })
        # 若现价与 kline 最新收盘偏离超过容差，且 kline 已是最新交易日 → 冲突
        if q_last and kline_close:
            dev = abs(q_last / kline_close - 1)
            if dev > PRICE_TOLERANCE:
                result["conflicts"].append({
                    "type": "price_mismatch",
                    "detail": f"quote 现价 {q_last} vs kline 收盘 {kline_close}"
                              f"（偏离 {dev:.1%}，kline 截至 {kline_date}）",
                    "severity": "medium",
                    "note": "可能原因：盘中实时 vs 已收盘，或其中一个源滞后",
                })
    except Exception as e:
        result["checks"].append({"source": "quote", "error": str(e)[:60]})

    # calc-index
    try:
        ci = p._run(["calc-index", symbol])
        row = (ci[0] if isinstance(ci, list) and ci else ci) or {}
        result["checks"].append({
            "source": "calc-index",
            "pe": row.get("pe_ttm") or row.get("pe"),
            "pb": row.get("pb"),
        })
    except Exception as e:
        result["checks"].append({"source": "calc-index", "error": str(e)[:60]})

    result["ok"] = not any(c.get("severity") == "high" for c in result["conflicts"])
    return result


# ---------------------------------------------------------------- B. 新闻可信度

def news_trust(items: list[dict], days: int = 7) -> dict:
    """按来源分级评估新闻，并判断是否需要多源印证。"""
    cutoff = datetime.now() - timedelta(days=days)
    graded = []

    for it in items:
        title = str(it.get("title") or "")
        src = str(it.get("source") or it.get("publisher") or it.get("provider") or "")
        text = f"{src} {title}"
        tier = source_tier(text)
        pub = str(it.get("published_at") or it.get("time") or "")
        try:
            ts = pd.to_datetime(pub).to_pydatetime().replace(tzinfo=None)
            if ts < cutoff:
                continue
        except Exception:
            pass
        graded.append({"title": title[:100], "source": src or "(未标注)",
                       "tier": tier, "at": pub[:16]})

    by_tier = {t: [g for g in graded if g["tier"] == t] for t in (1, 2, 3, 4)}
    total = len(graded)
    tier1 = len(by_tier[1])
    low_trust = len(by_tier[3]) + len(by_tier[4])

    # 判定规则
    if total == 0:
        verdict, note = "无数据", "近期无相关新闻"
    elif tier1 >= 1:
        verdict, note = "可信", f"{tier1} 条一级来源，可直接采信"
    elif low_trust > 0 and tier1 == 0 and len(by_tier[2]) == 0:
        verdict, note = "需印证", f"{low_trust} 条低可信来源且无一级来源，需 ≥2 家独立印证"
    else:
        verdict, note = "中等", "有二/三级来源，建议再找一级来源确认"

    return {
        "total": total,
        "tier_counts": {f"tier{t}": len(by_tier[t]) for t in (1, 2, 3, 4)},
        "verdict": verdict,
        "note": note,
        "low_trust_samples": [g["title"] for g in by_tier[3] + by_tier[4]][:3],
    }


# ---------------------------------------------------------------- B. 目标价偏差

def target_price_check(symbol: str) -> dict:
    """signals 的目标价 vs institution-rating 的一致预期，检测是否虚高。"""
    p = get_provider()
    out = {"symbol": symbol, "checks": [], "conflicts": []}

    sig_target = None
    try:
        raw = p._run(["signals", "--symbol", symbol, "--limit", "1"])
        s = (raw.get("signals") or [{}])[0]
        sig_target = s.get("benchmark_price")
        sig_price = s.get("analysis_price")
        out["checks"].append({"source": "signals", "target": sig_target,
                              "price": sig_price})
    except Exception as e:
        out["checks"].append({"source": "signals", "error": str(e)[:50]})

    inst_target = None
    inst_range = None
    try:
        raw = p._run(["institution-rating", symbol])
        if isinstance(raw, dict):
            ir = raw.get("instratings") or {}
            inst_target = ir.get("target")
            anal = (raw.get("analyst") or {}).get("target") or {}
            hi, lo = anal.get("highest_price"), anal.get("lowest_price")
            if hi and lo:
                try:
                    inst_range = (float(lo), float(hi))
                except ValueError:
                    pass
            if inst_target is None:
                out["checks"].append({"source": "institution-rating", "note": "未取到数值"})
            else:
                out["checks"].append({"source": "institution-rating",
                                      "target": float(inst_target),
                                      "range": inst_range})
    except Exception as e:
        out["checks"].append({"source": "institution-rating", "error": str(e)[:50]})

    # 目标价区间离散度：最高/最低相差 > 2 倍说明分歧极大
    if inst_range and inst_range[0] > 0:
        spread = inst_range[1] / inst_range[0]
        if spread > 2.0:
            out["conflicts"].append({
                "type": "target_dispersion",
                "detail": f"机构目标价区间 {inst_range[0]:.0f}–{inst_range[1]:.0f}"
                          f"（离散 {spread:.1f} 倍）",
                "severity": "medium",
                "note": "分析师分歧极大，目标价参考价值下降",
            })

    if sig_target and inst_target:
        try:
            a, b = float(sig_target), float(inst_target)
            dev = abs(a / b - 1)
            if dev > TARGET_DEVIATION:
                out["conflicts"].append({
                    "type": "target_divergence",
                    "detail": f"signals 目标价 {a:.1f} vs 机构一致 {b:.1f}（偏离 {dev:.0%}）",
                    "severity": "high" if dev > 1.0 else "medium",
                    "note": "目标价偏差过大，不应据其计算盈亏比",
                })
        except (TypeError, ValueError):
            pass

    # 目标价相对现价的涨幅：超过 100% 视为激进假设
    sig_price = next((c.get("price") for c in out["checks"]
                      if c.get("source") == "signals" and c.get("price")), None)
    if sig_target and sig_price:
        try:
            up = float(sig_target) / float(sig_price) - 1
            if up > 1.0:
                out["conflicts"].append({
                    "type": "target_aggressive",
                    "detail": f"signals 目标价较现价高 {up:.0%}"
                              f"（{float(sig_price):.1f} → {float(sig_target):.1f}）",
                    "severity": "medium",
                    "note": "上行假设过于激进，盈亏比需打折使用",
                })
        except (TypeError, ValueError):
            pass

    out["ok"] = not any(c.get("severity") == "high" for c in out["conflicts"])
    return out


# ---------------------------------------------------------------- 汇总

def audit(symbol: str, days: int = 300) -> dict:
    """对单个标的做完整审计。"""
    p = get_provider()
    try:
        df = completed_bars(p.kline(symbol, "day", days))
    except DataError as e:
        # 2027-01-02 修：取数失败必须给 trust=不可信（之前只给 error，调用方 .get("trust")
        # 拿不到 → 被当成「通过」，1/1 那天 13/14 标的取数全挂却写「体检通过」）
        return {"symbol": symbol, "error": str(e)[:80], "trust": "不可信",
                "advice": "取数失败，无法体检 → 按不可信处理",
                "issue_count": {"high": 1, "medium": 0, "total": 1}}

    sc = sanity_check(df, symbol, check_fresh=True)
    cv = cross_validate(symbol)
    tp = target_price_check(symbol)

    issues = sc.get("issues", []) + cv.get("conflicts", []) + tp.get("conflicts", [])
    high = sum(1 for i in issues if i.get("severity") == "high")
    med = sum(1 for i in issues if i.get("severity") == "medium")

    if high:
        trust, advice = "不可信", "存在高危数据问题，不应据此做出交易决策"
    elif med:
        trust, advice = "存疑", "存在可疑项，建议降级使用或交叉验证后再决策"
    else:
        trust, advice = "可信", "数据体检通过"

    return {
        "symbol": symbol,
        "sanity": sc,
        "cross_validate": cv,
        "target_price": tp,
        "issue_count": {"high": high, "medium": med, "total": len(issues)},
        "trust": trust,
        "advice": advice,
    }


def render(r: dict) -> str:
    if "error" in r:
        return f"⚠️ {r['symbol']}：{r['error']}"

    lines = [f"## {r['symbol']} 数据审计",
             "",
             f"**可信度：{r['trust']}** —— {r['advice']}",
             f"问题：高危 {r['issue_count']['high']} / 中危 {r['issue_count']['medium']}",
             ""]

    if r["sanity"]["issues"]:
        lines += ["| 类型 | 严重度 | 说明 |", "|---|---|---|"]
        for i in r["sanity"]["issues"]:
            lines.append(f"| {i['type']} | {i.get('severity','—')} | {i['msg']} |")
    else:
        lines.append("K 线体检：✅ 未发现问题")

    if r["cross_validate"]["conflicts"] or r["target_price"]["conflicts"]:
        lines += ["", "**跨源冲突：**"]
        for c in r["cross_validate"]["conflicts"] + r["target_price"]["conflicts"]:
            lines.append(f"- {c['detail']}（{c.get('note','')}）")

    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbol", required=True)
    ap.add_argument("--days", type=int, default=300)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    r = audit(args.symbol, args.days)
    print(json.dumps(r, ensure_ascii=False, indent=2, default=str)
          if args.json else render(r))


if __name__ == "__main__":
    main()
