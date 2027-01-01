#!/usr/bin/env python3
"""宏观利率与美联储定调（Macro / Fed）—— 日报的「利率环境」段

为什么要有这个模块（2027-01-01）：
  12-31 NVDA -1.33% 的主因是美联储 12 月会议纪要偏鹰（进一步加息、点阵图转鹰、
  点名 AI 资本开支风险）+ 10y 美债单日 +14bp 到 5.20%——而当时的日报/扫描里
  **完全没有利率与美联储这一层**。regime 只看 ADX/DI/ER/VIX，不看你处在什么样的
  利率/贴现率环境里。

本模块只做三件事（取数 + 确定性分类 + 建议动作），判断留给上层：
  1. 美国国债收益率曲线（财政部 CSV，`macro_client`）：10y/2y/30y/实际利率代理、
     日变动（Δbp）、10y-2y 利差
  2. 美联储「定调」状态：从金十快讯里抓最近 24-72h 的 FOMC / 纪要 / 点阵图 / 加息
     概率等关键词，按确定性规则分类 → HAWKISH / DOVISH / NEUTRAL / UNKNOWN
  3. 输出：`rates_mult`（仓位乘数，和情绪/流动性闸门同口径相乘）+ `stance` + `note`

数据边界（必须写进报告）：
  - 收益率来自财政部 CSV（TIPS 实际利率若缺失，则 10y TIPS 记 None，不做估算）
  - 金十是浏览器端接口（需 token）；拿不到就降级为 UNKNOWN，**不编造**
  - 不预测点位；只回答「利率环境对高久期资产是顺风还是逆风」

用法：
    python3 macro_fed.py                 # 快照
    python3 macro_fed.py --json          # JSON
    python3 macro_fed.py --offline       # 不联网，只用本地缓存（测试用）
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
try:
    import _bootstrap  # noqa: F401  (core 自身无上游依赖)
except Exception:
    pass

import macro_client as mc

# ---------------------------------------------------------------- 关键词规则（确定性）

# 「偏鹰 / 偏鸽」关键词：用于金十快讯分类
HAWKISH_KW = [
    "加息", "收紧", "鹰派", "继续加息", "进一步加息", "上调利率", "利率路径上移",
    "higher for longer", "hike", "hawkish", "进一步收紧", "点阵图转鹰",
    "上调中性利率", "中性利率上调", "不排除加息", "单次加息超过",
]
DOVISH_KW = [
    "降息", "鸽派", "宽松", "dovish", "cut rate", "rate cut", "降息周期",
    "暂停加息", "不再加息", "停止加息",
]
# 只认「美联储相关」的条目，避免把公司新闻算进来
FED_SCOPE_KW = [
    "美联储", "fomc", "会议纪要", "点阵图", "鲍威尔", "沃什", "加息", "降息",
    "联邦基金", "政策利率", "议息", "联邦公开市场委员会", "美债收益率",
]


def _text_has(text: str, kws: list[str]) -> bool:
    t = text.lower()
    return any(k.lower() in t for k in kws)


def _parse_ts(s: str) -> datetime | None:
    """金十时间戳 → tz-aware datetime（尽力而为）。"""
    s = str(s or "").strip()
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%m-%d %H:%M"):
        try:
            d = datetime.strptime(s, fmt)
            if d.year == 1900:
                d = d.replace(year=datetime.now().year)
            return d.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def classify_fed_items(items: list[dict], hours: int = 72) -> dict:
    """把金十快讯里「美联储相关」条目分类成定调。

    items: [{time, content}]
    返回 {stance, bullets, note, n, as_of, dates}
    """
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=hours)
    picked = []
    for it in items or []:
        txt = str(it.get("content") or it.get("title") or "").strip()
        if not txt or not _text_has(txt, FED_SCOPE_KW):
            continue
        dt = _parse_ts(it.get("time") or "")
        if dt is not None and dt < cutoff:
            continue
        picked.append((dt, txt))
    picked.sort(key=lambda x: x[0] or datetime.min.replace(tzinfo=timezone.utc), reverse=True)

    hawk = [t for _, t in picked if _text_has(t, HAWKISH_KW)]
    dove = [t for _, t in picked if _text_has(t, DOVISH_KW)]
    if len(hawk) > len(dove) and hawk:
        stance = "HAWKISH"
    elif len(dove) > len(hawk) and dove:
        stance = "DOVISH"
    elif hawk or dove:
        stance = "NEUTRAL"
    else:
        stance = "UNKNOWN"

    # 要点只留「美联储政策本身」：政策决议/纪要/点阵图/利率路径/CME 概率。
    # 排除：券商观点（德银/巴克莱…）、房贷利率、大宗/股市热图等周边新闻
    def _one(t: str) -> str:
        return " ".join(str(t).split())[:150]
    is_fed_policy = re.compile(
        r"美联储|fomc|联邦公开市场委员会|会议纪要|点阵图|联邦基金|政策利率|中性利率|"
        r"cmi|CME.{0,6}美联储观察|加息概率|降息概率")
    peripheral = re.compile(r"房贷|抵押贷款|券商|德银|巴克莱|高盛观点|热图|股市|大宗|金价|油价|铜价|"
                            r"净多单|净空单|晴雨表|数据库|订阅|欢迎前往|点击阅读|点击查看")
    tops = [(dt, t) for dt, t in picked
            if is_fed_policy.search(t) and not peripheral.search(t)
            and len(t) <= 400
            and any(k in t for k in ("加息", "降息", "鹰派", "鸽派", "会议纪要", "点阵图",
                                      "利率路径", "中性利率", "议息", "维持利率", "概率"))]
    # 不够 3 条时按时间补（仍要求 policy 命中）
    rest = [(dt, t) for dt, t in picked
            if (dt, t) not in tops and is_fed_policy.search(t) and not peripheral.search(t)
            and len(t) <= 400]
    chosen = (tops + rest)[:5]
    bullets = [_one(t) for _, t in chosen]
    dates = [dt.strftime("%m-%d %H:%M") for dt, _ in chosen if dt is not None]
    if stance == "UNKNOWN":
        note = f"近 {hours}h 未取到美联储相关快讯（可能接口不可达），按中性处理"
    else:
        note = f"近 {hours}h 美联储相关快讯 {len(picked)} 条：偏鹰 {len(hawk)} / 偏鸽 {len(dove)}"
    return {"stance": stance, "bullets": bullets, "note": note,
            "n": len(picked), "dates": dates, "as_of": now.strftime("%Y-%m-%d %H:%M")}


_CME_RE = re.compile(r"美联储(\d{1,2})月.{0,30}?加息(\d{1,2})个基点的概率为(\d+(?:\.\d+)?)%")
_CME_RE2 = re.compile(r"美联储(\d{1,2})月.{0,30}?维持利率不变的概率为(\d+(?:\.\d+)?)%")


def extract_cme_prob(items: list[dict], hours: int = 72) -> dict:
    """从金十快讯里抓 CME「美联储观察」的概率（最近一条）。"""
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=hours)
    best = {}
    for it in items or []:
        txt = " ".join(str(it.get("content") or "").split())
        dt = _parse_ts(it.get("time") or "")
        if dt is not None and dt < cutoff:
            continue
        m = _CME_RE.search(txt)
        if m:
            key = f"{m.group(1)}月"
            best.setdefault(key, {}).update(
                {"month": m.group(1), "hike_bp": int(m.group(2)),
                 "hike_prob_pct": float(m.group(3))})
        m2 = _CME_RE2.search(txt)
        if m2:
            key = f"{m2.group(1)}月"
            best.setdefault(key, {}).setdefault("month", m2.group(1))
            best[key]["hold_prob_pct"] = float(m2.group(2))
    return best


def rates_mult_from_stance(stance: str) -> float:
    """美联储定调 → 仓位乘数（与 gates 的情绪/流动性同口径）。"""
    return {"HAWKISH": 0.85, "DOVISH": 1.05, "NEUTRAL": 1.0}.get(stance, 1.0)


# ---------------------------------------------------------------- 收益率快照

def _yield_curve_now() -> dict:
    """取当年（或上一年）国债收益率曲线，返回最新行与日变动（bp）。"""
    import pandas as pd

    for year in (datetime.now().year, datetime.now().year - 1):
        try:
            df = mc.yield_curve(year)
        except Exception:
            df = None
        if df is None or len(df) == 0:
            continue
        s = mc.summarize_yield(df)
        out = {"date": s.get("date"), "curve": {k: s[k] for k in mc.TENORS if k in s}}
        if len(df) >= 2:
            prev = df.iloc[-2]
            chg = {}
            for k in ("10y", "2y", "30y", "3m"):
                if k in df.columns and pd.notna(df.iloc[-1].get(k)) and pd.notna(prev.get(k)):
                    chg[k] = round((float(df.iloc[-1][k]) - float(prev[k])) * 100, 1)
            out["chg_bp"] = chg
        if "10y" in s:
            out["spread_10y_2y"] = s.get("spread_10y_2y")
        return out
    return {}


def _try_jin10_flash() -> list[dict]:
    try:
        import jin10_client as j10
        if not j10.available():
            return []
        items = j10.search_flash("美联储", limit=120)
        return [{"time": it.get("time") or it.get("show_time") or "",
                 "content": it.get("content") or it.get("title") or ""} for it in items]
    except Exception:
        return []


# ---------------------------------------------------------------- 主入口

def snapshot(offline: bool = False, hours: int = 72) -> dict:
    """一次性拿「利率 + 美联储定调」快照。

    返回字段（缺的写 None/UNKNOWN，不编）：
      date / curve / chg_bp / spread_10y_2y / fed{stance,bullets,note,n} / rates_mult
    """
    y = {}
    if not offline:
        try:
            y = _yield_curve_now()
        except Exception:
            y = {}
    items = [] if offline else _try_jin10_flash()
    fed = classify_fed_items(items, hours=hours)
    cme = extract_cme_prob(items, hours=hours)
    mult = rates_mult_from_stance(fed["stance"])
    return {
        "date": y.get("date"),
        "curve": y.get("curve") or {},
        "chg_bp": y.get("chg_bp") or {},
        "spread_10y_2y": y.get("spread_10y_2y"),
        "fed": fed,
        "cme": cme,
        "rates_mult": mult,
        "available": bool(y) or fed["stance"] != "UNKNOWN",
    }


def summarize(snap: dict) -> str:
    """一行摘要（给终端/日报用）。"""
    if not snap or not snap.get("available"):
        return "⚠️ 利率/美联储数据不可用（按中性 ×1.0）"
    c = snap.get("curve") or {}
    ch = snap.get("chg_bp") or {}
    parts = []
    if c.get("10y") is not None:
        seg = f"10y {c['10y']:.2f}%"
        if "10y" in ch:
            seg += f"（{ch['10y']:+.0f}bp）"
        parts.append(seg)
    if c.get("2y") is not None:
        parts.append(f"2y {c['2y']:.2f}%")
    if c.get("30y") is not None:
        parts.append(f"30y {c['30y']:.2f}%")
    fed = snap.get("fed") or {}
    st = {"HAWKISH": "偏鹰", "DOVISH": "偏鸽", "NEUTRAL": "中性"}.get(fed.get("stance"), "未知")
    parts.append(f"美联储定调 {st}（×{snap.get('rates_mult', 1.0)}）")
    return " ｜ ".join(parts)


def render_markdown(snap: dict) -> str:
    """日报用 Markdown 段。"""
    if not snap or not snap.get("available"):
        return ("⚠️ **利率/美联储数据不可用**（国债收益率与金十快讯均未取到，"
                "按中性 ×1.0 处理；补齐命令：`python3 quant-core/scripts/macro_client.py yields`）")
    c = snap.get("curve") or {}
    ch = snap.get("chg_bp") or {}
    L = []
    L.append(f"**数据日**：{snap.get('date') or '—'}")
    curve = []
    for k in ("10y", "2y", "30y", "3m"):
        if c.get(k) is not None:
            seg = f"{k} {c[k]:.2f}%"
            if k in ch:
                seg += f"（{ch[k]:+.0f}bp）"
            curve.append(seg)
    if curve:
        L.append("- 收益率曲线：" + " ｜ ".join(curve))
    if snap.get("spread_10y_2y") is not None:
        L.append(f"- 10y−2y 利差：{snap['spread_10y_2y']:+.2f}pp")
    fed = snap.get("fed") or {}
    st = {"HAWKISH": "偏鹰 HAWKISH", "DOVISH": "偏鸽 DOVISH",
          "NEUTRAL": "中性 NEUTRAL"}.get(fed.get("stance"), "未知 UNKNOWN")
    L.append(f"- 美联储定调：**{st}**（利率乘数 ×{snap.get('rates_mult', 1.0)}）")
    cme = snap.get("cme") or {}
    if cme:
        seg = []
        for k, v in list(cme.items())[:3]:
            if v.get("hike_prob_pct") is not None:
                seg.append(f"{k}加息{v['hike_bp']}bp {v['hike_prob_pct']:.0f}%")
            elif v.get("hold_prob_pct") is not None:
                seg.append(f"{k}不变 {v['hold_prob_pct']:.0f}%")
        if seg:
            L.append("- CME 利率概率：" + " ｜ ".join(seg))
    L.append(f"- 依据：{fed.get('note', '')}")
    for b in (fed.get("bullets") or [])[:3]:
        L.append(f"  - {b}")
    return "\n".join(L)


def main() -> int:
    ap = argparse.ArgumentParser(description="宏观利率与美联储定调（日报「利率环境」段）")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--offline", action="store_true", help="不联网（只用上次缓存/空）")
    ap.add_argument("--hours", type=int, default=72, help="快讯回看小时数")
    a = ap.parse_args()
    snap = snapshot(offline=a.offline, hours=a.hours)
    if a.json:
        print(json.dumps(snap, ensure_ascii=False, indent=2, default=str))
    else:
        print(summarize(snap))
        print()
        print(render_markdown(snap))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
