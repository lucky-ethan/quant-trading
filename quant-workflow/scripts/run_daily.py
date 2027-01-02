"""一键日报：市况 → 路由 → 标的信号 → 板块动量 → 动作清单

用法：
    python3 run_daily.py                 # 核心池 + 行业动量
    python3 run_daily.py --universe core --no-momentum
    python3 run_daily.py --deep          # 附多周期共振（较慢）
"""

from __future__ import annotations


# --- 跨 skill 路径引导（勿删）---
import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _bootstrap as _bs
_bs.ensure_paths("workflow", _Path(__file__).resolve().parent.parent)
# --- end ---

import argparse
import json
import os
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

import scan
import gates
import events as ev_mod
import macro_fed
from data_adapter import get_provider

BASE = Path(__file__).resolve().parent.parent
OUT = BASE / "output"
# 归档目录可用环境变量覆盖（如 QUANT_ARCHIVE_DIR=/path/to/reports）；
# 不设置则只写本地 output/，不会往用户目录乱写文件
_archive_env = os.environ.get("QUANT_ARCHIVE_DIR", "").strip()
ARCHIVE = Path(_archive_env).expanduser() if _archive_env else None

DISCLAIMER = (
    "> 以上内容基于公开数据和量化分析，仅供参考，不构成投资建议。"
    "市场有风险，投资需谨慎。任何投资决策应结合个人风险承受能力、资金状况和投资目标独立判断，"
    "必要时咨询持牌专业机构。过往表现不预示未来收益。"
)


def _build_sections(rows: list[dict], mom: dict | None,
                    skip_audit: bool = False) -> dict:
    """构建各段落文本，供模板与内置格式共用。

    三块重活（数据审计 / 拥挤度 / 主题热度）互不依赖，并行执行。
    这三块各自都要重新取数，且请求周期与主循环不一致导致缓存不命中，
    串行时会额外消耗 300 秒以上——这是日报慢的主因。
    """
    extra: dict = {}
    if skip_audit:
        return extra

    from concurrent.futures import ThreadPoolExecutor

    def _trust():
        try:
            import verify
            out = []
            audited = 0
            for r in rows:
                sym = r.get("symbol")
                if not sym:
                    continue
                if r.get("error"):
                    # 该标的本次分析失败（取数失败/次新）→ 直接标不可信，不再去 audit 走网络
                    out.append(f"- **{sym}** 不可信（本次未取到数据）：{r['error']}")
                    continue
                a = verify.audit(sym, days=250)
                audited += 1
                if a.get("trust") in ("存疑", "不可信"):
                    cnt = a.get("issue_count", {})
                    out.append(f"- **{sym}** {a['trust']}"
                               f"（高危 {cnt.get('high',0)}/中危 {cnt.get('medium',0)}）：{a['advice']}")
            if audited == 0 and not out:
                out.append("⚠️ 未能完成任何标的体检（全部取数失败）→ 不得按「体检通过」处理")
            return out
        except Exception as e:
            return [f"（审计失败：{type(e).__name__}）"]

    def _crowding():
        try:
            import crowding
            out = []
            n_ok = 0
            for r in rows:
                sym = r.get("symbol")
                if not sym or r.get("error"):
                    continue
                c = crowding.assess(sym)
                n_ok += 1
                if c.get("crash_risk") in ("高", "中", "未知"):
                    out.append(f"- **{sym}** 风险 {c['crash_risk']}：{c['advice']}")
            if n_ok == 0:
                out.append("⚠️ 未能完成任何标的拥挤度计算")
            return out
        except Exception as e:
            return [f"（计算失败：{type(e).__name__}）"]

    def _themes():
        try:
            import theme as _theme
            allt = _theme.all_themes(days=20)
            lines_t = []
            for t in allt.get("themes", [])[:5]:
                corr = t["avg_corr"] if t["avg_corr"] is not None else "—"
                lines_t.append(
                    f"| {t['name']} | {t['median_ret_20d']:+.2f}% | {t['breadth_pct']:.0f}% | "
                    f"{corr} | {t['state']} | {t['crowding']} |")
            if lines_t:
                return ("| 主题 | 20日中位 | 广度 | 相关性 | 状态 | 拥挤 |\n"
                        "|---|---|---|---|---|---|\n" + "\n".join(lines_t)
                        + "\n\n> 主题分组手工维护、无法回测；只测热度，不预测热点。")
            return None
        except Exception as e:
            print(f"[theme] 计算失败: {type(e).__name__}: {e}", file=sys.stderr)
            return None

    with ThreadPoolExecutor(max_workers=3) as ex:
        f_trust = ex.submit(_trust)
        f_crowd = ex.submit(_crowding)
        f_theme = ex.submit(_themes)
        try:
            extra["trust_issues"] = f_trust.result()
        except Exception:
            extra["trust_issues"] = []
        try:
            extra["crowding"] = f_crowd.result()
        except Exception:
            extra["crowding"] = []
        try:
            th = f_theme.result()
            if th:
                extra["themes"] = th
        except Exception as e:
            print(f"[theme] 结果读取失败: {type(e).__name__}: {e}", file=sys.stderr)

    # 利率与美联储定调（2027-01-01 新增：12-31 NVDA 跌因主因是纪要偏鹰 + 10y 5.20%）
    # 事件（纯本地，无取数）
    try:
        flagged = [r for r in rows if r.get("event_reasons")]
        ev = []
        for r in flagged:
            block = "🚫 **禁止开新仓**" if r.get("event_block_new") else "⚠️ 关注"
            ev.append(f"- **{r['symbol']}** {block}")
            for reason in r["event_reasons"]:
                ev.append(f"  - {reason}")
        extra["events"] = ev
    except Exception:
        extra["events"] = []

    return extra


def _forbidden_today(regime: str, macro: dict | None = None) -> str:
    """「反过来想」的一行：今天明令禁止做什么（2027-01-02 新增，不买清单的当日版）。"""
    avoid: list[str] = []
    if regime == "CRISIS":
        avoid += ["一切新开多单", "杠杆"]
    elif regime == "TREND_DOWN":
        avoid += ["新开多单", "抄底", "网格", "杠杆"]
    elif regime == "RANGE":
        avoid += ["追突破", "杠杆", "总仓位 >30%"]
    elif regime == "TREND_UP":
        avoid += ["杠杆", "单笔风险 >1%"]
    else:
        avoid += ["新开大仓", "杠杆"]
    if macro:
        if (macro.get("fed") or {}).get("stance") == "HAWKISH":
            avoid.append("高久期追高（美联储偏鹰）")
        if ((macro.get("chg_bp") or {}).get("10y") or 0) >= 10:
            avoid.append("利率急升日加成长仓")
    return "0. ⛔ 今日禁止（不买清单）：" + "、".join(dict.fromkeys(avoid)) + "。"


def _actions_for(regime: str, macro: dict | None = None) -> list[str]:
    acts = [_forbidden_today(regime, macro)] + list(_actions_for_regime(regime))
    if macro:
        fed = (macro.get("fed") or {}).get("stance")
        chg = (macro.get("chg_bp") or {}).get("10y")
        if fed == "HAWKISH":
            acts.append("4. ⚠️ 美联储定调偏鹰（利率乘数 ×0.85）：高久期成长股（AI/半导体）逆风，"
                        "当日不追高、不新开多单；已有卡只跟踪不新增。")
        if chg is not None and chg >= 10:
            acts.append(f"5. ⚠️ 10y 美债单日 +{chg:.0f}bp → 估值端继续被压；"
                        "观察是否延续，连续 2 日上行则把成长仓降一档。")
    return acts


def _actions_for_regime(regime: str) -> list[str]:
    if regime == "CRISIS":
        return ["1. 不新开任何多头仓位。", "2. 已有持仓评估是否减半或买保护。",
                "3. 等 VIX 回落至 25 下方再重新评估。"]
    if regime == "TREND_DOWN":
        return ["1. 不抄底、不网格、不加仓。", "2. 已有趋势多单按 ATR 止损执行。",
                "3. 观察标的何时重新站上 MA20/MA50。"]
    if regime == "RANGE":
        return ["1. 只在布林带上下轨之间做网格，总仓位 ≤30%。",
                "2. 跌破下轨且 ADX 上升 → 立即停网格。", "3. 不做突破追涨。"]
    if regime == "TREND_UP":
        return ["1. 海龟突破信号可执行，单笔风险 ≤1%。",
                "2. 板块动量前 3 名可作为加仓方向。",
                "3. 回调到 MA20 且 15m 出底分型可加。"]
    return ["1. 半仓观察，不新开大仓。", "2. 等 ADX/VIX 给出明确方向。",
            "3. 用盘口确认支撑是否有效。"]


def _daily_brief_section() -> str:
    """今日重要变化：指标异动 + 新闻 + 影响标的（2027-01-01 新增）。"""
    try:
        import daily_brief
    except Exception:
        return ""
    try:
        b = daily_brief.build()
        return daily_brief.render(b)
    except Exception as e:
        return f"（今日重要变化生成失败：{type(e).__name__}）"


def build_report(mkt: dict, rows: list[dict], mom: dict | None,
                 skip_audit: bool = False,
                 gate: dict | None = None,
                 macro: dict | None = None) -> str:
    """生成日报。若 templates/daily-report.md 存在则用模板渲染，否则用内置格式。"""
    now = datetime.now(ZoneInfo("Asia/Shanghai"))
    extra_macro = macro_fed.render_markdown(macro) if macro else ""

    try:
        import report as _rep
        import template as _tpl
        if _tpl.has_template("daily-report.md"):
            extra = _build_sections(rows, mom, skip_audit=skip_audit)
            extra["actions"] = _actions_for(mkt.get("regime", "NEUTRAL"), macro)
            if macro:
                extra["macro_rates"] = macro_fed.render_markdown(macro)
            extra["daily_brief"] = _daily_brief_section()
            return _rep.build_report(mkt, rows, mom, gate=gate, extra=extra)
    except Exception as e:
        import sys
        print(f"⚠️ 模板渲染失败，回退内置格式：{type(e).__name__}: {e}", file=sys.stderr)

    lines = [
        f"# 美股量化日报 · {now:%Y-%m-%d}",
        "",
        f"> 生成时间：{now:%Y-%m-%d %H:%M}（北京时间）｜数据源：Longbridge｜"
        f"数据截止：{mkt.get('as_of', '')[:10]}",
        "",
        "## 一、市场状态",
        "",
        f"**{mkt['regime']}**（置信度 {mkt['confidence']}）",
        "",
        f"- ADX={mkt['adx']}　+DI={mkt['pdi']}　-DI={mkt['mdi']}　Hurst={mkt['hurst']}　ER={mkt['er']}　VIX={mkt['vix']}",
        f"- SPY 收盘 {mkt['close']}　MA20 {mkt['ma20']}　MA50 {mkt['ma50']}",
        f"- 判定依据：{mkt['reason']}",
        "",
        f"**策略路由**：{mkt['route']['note']}",
        f"- 主用：{', '.join(mkt['route']['primary'])}",
        f"- 禁用：{', '.join(mkt['route']['avoid'])}",
        "",
    ]

    if extra_macro:
        lines += ["## 一·B、利率与美联储定调", "", extra_macro, ""]

    if gate:
        if gate.get("unknown"):
            lines += [
                "**宏观/情绪闸门**：⚠️ 未更新（按中性 1.0 处理）",
                "",
                "> 建议每周跑一次：先执行 `us-market-sentiment` 与 `macro-liquidity` 两个技能，"
                "再用 `python3 scripts/gates.py --set-sentiment N --set-liquidity LEVEL` 写入。",
                "",
            ]
        else:
            lines += [
                f"**宏观/情绪闸门**：min(情绪警告 {gate['sentiment_warnings']}/5 → ×{gate['sentiment_mult']}"
                f", 流动性 {gate['liquidity_level']} → ×{gate['liquidity_mult']}"
                f", 美联储定调 {gate.get('fed_stance','UNKNOWN')} → ×{gate.get('fed_mult',1.0)} )"
                f" = **×{gate['total_mult']}** → {gate['stance']}",
                "",
                f"- 情绪依据：{gate['notes']['sentiment'] or '—'}",
                f"- 流动性依据：{gate['notes']['liquidity'] or '—'}",
                f"- 更新于：{gate['updated'] or '—'}",
                "",
            ]

    lines += [
        "## 二、核心标的信号",
        "",
    ]

    if rows:
        cols = ["symbol", "close", "chg_pct", "adx", "rsi14", "grade", "action", "reason"]
        cols = [c for c in cols if c in rows[0]]
        header = "| " + " | ".join(cols) + " |"
        sep = "|" + "|".join(["---"] * len(cols)) + "|"
        lines += [header, sep]
        _skipped = []
        for r in rows:
            if r.get("error"):
                _skipped.append(f"  - {r.get('symbol')}：{r.get('error')}")
                continue
            vals = []
            for c in cols:
                v = r.get(c, "")
                vals.append("" if v is None else str(v))
            lines.append("| " + " | ".join(vals) + " |")
        if _skipped:
            lines += ["", "（未出信号：）"] + _skipped
    else:
        lines.append("（无数据）")

    # 数据可信度（先跑，因为后面所有结论都依赖它）
    try:
        import verify
        bad = []
        audited = 0
        for r in rows:
            sym = r.get("symbol")
            if not sym:
                continue
            if r.get("error"):
                bad.append((sym, "不可信", r["error"], {"high": 1, "medium": 0}))
                continue
            a = verify.audit(sym, days=250)
            audited += 1
            if a.get("trust") in ("存疑", "不可信"):
                bad.append((sym, a["trust"], a["advice"],
                            a.get("issue_count", {})))
        lines += ["", "## 三、数据可信度", ""]
        if bad:
            for sym, trust, adv, cnt in bad:
                lines.append(f"- **{sym}** {trust}（高危 {cnt.get('high',0)}/中危 {cnt.get('medium',0)}）：{adv}")
        elif audited > 0:
            lines.append(f"✅ 核心标的数据体检通过（已审 {audited}/{len([x for x in rows if x.get('symbol')])} 只）")
        else:
            lines.append("⚠️ 未能完成任何标的体检 → 不得按「通过」处理")
    except Exception as e:
        lines += ["", "## 三、数据可信度", "", f"（审计失败：{type(e).__name__}）"]

    # 拥挤度（只对持仓与核心标的）
    try:
        import crowding
        conc = []
        for r in rows[:6]:
            sym = r.get("symbol")
            if not sym:
                continue
            c = crowding.assess(sym)
            if c["crash_risk"] in ("高", "中", "未知"):
                conc.append((sym, c["crash_risk"], c["advice"]))
        lines += ["", "## 四、拥挤度与动量崩溃风险", ""]
        if conc:
            for sym, risk, adv in conc:
                lines.append(f"- **{sym}** 风险 {risk}：{adv}")
        else:
            lines.append("（无明显拥挤信号）")
    except Exception as e:
        lines += ["", "## 四、拥挤度与动量崩溃风险", "", f"（计算失败：{type(e).__name__}）"]

    # 事件与消息面（只列有事件的标的）
    flagged = [r for r in rows if r.get("event_reasons")]
    lines += ["", "## 五、事件与消息面", ""]
    if flagged:
        for r in flagged:
            block = "🚫 **禁止开新仓**" if r.get("event_block_new") else "⚠️ 关注"
            lines.append(f"- **{r['symbol']}** {block}")
            for reason in r["event_reasons"]:
                lines.append(f"  - {reason}")
    else:
        lines.append("（无异常事件）")

    lines += ["", "## 六、板块动量排名（20 日）", ""]
    if mom and "ranking" in mom:
        lines.append("| 排名 | 代码 | 20日涨幅% | 站上MA200 | 可入选 |")
        lines.append("|---|---|---|---|---|")
        for i, r in enumerate(mom["ranking"][:10], 1):
            lines.append(f"| {i} | {r['symbol']} | {r['score']} | "
                         f"{'✅' if r['above_ma'] else '❌'} | {'✅' if r['eligible'] else '—'} |")
        lines += ["", f"**本期选择**：{', '.join(mom['picks']) if mom['picks'] else '无（全部不合格）'}"]
        dm = mom.get("dual_momentum", {})
        lines.append(f"**双动量开关**：{'持仓' if dm.get('hold') else '空仓'} —— {dm.get('reason', '')}")
    else:
        lines.append("（未启用）")

    lines += ["", "## 七、今日重要变化（指标异动 + 新闻 + 影响标的）", "",
              _daily_brief_section() or "（无）", ""]

    lines += [
        "",
        "## 八、今日动作清单",
        "",
    ]

    regime = mkt["regime"]
    if regime == "CRISIS":
        actions = ["1. 不新开任何多头仓位。", "2. 已有持仓评估是否减半或买保护。", "3. 等 VIX 回落至 25 下方再重新评估。"]
    elif regime == "TREND_DOWN":
        actions = ["1. 不抄底、不网格、不加仓。", "2. 已有趋势多单按 ATR 止损执行。", "3. 观察标的何时重新站上 MA20/MA50。"]
    elif regime == "RANGE":
        actions = ["1. 只在布林带上下轨之间做网格，总仓位 ≤30%。", "2. 跌破下轨且 ADX 上升 → 立即停网格。", "3. 不做突破追涨。"]
    elif regime == "TREND_UP":
        actions = ["1. 海龟突破信号可执行，单笔风险 ≤1%。", "2. 板块动量前 3 名可作为加仓方向。", "3. 回调到 MA20 且 15m 出底分型可加。"]
    else:
        actions = ["1. 半仓观察，不新开大仓。", "2. 等 ADX/VIX 给出明确方向。", "3. 用盘口确认支撑是否有效。"]

    lines += actions
    lines += ["", DISCLAIMER, ""]
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--universe", default="core", choices=["core", "sector", "defensive"])
    ap.add_argument("--no-momentum", action="store_true")
    ap.add_argument("--deep", action="store_true")
    ap.add_argument("--no-events", action="store_true", dest="no_events")
    ap.add_argument("--no-audit", action="store_true", dest="no_audit",
                    help="跳过数据审计/拥挤度/主题（省约 5 分钟）")
    ap.add_argument("--workers", type=int, default=4, help="并发处理标的数")
    ap.add_argument("--force", action="store_true",
                    help="非美股交易日也强制跑（默认：周末/美国假日直接跳过）")
    ap.add_argument("--date", default=None,
                    help="判定交易日用的日期 YYYY-MM-DD（默认：纽约今天；补跑历史用）")
    args = ap.parse_args()

    # 交易日闸门（2027-01-01 新增）：周末 + 美国法定假日休市 → 不产空日报
    try:
        import market_day
        from datetime import date as _date
        _d = _date.fromisoformat(args.date) if args.date else None
        _ok, _why = market_day.is_trading_day(_d)
        if not _ok and not args.force:
            print(f"[休市] {_why} → 跳过本次日报（--force 可强制）", flush=True)
            return
    except ImportError:
        pass
    except Exception as e:
        print(f"[日历] 交易日判断失败，继续运行：{type(e).__name__}: {e}", flush=True)

    p = get_provider()
    mkt = scan.market_context(p)
    print(f"[市况] {mkt['regime']} | {mkt['reason']}", flush=True)

    rows = []
    universe = scan.load_universe(args.universe)

    # 事件闸门（批量）
    evs = {}
    if not args.no_events:
        print("[事件] 检查财报日历与新闻红旗…", flush=True)
        try:
            evs = ev_mod.check(universe)
        except Exception as e:
            print(f"  ⚠️ 事件检查失败，跳过：{type(e).__name__}: {e}", flush=True)

    # 标的间并发（每个标的内部约 12 秒 CLI 等待，串行会线性叠加）
    from concurrent.futures import ThreadPoolExecutor, as_completed
    workers = max(1, min(getattr(args, "workers", 4), len(universe)))
    if workers <= 1 or len(universe) <= 1:
        for s in universe:
            print(f"  · {s}", flush=True)
            rows.append(scan.analyze_symbol(p, s, mkt, deep=args.deep,
                                            event=evs.get(s)))
    else:
        print(f"  · {len(universe)} 个标的，并发 {workers}", flush=True)

        def _work(sym):
            return scan.analyze_symbol(p, sym, mkt, deep=args.deep,
                                       event=evs.get(sym))

        with ThreadPoolExecutor(max_workers=workers) as ex:
            futs = {ex.submit(_work, s): s for s in universe}
            for fut in as_completed(futs):
                s = futs[fut]
                try:
                    rows.append(fut.result())
                except Exception as e:
                    rows.append({"symbol": s, "error": str(e)[:100]})
                print(f"  ✓ {s}", flush=True)
        order = {s: i for i, s in enumerate(universe)}
        rows.sort(key=lambda r: order.get(r.get("symbol"), 999))

    mom = None
    if not args.no_momentum:
        print("[动量] 计算行业 ETF 排名…", flush=True)
        mom = scan.run_momentum(p, scan.load_universe("sector"), 20, 3)

    # 利率与美联储定调：并入闸门（×0.85 偏鹰），并写进日报
    macro = None
    try:
        macro = macro_fed.snapshot()
    except Exception as e:
        print(f"[宏观] 取数失败：{type(e).__name__}: {e}", flush=True)

    # 自动刷新流动性（FRED：净流动性/SOFR/USDJPY）→ 写 gates 的 auto_* 字段
    try:
        if macro_fed is not None:
            print("[流动性] 自动测算净流动性/SOFR/USDJPY…", flush=True)
            import liquidity_auto
            _la = liquidity_auto.compute()
            if _la.get("available"):
                liquidity_auto.write_gates(_la)
                print(f"[流动性] 自动档 {_la.get('auto_liquidity')}（{'; '.join(_la.get('notes') or [])[:80]}）", flush=True)
    except Exception as e:
        print(f"[流动性] ⚠️ 自动测算失败：{type(e).__name__}: {e}", flush=True)

    if macro:
        freq = macro.get("fed") or {}
        # 写回配置（单一数据源）：gates.py 单独跑时也能看到鹰派乘数
        try:
            gates.set_fed(freq.get("stance", "UNKNOWN"), freq.get("note", ""))
        except Exception as e:
            print(f"[宏观] 写回 gates 失败：{type(e).__name__}: {e}", flush=True)

    gate = gates.evaluate()

    report = build_report(mkt, rows, mom, gate=gate,
                          skip_audit=getattr(args, 'no_audit', False),
                          macro=macro)
    # 2027-01-02 新增：数据源降级提示（主源 Longbridge 失败 → yfinance 日线兜底）
    try:
        from data_adapter import fallback_events
        _fb = fallback_events()
        if _fb:
            _syms = "、".join(sorted({x["symbol"] for x in _fb})[:8])
            report = (f"> ⚠️ **数据源降级 {len(_fb)} 次**：Longbridge 失败 → {_fb[0]['to']} 兜底（{_syms}）。"
                      "备用源只有日线、非官方、可能延迟——结论按日线口径读，关键价位/盘中判断需主源恢复后复核。\n\n"
                      + report)
    except Exception:  # noqa: BLE001
        pass
    OUT.mkdir(parents=True, exist_ok=True)
    # --date 给了就用它做文件名（补跑历史），否则用今天
    stamp = args.date or datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d")
    local = OUT / f"daily_{stamp}.md"
    # 2027-01-02 修：--date 只影响交易日判定与文件名，不影响行情数据时点（仍是最近收盘）
    # → 报告头必须显式写清楚，否则会误以为这份报告是「那天」的数据
    if args.date:
        report = (f"> ⚠️ 本报告由 `--date {args.date}` 生成：文件名 / 交易日判定用 {args.date}，"
                  f"**但行情数据时点仍是 `{str(mkt.get('as_of', ''))[:10]}` 最近一次收盘**，不是 {args.date} 的历史数据\n\n"
                  + report)
    local.write_text(report, encoding="utf-8")

    if ARCHIVE:
        ARCHIVE.mkdir(parents=True, exist_ok=True)
        archived = ARCHIVE / f"{stamp}-美股量化日报.md"
        archived.write_text(report, encoding="utf-8")

    (OUT / "market_latest.json").write_text(
        json.dumps({"market": mkt, "rows": rows, "momentum": mom, "gate": gate,
                    "macro": macro},
                   ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    # 2027-01-02 新增：每天把「预测校准（次日对账）」快照写一份到 output/calib_latest.json，
    # 并在终端打一行结论（样本 <30 只记录不解读）——让「准不准」这个问题每天有数字可见
    try:
        import sys as _sys
        _sys.path.insert(0, str(BASE.parent / "quant-history" / "scripts"))
        import calib as _cal
        _cv = _cal.run()
        _cv_snap = {k: v for k, v in _cv.items() if k != "pairs"}
        (OUT / "calib_latest.json").write_text(
            json.dumps(_cv_snap, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        print(f"\n📊 预测校准：{_cv.get('verdict', '')}", flush=True)
    except Exception as e:
        print(f"[校准] calib 跳过：{type(e).__name__}: {e}", flush=True)

    print("\n" + report)
    msg = f"\n已保存：{local}"
    if ARCHIVE:
        msg += f"\n已归档：{ARCHIVE / f'{stamp}-美股量化日报.md'}"
    print(msg)


if __name__ == "__main__":
    main()
