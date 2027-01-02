#!/usr/bin/env python3
"""执行偏差率 + MAE/MFE 诊断（2027-01-02 新增）

两个问题回答：
  1. 执行偏差率 KPI = 违规笔数 ÷ 总笔数（目标 <10%）
     —— 拿 journal 已对账记录，按「开盘价 vs 入场价 / 是否在区间内 / 是否比止损更差」粗判
  2. MAE/MFE 诊断 = 亏损单里 MFE 曾经 ≥X% 的比例（高 → 止损过窄；低 → 信号没预测力）

用法：
    python3 execution_bias.py                              # 读 journal 已对账记录
    python3 execution_bias.py --json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
import _bootstrap as _bs
_bs.ensure_paths("research", _HERE.parent.parent)


def load_journal_records() -> list[dict]:
    """读 ~/work/AI量化/历史借鉴/journal/decisions.jsonl（不存在返回 []）。"""
    jp = Path.home() / "work" / "AI量化" / "历史借鉴" / "journal" / "decisions.jsonl"
    if not jp.exists():
        return []
    out = []
    for line in jp.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            try:
                out.append(json.loads(line))
            except Exception:
                continue
    return out


def execution_bias(records: list[dict]) -> dict:
    """执行偏差率：违规笔数 ÷ 总笔数。"""
    rev = [r for r in records if r.get("status") == "reviewed"]
    if not rev:
        return {"n": 0, "violations": 0, "bias_pct": None, "verdict": "还没有已对账记录"}
    viol = []
    for r in rev:
        # 违规口径：① 先触止损（实际已亏）但 outcome 记 win；② 填的成交价在入场区间外
        entry_act = r.get("entry_actual") or r.get("entry")
        lo, hi = r.get("entry"), r.get("entry_high")
        if entry_act and lo and hi and not (min(lo, hi) <= float(entry_act) <= max(lo, hi)):
            viol.append({"id": r.get("id"), "reason": f"成交价 {entry_act} 在区间 {lo}–{hi} 外"})
        if r.get("exit_reason") == "stop" and r.get("outcome") == "win":
            viol.append({"id": r.get("id"), "reason": "先触止损却记 win"})
    pct = round(len(viol) / len(rev) * 100, 1)
    return {"n": len(rev), "violations": len(viol), "bias_pct": pct,
            "details": viol[:5],
            "verdict": ("执行偏差率 %.1f%%（目标 <10%%）" % pct)}


def mae_mfe_diag(records: list[dict], threshold_mfe_pct: float = 5.0) -> dict:
    """从已对账记录（若有 mae/mfe 字段）做诊断；没有就明说没有。"""
    rev = [r for r in records if r.get("status") == "reviewed"]
    have = [r for r in rev if r.get("mae_pct") is not None or r.get("mfe_pct") is not None]
    if not have:
        return {"n": 0, "pct": None, "verdict": "已对账记录里没有 MAE/MFE 字段（journal 尚未采集）"}
    losers = [r for r in have if (r.get("ret_pct") or 0) <= 0]
    if not losers:
        return {"n": len(have), "pct": None, "verdict": "没有亏损单"}
    hit = [r for r in losers if (r.get("mfe_pct") or 0) >= threshold_mfe_pct]
    pct = round(len(hit) / len(losers) * 100, 1)
    return {"n": len(losers), "pct": pct, "threshold_mfe_pct": threshold_mfe_pct,
            "verdict": ("止损过窄（亏损单里 MFE 曾 ≥%.0f%% 的比例 %.0f%%）" % (threshold_mfe_pct, pct))
            if pct >= 40 else "信号预测力弱（亏损单里鲜有反弹）"}


def main() -> int:
    ap = argparse.ArgumentParser(description="执行偏差率 + MAE/MFE 诊断")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    recs = load_journal_records()
    res = {"execution_bias": execution_bias(recs), "mae_mfe": mae_mfe_diag(recs)}
    print(json.dumps(res, ensure_ascii=False, indent=2) if a.json else
          f"执行偏差：{res['execution_bias']['verdict']}\nMAE/MFE：{res['mae_mfe']['verdict']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
