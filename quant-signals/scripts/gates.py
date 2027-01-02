"""宏观/情绪闸门（Gate）：把 us-market-sentiment 与 macro-liquidity 的结论
转成可执行的仓位乘数。

设计原则：
  - 这两个技能的指标（NAAIM、远期PE、SOFR、MOVE 等）需要联网检索，
    无法在纯 CLI 里自动获取 → 由 agent 每周检索后写入 config/gates.json。
  - 代码只负责"确定性地"把结论转成乘数，避免每次口径漂移。

2027-01-01 新增闸门 E：美联储定调（fed_stance = HAWKISH/NEUTRAL/DOVISH）
  → 乘数 0.85 / 1.0 / 1.05，由 macro_fed.snapshot() 自动写入（run_daily 每次覆盖）。
  12-31 NVDA 跌因主因就是纪要偏鹰 + 10y 5.21%，此前框架完全没有这一层。

用法：
    python3 gates.py                      # 查看当前闸门与乘数
    python3 gates.py --set-sentiment 3 --note "NAAIM 94、远期PE 22.8"
    python3 gates.py --set-liquidity TIGHT --note "TGA 抽水、SOFR 上行"
    python3 gates.py --reset
"""

from __future__ import annotations


# --- 跨 skill 路径引导（勿删）---
import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _bootstrap as _bs
_bs.ensure_paths("signals", _Path(__file__).resolve().parent.parent)
# --- end ---

import argparse
import json
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
CFG_DIR = BASE / "config"


def _cfg_path(market: str = "US") -> Path:
    return CFG_DIR / f"gates.{market.lower()}.json"

# 情绪警告数 → 仓位乘数（对应 us-market-sentiment 的综合评估表）
SENTIMENT_MULT = {0: 1.10, 1: 1.00, 2: 0.90, 3: 0.75, 4: 0.60, 5: 0.40}

# 流动性等级 → 仓位乘数（对应 macro-liquidity 的风险分级）
LIQUIDITY_MULT = {"AMPLE": 1.10, "NORMAL": 1.00, "TIGHT": 0.75, "CRITICAL": 0.40}

DEFAULT = {
    "sentiment_warnings": None,
    "sentiment_note": "",
    "liquidity_level": "UNKNOWN",
    "liquidity_note": "",
    "fed_stance": "UNKNOWN",
    "fed_note": "",
    "fed_updated": "",
    "updated": "",
}

# 美联储定调（2027-01-01 新增）：宏观利率层面 → 仓位乘数
# 口径：与 sentiment / liquidity 同口径相乘；HAWKISH 压制高久期成长股估值
FED_MULT = {"HAWKISH": 0.85, "NEUTRAL": 1.00, "DOVISH": 1.05}


def set_fed(stance: str, note: str = "", market: str = "US") -> dict:
    """把美联储定调写回配置文件（run_daily 每次调；有变动才落盘）。

    2027-01-01 修复：此前 run_daily 只在内存里给 gate 打 fed_stance，
    没有 save → 单独跑 gates.py 看到的是旧快照（12-02，无鹰派乘数）。
    """
    cfg = load(market)
    new_stance = str(stance or "UNKNOWN").upper()
    changed = cfg.get("fed_stance") != new_stance or cfg.get("fed_note") != note
    if changed:
        cfg["fed_stance"] = new_stance
        cfg["fed_note"] = note
        cfg["fed_updated"] = datetime.now().strftime("%Y-%m-%d %H:%M")
        # 注意：不动 updated —— 那是「人工周报（情绪/流动性）」的日期，
        # 否则过期提示会失真（今天 2027-01-01 把 2026-12-02 的周报日期冲掉）
        p = _cfg_path(market)
        p.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    return cfg

# 各市场的闸门指标说明（数据可得性不同，必须显式告知）
MARKET_GATE_HINT = {
    "US": {
        "sentiment": "NAAIM、机构配置、散户净买入、远期 P/E、对冲基金杠杆",
        "liquidity": "美联储净流动性(WALCL-TGA-RRP)、SOFR、MOVE、日元套息",
    },
    "CN": {
        "sentiment": "两融余额、北向资金、新发基金规模、换手率（无 NAAIM 等价物）",
        "liquidity": "DR007、SHIBOR、央行公开市场操作、社融增速",
    },
    "HK": {
        "sentiment": "南向资金净买入、港股通额度使用率、沽空比例",
        "liquidity": "HIBOR、港元汇率(7.75-7.85 区间)、金管局总结余",
    },
}


def load(market: str = "US") -> dict:
    p = _cfg_path(market)
    if p.exists():
        try:
            return {**DEFAULT, **json.loads(p.read_text(encoding="utf-8"))}
        except Exception:
            pass
    return dict(DEFAULT)


def save(cfg: dict, market: str = "US") -> None:
    cfg["updated"] = datetime.now().strftime("%Y-%m-%d %H:%M")
    p = _cfg_path(market)
    p.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


def _stale_days(updated: str) -> int | None:
    """人工快照多少天没更新（None = 无法解析）。"""
    try:
        dt = datetime.strptime(str(updated)[:16], "%Y-%m-%d %H:%M")
    except Exception:
        try:
            dt = datetime.strptime(str(updated)[:10], "%Y-%m-%d")
        except Exception:
            return None
    return (datetime.now() - dt).days


def evaluate(cfg: dict | None = None, market: str = "US") -> dict:
    """返回综合乘数与建议。未设置时按中性 1.0 处理，并标注 unknown。"""
    market = market.upper()
    cfg = cfg or load(market)
    w = cfg.get("sentiment_warnings")
    s_mult = SENTIMENT_MULT.get(w, 1.0) if isinstance(w, int) else 1.0
    lvl = str(cfg.get("liquidity_level", "UNKNOWN")).upper()
    l_mult = LIQUIDITY_MULT.get(lvl, 1.0)

    fed_stance = str(cfg.get("fed_stance", "UNKNOWN") or "UNKNOWN").upper()
    fed_mult = FED_MULT.get(fed_stance, 1.0)
    # 2027-01-02 修「多指标相互影响」：三者描述的是同一个宏观资金面状态
    # （情绪过热的反面=流动性偏紧=美联储偏鹰，高度相关），连乘 = 把一件事算三遍。
    # 改为「同维度取最严（min）」：0.9×0.75×0.85 从 0.57 → 0.75。
    total = round(min(s_mult, l_mult, fed_mult), 2)
    if total >= 1.05:
        stance = "可加仓"
    elif total >= 0.9:
        stance = "正常"
    elif total >= 0.6:
        stance = "减仓"
    else:
        stance = "显著降仓/空仓"

    return {
        "sentiment_warnings": w,
        "sentiment_mult": s_mult,
        "liquidity_level": lvl,
        "liquidity_mult": l_mult,
        "total_mult": total,
        "total_mult_rule": "min(情绪, 流动性, 美联储定调) —— 同维度取最严，不连乘",
        "stance": stance,
        "updated": cfg.get("updated", ""),
        "fed_stance": fed_stance,
        "fed_mult": fed_mult,
        "auto": {
            "liquidity": cfg.get("auto_liquidity"),
            "note": cfg.get("auto_liquidity_note", ""),
            "updated": cfg.get("auto_liquidity_updated", ""),
            "sofr": cfg.get("auto_sofr"),
            "usdjpy": cfg.get("auto_usdjpy"),
            "net_liquidity_bn": cfg.get("auto_net_liquidity_bn"),
        },
        "manual_updated": cfg.get("manual_updated") or cfg.get("updated", ""),
        "stale_days": _stale_days(cfg.get("manual_updated") or cfg.get("updated", "")),
        "notes": {
            "sentiment": cfg.get("sentiment_note", ""),
            "liquidity": cfg.get("liquidity_note", ""),
            "fed": cfg.get("fed_note", ""),
        },
        "unknown": (w is None) or (lvl == "UNKNOWN"),
        "market": market,
        "hint": MARKET_GATE_HINT.get(market, {}),
    }


def cap_position(base_pct: float, mult: float) -> float:
    """把战法给出的仓位百分比，按闸门乘数打折（上限 100%）。"""
    return round(min(base_pct * mult, 100.0), 1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--set-sentiment", type=int, choices=range(0, 6), help="警告指标数 0-5")
    ap.add_argument("--set-liquidity", choices=["AMPLE", "NORMAL", "TIGHT", "CRITICAL"])
    ap.add_argument("--set-fed", choices=["HAWKISH", "NEUTRAL", "DOVISH", "UNKNOWN"],
                    help="美联储定调（宏观利率闸门 E）")
    ap.add_argument("--note", default="", help="本次更新的依据（两栏共用）")
    ap.add_argument("--note-sentiment", default="", help="情绪栏依据")
    ap.add_argument("--note-liquidity", default="", help="流动性栏依据")
    ap.add_argument("--market", default="US", choices=["US", "CN", "HK"])
    ap.add_argument("--reset", action="store_true")
    ap.add_argument("--base-pct", type=float, default=None, help="配合 --base-pct 算打折后仓位")
    args = ap.parse_args()

    cfg = dict(DEFAULT) if args.reset else load(args.market)
    if args.set_sentiment is not None:
        cfg["sentiment_warnings"] = args.set_sentiment
        cfg["sentiment_note"] = args.note_sentiment or args.note
    if args.set_liquidity:
        cfg["liquidity_level"] = args.set_liquidity
        cfg["liquidity_note"] = args.note_liquidity or args.note
    if args.set_fed:
        # 单独走 set_fed：不动 updated（那是人工周报日期）
        set_fed(args.set_fed, args.note_liquidity or args.note, market=args.market)
    if args.set_sentiment is not None or args.set_liquidity or args.reset:
        save(cfg, args.market)

    r = evaluate(cfg, market=args.market)
    if args.base_pct is not None:
        r["base_pct"] = args.base_pct
        r["capped_pct"] = cap_position(args.base_pct, r["total_mult"])
    print(json.dumps(r, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
