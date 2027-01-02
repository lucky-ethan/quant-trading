"""报告渲染：把日报数据结构填进模板

设计：所有计算在 run_daily.py 完成，本模块只做「数据 → 文本」的排版。
用户可改 templates/daily-report.md 自定义格式，无需动 Python。
"""
from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path

from datetime import datetime
from zoneinfo import ZoneInfo

# --- 跨 skill 路径引导（勿删）---
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _bootstrap as _bs
_bs.ensure_paths("workflow", _Path(__file__).resolve().parent.parent)
# --- end ---

import template as tpl


def _md_table(rows: list[dict], cols: list[str]) -> str:
    if not rows:
        return ""
    cols = [c for c in cols if c in rows[0]]
    out = ["| " + " | ".join(cols) + " |",
           "|" + "|".join(["---"] * len(cols)) + "|"]
    skipped = []
    for r in rows:
        if r.get("error"):
            skipped.append(f"  - {r.get('symbol')}：{r.get('error')}")
            continue
        vals = ["" if r.get(c) is None else str(r.get(c)) for c in cols]
        out.append("| " + " | ".join(vals) + " |")
    if skipped and len(out) > 2:
        out += ["", "（未出信号：）"] + skipped
    return "\n".join(out)


def build_report(mkt: dict, rows: list[dict], mom: dict | None = None,
                 gate: dict | None = None, extra: dict | None = None) -> str:
    """构建日报。

    extra 可包含：trust_issues / crowding / events / actions（均为已格式化字符串或列表）
    """
    now = datetime.now(ZoneInfo("Asia/Shanghai"))
    extra = extra or {}
    ctx: dict = {
        "title": f"美股量化日报 · {now:%Y-%m-%d}",
        "generated": f"{now:%Y-%m-%d %H:%M}",
        "source": "Longbridge",
        "as_of": str(mkt.get("as_of", ""))[:10],
        "regime": mkt.get("regime", ""),
        "confidence": mkt.get("confidence", ""),
        "adx": mkt.get("adx", ""),
        "pdi": mkt.get("pdi", ""),
        "mdi": mkt.get("mdi", ""),
        "hurst": mkt.get("hurst", ""),
        "er": mkt.get("er", ""),
        "vix": mkt.get("vix", ""),
        "benchmark": mkt.get("benchmark", "SPY"),
        "close": mkt.get("close", ""),
        "ma20": mkt.get("ma20", ""),
        "ma50": mkt.get("ma50", ""),
        "reason": mkt.get("reason", ""),
        "route_note": (mkt.get("route") or {}).get("note", ""),
        "route_primary": ", ".join((mkt.get("route") or {}).get("primary", [])),
        "route_avoid": ", ".join((mkt.get("route") or {}).get("avoid", [])),
        "signal_table": _md_table(rows, ["symbol", "close", "chg_pct", "adx",
                                         "rsi14", "grade", "base_grade", "action", "reason"]),
    }

    # 闸门
    if gate:
        if gate.get("unknown"):
            ctx["gate_warn"] = "1"
        else:
            ctx["gate_line"] = (
                f"min( 情绪警告 {gate.get('sentiment_warnings')}/5 → ×{gate.get('sentiment_mult')}"
                f", 流动性 {gate.get('liquidity_level')} → ×{gate.get('liquidity_mult')}"
                f", 美联储定调 {gate.get('fed_stance', 'UNKNOWN')} → ×{gate.get('fed_mult', 1.0)} )"
                f" = **×{gate.get('total_mult')}** → {gate.get('stance')}")
            ctx["gate_detail"] = "1"
            notes = gate.get("notes") or {}
            ctx["gate_sentiment"] = notes.get("sentiment") or "—"
            ctx["gate_liquidity"] = notes.get("liquidity") or "—"
            ctx["gate_fed"] = notes.get("fed") or "—"
            ctx["gate_updated"] = gate.get("manual_updated") or gate.get("updated") or "—"
            auto = gate.get("auto") or {}
            if auto.get("liquidity"):
                ctx["gate_auto"] = (f"自动流动性 {auto.get('liquidity')}"
                                    f"（SOFR {auto.get('sofr')}% / USDJPY {auto.get('usdjpy')}"
                                    f" / 净流动性 {auto.get('net_liquidity_bn')}B，{auto.get('updated', '')}）")
            sd = gate.get("stale_days")
            if sd is not None and sd > 14:
                ctx["gate_stale"] = (f"⚠️ 人工周报（情绪/流动性）已 {sd} 天未更新（{gate.get('manual_updated') or gate.get('updated', '')}）"
                                     f"——建议跑 us-market-sentiment / macro-liquidity 并 gates.py 写入")

    # 各段落（传入已格式化文本）
    for key in ("trust_issues", "crowding", "events", "themes", "momentum",
                "actions", "macro_rates", "daily_brief"):
        v = extra.get(key)
        if isinstance(v, list):
            v = "\n".join(v)
        if v:
            ctx[key] = v

    # 板块动量（若未在 extra 中提供，则从 mom 生成）
    if "momentum" not in ctx and mom and "ranking" in mom:
        lines = ["| 排名 | 代码 | 20日涨幅% | 站上MA200 | 可入选 |",
                 "|---|---|---|---|---|"]
        for i, r in enumerate(mom["ranking"][:10], 1):
            lines.append(f"| {i} | {r['symbol']} | {r['score']} | "
                         f"{'✅' if r['above_ma'] else '❌'} | "
                         f"{'✅' if r['eligible'] else '—'} |")
        picks = ", ".join(mom["picks"]) if mom.get("picks") else "无（全部不合格）"
        lines.append(f"\n**本期选择**：{picks}")
        dm = mom.get("dual_momentum") or {}
        lines.append(f"**双动量开关**：{'持仓' if dm.get('hold') else '空仓'}"
                     f" —— {dm.get('reason', '')}")
        ctx["momentum"] = "\n".join(lines)

    return tpl.render_file("daily-report.md", ctx)
