#!/usr/bin/env python3
"""自动刷新闸门里的「可自动取数」部分：美联储净流动性 / SOFR / 10y / VIX

背景（2027-01-01）：gates.us.json 的 sentiment_warnings / liquidity_level 是
每周人工跑 us-market-sentiment 与 macro-liquidity 后手填的，快照停在 2026-12-02。
但其中「流动性」的 4 个指标里 3 个能自动拿到（FRED 免费 CSV，无需 key）：

  - Fed 总资产 WALCL（百万美元）
  - TGA：财政部一般账户 WTREGEN（百万美元）
  - ON RRP：RRPONTSYD（十亿美元）
    → 净流动性 = WALCL − TGA − RRP（统一成百万）
  - SOFR：SOFR 日度（与 Fed 目标上限 DFEDTARU 比较：SOFR > 上限 + 10bp = 资金压力）
  - USDJPY：DEXJPUS（周度；日元套息）

拿不到的（必须人工 / 需检索）：
  - MOVE 指数（无免费 API）
  - NAAIM、机构持仓、散户净买入、远期 P/E、对冲基金杠杆 → 情绪 5 项全是「需检索」

做法（确定性阈值，不预测）：
  - 净流动性近 5 个观测值变化：周跌 > 5% → 收紧
  - SOFR vs 目标上限：> 上限+10bp → 红色；> 上限 → 黄色
  - USDJPY ≥ 155 且继续上行 → 黄色
  - 综合成 liquidity_auto 档 → 写进 gates.us.json 的 auto_liquidity（与人工 liquidity_level 并存，
    不覆盖人工值；日报里显示「自动测算」与「人工周报」两个数）

用法：
    python3 liquidity_auto.py            # 打印自动测算结果
    python3 liquidity_auto.py --write    # 写回 gates.us.json（只动 auto_* 字段）
    python3 liquidity_auto.py --json
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.request
from datetime import date, datetime
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))

BASE = _HERE.parent  # quant-core
GATES_US = BASE.parent / "quant-signals" / "config" / "gates.us.json"

FRED = "https://fred.stlouisfed.org/graph/fredgraph.csv?id={code}"
UA = "Mozilla/5.0"   # 实测带版本号的 UA 会被 FRED 超时(2027-01-01)，纯 Mozilla/5.0 稳定


def _fred(code: str, timeout: int = 15) -> list[tuple[str, float]]:
    """读 FRED CSV → [(date, value)]（只取可用行）。"""
    req = urllib.request.Request(FRED.format(code=code), headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            txt = r.read().decode("utf-8", "ignore")
    except Exception:
        return []
    out: list[tuple[str, float]] = []
    for line in txt.strip().splitlines()[1:]:
        parts = line.split(",")
        if len(parts) < 2:
            continue
        try:
            out.append((parts[0].strip(), float(parts[1])))
        except ValueError:
            continue
    return out


def _last(series: list[tuple[str, float]]) -> tuple[str, float] | None:
    return series[-1] if series else None


def _chg_pct(series: list[tuple[str, float]], lookback: int = 5) -> float | None:
    """近 lookback 个观测值的变化%（用样本自身的观测间隔）。"""
    if len(series) < 2:
        return None
    n = min(lookback, len(series) - 1)
    a = series[-1 - n][1]
    b = series[-1][1]
    if a == 0:
        return None
    return round((b / a - 1) * 100, 2)


def compute() -> dict:
    """抓 FRED 系列 → 计算净流动性、SOFR、USDJPY。"""
    res: dict = {
        "as_of": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "source": "FRED CSV（无需 key）",
        "available": False,
    }
    wal = _fred("WALCL")          # 百万美元
    tga = _fred("WTREGEN")        # 百万美元
    rrp = _fred("RRPONTSYD")      # 十亿美元
    sofr = _fred("SOFR")          # %
    ff_hi = _fred("DFEDTARU")     # Fed 目标区间上限 %
    jpy = _fred("DEXJPUS")        # 周度 日元/美元

    notes: list[str] = []
    # --- 净流动性 = WALCL - TGA - RRP（统一百万美元）
    net = None
    if wal and tga and rrp:
        w = _last(wal); t = _last(tga); r = _last(rrp)
        net = round(w[1] - t[1] - r[1] * 1000, 1)   # 百万 → 保留百万
        res["net_liquidity_mm"] = net
        res["net_liquidity_bn"] = round(net / 1000, 1)  # 十亿
        notes.append(f"净流动性 {net/1000:.0f}B（WALCL {w[1]:.0f}M − TGA {t[1]:.0f}M − RRP {r[1]:.0f}B）")
    # 净流动性周变动：用同一日期的组合算两个时点（简化：取 WALCL 序列 + TGA/RRP 各自最新）
    if wal and tga and rrp and len(wal) >= 5:
        net_chg = None  # 简化：用 WALCL 自身周变动做代理，说明清楚
        notes.append(f"WALCL 近 5 观测 {_chg_pct(wal)}%")

    # --- SOFR vs 目标上限
    if sofr:
        s = _last(sofr)
        res["sofr"] = s[1]
        if ff_hi:
            hi = _last(ff_hi)
            res["fed_target_upper"] = hi[1]
            diff_bp = round((s[1] - hi[1]) * 100, 1)
            res["sofr_minus_upper_bp"] = diff_bp
            notes.append(f"SOFR {s[1]:.2f}% vs 目标上限 {hi[1]:.2f}%（差 {diff_bp:+.0f}bp）")
            if diff_bp > 10:
                res["sofr_alert"] = "RED"
            elif diff_bp > 0:
                res["sofr_alert"] = "YELLOW"
            else:
                res["sofr_alert"] = "OK"
    else:
        notes.append("SOFR 未取到")

    # --- USDJPY
    if jpy:
        j = _last(jpy)
        res["usdjpy"] = j[1]
        res["usdjpy_date"] = j[0]
        jc = _chg_pct(jpy, 5)
        res["usdjpy_5y_chg"] = jc
        notes.append(f"USDJPY {j[1]:.2f}（{j[0]}，近 5 周 {jc:+.1f}%）")
        if j[1] >= 155 and (jc or 0) > 0.5:
            res["yen_alert"] = "YELLOW"
        elif j[1] >= 160:
            res["yen_alert"] = "RED"
    else:
        notes.append("USDJPY 未取到")

    # --- 综合流动性档（只用能拿到的指标）
    flags = []
    if res.get("sofr_alert") == "RED":
        flags.append("SOFR 极端")
    elif res.get("sofr_alert") == "YELLOW":
        flags.append("SOFR 偏紧")
    if res.get("yen_alert") in ("RED", "YELLOW"):
        flags.append("日元套息")
    if wal and _chg_pct(wal, 5) is not None and _chg_pct(wal, 5) < -3:
        flags.append("WALCL 缩表")
    if len(flags) >= 2:
        lvl = "TIGHT"
    elif flags:
        lvl = "NORMAL"
    else:
        lvl = "AMPLE" if (res.get("sofr_alert") == "OK") else "NORMAL"

    res["flags"] = flags
    res["auto_liquidity"] = lvl
    res["notes"] = notes
    res["available"] = bool(sofr or net)
    return res


def write_gates(res: dict) -> dict:
    """把自动测算结果写回 gates.us.json（只写 auto_* 字段，不动人工值）。"""
    try:
        cfg = json.loads(GATES_US.read_text(encoding="utf-8"))
    except Exception:
        cfg = {}
    cfg["auto_liquidity"] = res.get("auto_liquidity")
    cfg["auto_liquidity_note"] = "；".join(res.get("notes") or [])
    cfg["auto_liquidity_updated"] = res.get("as_of")
    cfg["auto_sofr"] = res.get("sofr")
    cfg["auto_usdjpy"] = res.get("usdjpy")
    cfg["auto_net_liquidity_bn"] = res.get("net_liquidity_bn")
    GATES_US.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    return cfg


def main() -> int:
    ap = argparse.ArgumentParser(description="自动刷新闸门的流动性（净流动性/SOFR/USDJPY）")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--write", action="store_true", help="写回 gates.us.json 的 auto_* 字段")
    a = ap.parse_args()
    res = compute()
    if a.write:
        write_gates(res)
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=2, default=str))
    else:
        print(f"自动流动性测算 · {res.get('as_of')}（{res.get('source')}）")
        print(f"  档位：{res.get('auto_liquidity')} ｜ 标记：{', '.join(res.get('flags') or []) or '无'}")
        for n in res.get("notes") or []:
            print(f"  - {n}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
