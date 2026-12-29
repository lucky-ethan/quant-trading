#!/usr/bin/env python3
"""决策日志 + 事后对账（Journal）

为什么需要：行业里做得好的 AI 股票系统都有一个闭环——
**做出判断时就写下「标的/方向/周期/入场/止损/证伪」，到期后用真实行情对账**。
TradingAgents 把它做成 trading_memory.md 的「反思」，AlphaChain 做成「决策跟踪与战绩榜」。
没有这一步，AI 只会「每次都说得很有道理」，永远不知道自己错在哪。

和 lesson.py 的区别：
  lesson = 提炼出来的可复用规律（经验）；
  journal = 一笔一笔带时间戳的原始判断，到期自动打胜率。

落库方式（2026-12-29 观点卡）：**纯文本，不需要数据库**——
  decisions.jsonl 一行一条记录；观点卡原文副本存 journal/cards/<id>_<SYMBOL>.md。
  journal.py add --from-card card.md   解析观点卡（validate_report --profile thesis 那份）→ 落库
  记录里额外保存：consensus（分歧点）/ catalyst（催化剂）/ probability（主观胜率）/ odds（盈亏比）
  / position_pct（仓位%）/ confidence（⚠️/❓/✅）；对账时用 probability 算概率校准（Brier）。

用法：
    # 记一笔（短线/波段都可以）
    python3 journal.py add --symbol NVDA.US --direction long --setup pullback \
        --horizon 5 --entry 141.22 --stop 127.07 --target 155.37 \
        --thesis "两日 +19.4% 后 RSI2 回到 92，等回踩" --invalidation "收盘跌破 130.4"

    # 从观点卡落库（文档 → 日志，自动复制卡片副本）
    python3 journal.py add --from-card ~/work/AI量化/个股分析/nvda-thesis-20261229.md

    python3 journal.py list                 # 全部
    python3 journal.py list --open          # 未对账
    python3 journal.py review               # 对已到期的做对账（拉真实行情）
    python3 journal.py stats                # 按 setup 汇总胜率/平均收益/超额/概率校准 Brier
    python3 journal.py report               # 归因报告（Markdown → journal/reports/attribution-YYYYMMDD.md）

    # 执行三态（2026-12-30）：开卡之后到底做没做、现在离止损/目标多远
    python3 journal.py track                # 每天：现价 / 是否进入区间 / 距止损·目标 / 已过 N 交易日
    python3 journal.py fill <id> --entry 134.5 --shares 10   # 实际入场（之后按入场日起算持有期）
    python3 journal.py cancel <id> --reason "未回踩"         # 放弃（不进统计）
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
SKILL_ROOT = HERE.parent
CFG_PATH = SKILL_ROOT / "config" / "paths.json"

# --- 跨 skill 路径引导（勿删）---
import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _bootstrap as _bs
_bs.ensure_paths("history", _Path(__file__).resolve().parent.parent)
# --- end ---


def load_cfg() -> dict:
    return json.loads(CFG_PATH.read_text(encoding="utf-8"))


def journal_dir() -> Path:
    cfg = load_cfg()
    root = Path(cfg["root"]).expanduser()
    d = root / cfg.get("dirs", {}).get("journal", "journal")
    d.mkdir(parents=True, exist_ok=True)
    return d


def journal_path() -> Path:
    return journal_dir() / "decisions.jsonl"


def _load() -> list[dict]:
    p = journal_path()
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


def _save(rows: list[dict]) -> None:
    journal_path().write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + ("\n" if rows else ""),
        encoding="utf-8")


def cards_dir() -> Path:
    d = journal_dir() / "cards"
    d.mkdir(parents=True, exist_ok=True)
    return d


def add(rec: dict) -> dict:
    rows = _load()
    now = datetime.now(ZoneInfo("Asia/Shanghai"))
    rid = rec.setdefault("id", f"J{now:%Y%m%d-%H%M%S}")
    rec.setdefault("created", now.strftime("%Y-%m-%d %H:%M"))
    rec.setdefault("status", "open")
    rec.setdefault("benchmark", "SPY.US")
    for k in ("direction", "setup", "symbol", "horizon"):
        if not rec.get(k):
            raise ValueError(f"缺少必填字段：{k}")
    p = rec.get("probability")
    if p is not None:
        p = float(p)
        if not (0 < p <= 1):
            raise ValueError(f"probability 必须在 (0,1]（45% 写 0.45）：{p}")
        rec["probability"] = round(p, 4)
    pp = rec.get("position_pct")
    if pp is not None:
        pp = float(pp)
        if not (0 <= pp <= 100):
            raise ValueError(f"position_pct 应在 0–100：{pp}")
        rec["position_pct"] = round(pp, 3)
    # 观点卡原文归档：journal/cards/<id>_<SYMBOL>.md（纯文本，可 grep / git）
    card = rec.pop("card", None)
    if card:
        src = Path(str(card)).expanduser()
        if not src.exists():
            raise ValueError(f"找不到观点卡文件：{src}")
        dest = cards_dir() / f"{rid}_{str(rec['symbol']).replace('.', '_')}.md"
        shutil.copy2(src, dest)
        rec["card_path"] = str(dest)
    rows.append(rec)
    _save(rows)
    return rec


# ---------------------------------------------------------------- 执行三态：fill / cancel / track（2026-12-30）

def _find(rows: list[dict], rid: str) -> dict:
    r = next((x for x in rows if x.get("id") == rid), None)
    if r is None:
        raise ValueError(f"找不到记录 {rid}")
    return r


def fill(rid: str, entry: float | None = None, shares: float | None = None,
         date_s: str | None = None) -> dict:
    """记录「实际入场」：带 filled / filled_at / entry_actual。之后 review 按入场日起算持有期。"""
    rows = _load()
    r = _find(rows, rid)
    if r.get("status") != "open":
        raise ValueError(f"只有 open 的记录能 fill（当前 {r.get('status')}）")
    now = datetime.now(ZoneInfo("Asia/Shanghai"))
    px = float(entry) if entry is not None else r.get("entry")
    if not px or px <= 0:
        raise ValueError("需要 --entry 或原记录里有 entry")
    r["filled"] = True
    r["filled_at"] = date_s or now.strftime("%Y-%m-%d")
    r["entry_actual"] = round(px, 4)
    if shares is not None:
        r["shares"] = shares
    _save(rows)
    return r


def cancel(rid: str, reason: str = "", date_s: str | None = None) -> dict:
    """放弃这张卡（未入场 / 过期不候）：status=cancelled，不进 stats。"""
    rows = _load()
    r = _find(rows, rid)
    if r.get("status") != "open":
        raise ValueError(f"只有 open 的记录能 cancel（当前 {r.get('status')}）")
    now = datetime.now(ZoneInfo("Asia/Shanghai"))
    r["status"] = "cancelled"
    r["cancel_reason"] = reason
    r["cancelled_at"] = date_s or now.strftime("%Y-%m-%d")
    _save(rows)
    return r


def track(today: str | None = None, prices: dict | None = None) -> list[dict]:
    """持有期跟踪（每天跑）：对 open 的卡算 现价 / 是否进入入场区间 / 距止损 / 距目标 / 已过交易日。

    prices: 调试/测试用 {symbol: price}，给了就不拉行情（此时 td_held 为 None）。
    """
    rows = _load()
    today = today or datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d")
    out: list[dict] = []
    p = None
    df_cache: dict = {}
    if prices is None:
        from data_adapter import completed_bars, get_provider
        p = get_provider()
    for r in rows:
        if r.get("status") != "open":
            continue
        sym = r["symbol"]
        close, td_held = None, None
        if prices is not None:
            close = prices.get(sym)
        else:
            if sym not in df_cache:
                df_cache[sym] = completed_bars(p.kline(sym, "day", 200))
            df = df_cache[sym]
            close = float(df["close"].iloc[-1])
            base = str(r.get("filled_at") or r.get("created"))[:10]
            idxs = [str(x)[:10] for x in df.index]
            td_held = sum(1 for x in idxs if base < x <= today)
        entry = r.get("entry_actual") if r.get("filled") else r.get("entry")
        hi = r.get("entry_high") or entry
        stop, target = r.get("stop"), r.get("target")
        h = int(r.get("horizon", 5))
        sign = 1 if r.get("direction") == "long" else -1
        d = {"id": r.get("id"), "symbol": sym, "direction": r.get("direction"),
             "setup": r.get("setup"), "filled": bool(r.get("filled")),
             "close": close, "entry": entry, "entry_high": hi,
             "stop": stop, "target": target, "horizon": h,
             "td_held": td_held,
             "td_left": (max(h - td_held, 0) if td_held is not None else None)}
        if close is not None and entry:
            d["unrealized_pct"] = round((close / float(entry) - 1) * 100 * sign, 2)
            if stop:
                d["dist_stop_pct"] = round((close - float(stop)) / close * 100 * sign, 1)
                d["near_stop"] = bool(0 < d["dist_stop_pct"] <= 3)
                d["hit_stop"] = bool(d["dist_stop_pct"] <= 0)
            if target:
                d["dist_target_pct"] = round((float(target) / close - 1) * 100 * sign, 1)
                d["hit_target"] = bool(d["dist_target_pct"] <= 0)
            lo = float(entry)
            hi_f = float(hi)
            d["in_entry_zone"] = bool(lo <= close <= hi_f)
            if close > hi_f:
                d["to_entry_pct"] = round((hi_f / close - 1) * 100, 1)   # 负数 = 还需跌多少到入场上沿
            elif close < lo:
                d["to_entry_pct"] = round((lo / close - 1) * 100, 1)
            else:
                d["to_entry_pct"] = 0.0
        out.append(d)
    return out


def format_track(items: list[dict], today: str | None = None) -> str:
    if not items:
        return "（没有 open 的观点）"
    L = [f"📌 持有期跟踪 · {today or datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y-%m-%d')}"
         f"（{len(items)} 张 open）"]
    for d in items:
        head = f"  {d['id']} {d['symbol']} {d['direction']} {d['setup']} ｜ "
        if d.get("close") is None:
            L.append(head + "行情未取到")
            continue
        seg = [f"现价 {d['close']}"]
        if d.get("hit_stop"):
            seg.append("🚫 已触止损")
        elif d.get("hit_target"):
            seg.append("🎯 已到目标")
        elif d.get("filled"):
            seg.append(f"已入场 @{d['entry']}（浮盈 {d.get('unrealized_pct', 0):+.1f}%）")
        elif d.get("in_entry_zone"):
            seg.append(f"✅ 进入入场区间 {d['entry']}–{d['entry_high']}（未记录 fill）")
        else:
            seg.append(f"未入场（距区间 {d.get('to_entry_pct', 0):+.1f}%）")
        if d.get("dist_stop_pct") is not None:
            seg.append(f"距止损 {d['dist_stop_pct']:+.1f}%" + ("  ⚠️接近" if d.get("near_stop") else ""))
        if d.get("dist_target_pct") is not None:
            seg.append(f"距目标 {d['dist_target_pct']:+.1f}%")
        if d.get("td_held") is not None:
            seg.append(f"已过 {d['td_held']}/{d['horizon']} 交易日（剩 {d['td_left']}）")
        L.append(head + " ｜ ".join(seg))
    L.append("  ↑ 只是位置事实；fill / cancel 由你确认：journal.py fill <id> --entry <价> ｜ journal.py cancel <id>")
    return "\n".join(L)


# ---------------------------------------------------------------- 观点卡解析（落文档 → 落库）

def _sec(text: str, name: str) -> str:
    """取 `## <name>` 章节正文（到下一个 ## 或文末）。"""
    m = re.search(rf"^##\s+{re.escape(name)}.*?$(.*?)(?=^##\s|\Z)", text, re.M | re.S)
    return m.group(1).strip() if m else ""


def _num(text: str, pat: str) -> float | None:
    m = re.search(pat, text)
    try:
        return float(m.group(1)) if m else None
    except (TypeError, ValueError):
        return None


def parse_card(text: str) -> dict:
    """把一份观点卡（references/thesis-card.md 格式）解析成 journal 记录。

    识别字段：方向 / 周期或有效期 / 入场 / 止损 / 目标 / 盈亏比 / 主观胜率 / 仓位；
    整段文本写进 thesis（一句话观点）/ consensus（分歧点）/ catalyst（催化剂）/
    invalidation（证伪条件）。解析不到方向 → ValueError（不做/观察不落库）。
    """
    t = text or ""
    view = _sec(t, "一句话观点")
    dir_txt = ""
    m = re.search(r"\*\*方向\*\*[：:]\s*([^\n]+)", t)
    if m:
        dir_txt = m.group(1)
    else:
        dir_txt = view.split("\n")[0] if view else ""
    if "做空" in dir_txt or "看空" in dir_txt or "偏空" in dir_txt:
        direction = "short"
    elif "做多" in dir_txt or "看多" in dir_txt or "偏多" in dir_txt:
        direction = "long"
    elif "不做" in dir_txt or "空仓" in dir_txt:
        raise ValueError("观点是「不做/空仓」，无需落库（写入 lesson 或留日报即可）")
    else:
        raise ValueError(f"解析不到方向（做多/做空/观望偏多…）：{dir_txt[:40]!r}")

    sym_m = re.search(r"([A-Za-z0-9.\-]+\.(?:US|HK|SH|SZ))", t.split("\n")[0])
    symbol = sym_m.group(1).upper() if sym_m else ""
    if not symbol:
        raise ValueError("观点卡标题里找不到标的代码（如 # 观点卡 · NVDA.US · 2026-12-29）")

    horizon = _num(t, r"有效期[：:]\s*(\d+)\s*个?\s*交易日") or _num(t, r"周期\*\*[：:]\s*(\d+)\s*个?\s*交易日")
    prob = _num(t, r"(?:主观胜率|胜率)[：:]\s*(\d+(?:\.\d+)?)\s*%")
    pos = _num(t, r"仓位[：:][^\d\n]{0,6}(\d+(?:\.\d+)?)\s*%")
    conf_m = re.search(r"置信度[：:]\s*([^｜|\n]+)", t)

    em = re.search(r"入场[：:]\s*([\d.]+)\s*[–\-—~至到]\s*([\d.]+)", t)
    return {
        "symbol": symbol,
        "direction": direction,
        "setup": "thesis",
        "horizon": int(horizon) if horizon else 5,
        "entry": _num(t, r"入场[：:]\s*([\d.]+)"),
        "entry_high": float(em.group(2)) if em else None,
        "stop": _num(t, r"止损[：:]\s*([\d.]+)"),
        "target": _num(t, r"目标[：:]\s*([\d.]+)"),
        "odds": _num(t, r"盈亏比[：:]\s*([\d.]+)"),
        "probability": round(prob / 100, 4) if prob is not None else None,
        "position_pct": pos,
        "confidence": conf_m.group(1).strip() if conf_m else "",
        "thesis": view.replace("\n", " ").strip()[:600],
        "consensus": _sec(t, "分歧点")[:800],
        "catalyst": _sec(t, "催化剂")[:600],
        "invalidation": _sec(t, "证伪条件")[:400],
        "source": "thesis-card",
    }


def _next_trading_day_index(df, start_date: str, n: int) -> int | None:
    """从 start_date 起往后数 n 个交易日，返回该行序号（越界返回最后一个）"""
    import pandas as pd
    idx = [str(x)[:10] for x in df.index]
    try:
        s = idx.index(start_date[:10])
    except ValueError:
        s = sum(1 for x in idx if x < start_date[:10])
    if s >= len(idx):
        return None
    return min(s + n, len(df) - 1)


def review(today: str | None = None) -> list[dict]:
    """对已到期的决策做对账：算收益、超额、是否先触止损/目标、胜率。"""
    from data_adapter import completed_bars, get_provider

    rows = _load()
    p = get_provider()
    today = today or datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d")
    kls: dict[str, "object"] = {}
    changed = False
    for r in rows:
        if r.get("status") != "open":
            continue
        sym = r["symbol"]
        if sym not in kls:
            kls[sym] = completed_bars(p.kline(sym, "day", 400))
        df = kls[sym]
        # 已记录实际入场 → 持有期从入场日起算；否则从建卡日起算
        created = str(r.get("filled_at") or r.get("created", ""))[:10]
        h = int(r.get("horizon", 5))
        # 到期判断：起点之后第 h 个交易日已经收盘
        idx = _next_trading_day_index(df, created, h)
        if idx is None:
            continue
        exit_date = str(df.index[idx])[:10]
        if exit_date >= today:
            continue  # 还没到期

        # 入场价：已 fill 用 entry_actual → 有 entry 用 entry → 否则用信号日收盘
        entry = r.get("entry_actual") if r.get("filled") else r.get("entry")
        if entry is None:
            entry = float(df["close"].iloc[idx - h]) if idx - h >= 0 else None
        if entry is None:
            continue
        window = df.iloc[max(0, idx - h + 1):idx + 1]
        stop = r.get("stop")
        target = r.get("target")
        hit_stop = bool(stop and (window["low"].values <= float(stop)).any())
        hit_target = bool(target and (window["high"].values >= float(target)).any())

        exit_px = float(df["close"].iloc[idx])
        sign = 1.0 if r.get("direction") == "long" else -1.0
        ret = (exit_px / float(entry) - 1) * 100 * sign
        # 基准同期收益
        bench = r.get("benchmark", "SPY.US")
        if bench not in kls:
            try:
                kls[bench] = completed_bars(p.kline(bench, "day", 400))
            except Exception:
                kls[bench] = None
        alpha = None
        bdf = kls.get(bench)
        if bdf is not None:
            bi = _next_trading_day_index(bdf, created, h)
            b_start = _next_trading_day_index(bdf, created, 0)
            if bi is not None and b_start is not None and b_start < len(bdf):
                alpha = round(((1 + ret / 100) / (float(bdf["close"].iloc[bi]) / float(bdf["close"].iloc[b_start])) - 1) * 100, 2)

        if hit_stop and hit_target:
            exit_reason = "both(先触哪个未知)"
        elif hit_stop:
            exit_reason = "stop"
        elif hit_target:
            exit_reason = "target"
        else:
            exit_reason = "time"
        r.update({
            "status": "reviewed",
            "exit_date": exit_date,
            "exit_px": round(exit_px, 2),
            "ret_pct": round(ret, 2),
            "alpha_pct": alpha,
            "hit_stop": hit_stop,
            "hit_target": hit_target,
            "outcome": "win" if ret > 0 else "loss",
            "exit_reason": exit_reason,          # stop / target / time —— 归因第一层
            "direction_right": bool(ret > 0),
        })
        changed = True
    if changed:
        _save(rows)
    return [r for r in rows if r.get("status") == "reviewed"]


def _finalize(b: dict) -> dict:
    b["win_rate"] = round(b["wins"] / b["n"] * 100, 1) if b["n"] else 0
    b["avg_ret"] = round(b["ret"] / b["n"], 2) if b["n"] else 0
    b["avg_alpha"] = round(b["alpha"] / b["alpha_n"], 2) if b["alpha_n"] else None
    # 概率校准：Brier = mean((主观胜率 − 实际输赢)^2)；越低越准（0.25 ≈ 无信息）
    b["brier"] = round(b["brier_sum"] / b["n_prob"], 3) if b["n_prob"] else None
    for k in ("ret", "alpha", "brier_sum"):
        b.pop(k, None)
    return b


def stats() -> dict:
    """按 setup 汇总 + __overall__ 总账：胜率 / 平均收益 / 超额 / 概率校准 Brier。"""
    rows = _load()
    out: dict[str, dict] = {}

    def bump(b: dict, r: dict) -> None:
        b["n"] += 1
        b["wins"] += 1 if r.get("ret_pct", 0) > 0 else 0
        b["ret"] += r.get("ret_pct", 0.0)
        if r.get("alpha_pct") is not None:
            b["alpha"] += r["alpha_pct"]
            b["alpha_n"] += 1
        p = r.get("probability")
        if p is not None:
            y = 1.0 if r.get("ret_pct", 0) > 0 else 0.0
            b["brier_sum"] += (float(p) - y) ** 2
            b["n_prob"] += 1

    def blank() -> dict:
        return {"n": 0, "wins": 0, "ret": 0.0, "alpha": 0.0, "alpha_n": 0,
                "brier_sum": 0.0, "n_prob": 0}

    overall = blank()
    for r in rows:
        if r.get("status") != "reviewed":
            continue
        bump(out.setdefault(r.get("setup", "unknown"), blank()), r)
        bump(overall, r)
    if not overall["n"]:
        return {}
    out = {k: _finalize(b) for k, b in out.items()}
    out["__overall__"] = _finalize(overall)
    return out


def report(out_dir: Path | None = None, today: str | None = None) -> tuple[Path, str]:
    """归因报告（Markdown，2026-12-29 新增）——纯文本，落 journal/reports/attribution-<日期>.md。

    回答「我的判断错在哪」：按 setup 的胜率/超额、退出原因分布（止损/目标/时间）、
    概率校准（主观胜率 vs 实际胜率 + Brier）、最差/最好各 3 笔（带 thesis 摘要）。
    """
    rows_all = _load()
    reviewed = [r for r in rows_all if r.get("status") == "reviewed"]
    n_open = len(rows_all) - len(reviewed)
    today = today or datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d")
    st = stats()
    ov = st.pop("__overall__", {}) or {}

    L = [f"# 决策日志归因报告 · {today}", "",
         f"> 来源：`{journal_path()}` ｜ 已对账 {len(reviewed)} 条 ｜ 未对账 {n_open} 条", ""]
    if not reviewed:
        L += ["还没有已对账的决策：先用 `journal.py add ...`（或 `--from-card`）落库，"
              "到期后 `journal.py review` 拉真实行情对账。", ""]
    else:
        L += ["## 总览", "", "| 指标 | 值 |", "|---|---|",
              f"| 已对账 | {ov['n']} |",
              f"| 胜率 | {ov['win_rate']}% |",
              f"| 平均收益 | {ov['avg_ret']:+.2f}% |",
              f"| 平均超额（vs 基准） | {ov['avg_alpha']}% |"]
        prob_rows = [r for r in reviewed if r.get("probability") is not None]
        avg_p = (sum(float(r["probability"]) for r in prob_rows) / len(prob_rows)
                 if prob_rows else None)
        L.append(f"| 概率校准 Brier | {ov['brier']}（n={ov['n_prob']}） |"
                 if ov.get("brier") is not None else "| 概率校准 Brier | 无（记录没填主观胜率） |")
        L.append("")

        L += ["## 按 setup", "", "| setup | n | 胜率 | 平均收益 | 平均超额 | Brier |", "|---|---|---|---|---|---|"]
        for k, b in st.items():
            alp = f"{b['avg_alpha']}%" if b["avg_alpha"] is not None else "n/a"
            L.append(f"| {k} | {b['n']} | {b['win_rate']}% | {b['avg_ret']:+.2f}% | {alp} | "
                     f"{b['brier'] if b.get('brier') is not None else 'n/a'} |")
        L.append("")

        L += ["## 退出原因（第一层归因）", "", "| 退出 | 笔数 | 占比 |", "|---|---|---|"]
        reasons: dict[str, int] = {}
        for r in reviewed:
            k = r.get("exit_reason", "unknown")
            reasons[k] = reasons.get(k, 0) + 1
        for k, n in sorted(reasons.items(), key=lambda kv: -kv[1]):
            L.append(f"| {k} | {n} | {round(n / len(reviewed) * 100, 1)}% |")
        L.append("")

        L += ["## 概率校准", ""]
        if avg_p is not None:
            diff = (avg_p * 100) - ov["win_rate"]
            bias = "高估" if diff > 0 else ("低估" if diff < 0 else "持平")
            L.append(f"- 主观胜率均值 {avg_p * 100:.1f}% vs 实际胜率 {ov['win_rate']}%（n={len(prob_rows)}）"
                     f" → {bias} {abs(diff):.1f}pp")
            if ov.get("brier") is not None:
                L.append(f"- Brier {ov['brier']}（0.25 ≈ 无信息；越低说明主观概率越准）")
        else:
            L.append("- 记录里没有 `probability`（主观胜率）→ 无法算校准；观点卡落库会自动带上")
        L.append("")

        def _line(r: dict) -> str:
            th = str(r.get("thesis") or "")[:70].replace("\n", " ")
            alp = f"{r['alpha_pct']}%" if r.get("alpha_pct") is not None else "n/a"
            return (f"- `{r.get('id', '')}` {r.get('symbol', '')} {r.get('direction', '')} "
                    f"{r.get('setup', '')} ｜ ret {r.get('ret_pct')}% · 超额 {alp} · "
                    f"exit={r.get('exit_reason', 'n/a')} ｜ {th}")

        by_ret = sorted(reviewed, key=lambda r: r.get("ret_pct", 0.0))
        L += ["## 最差 3 笔", ""] + ([_line(r) for r in by_ret[:3]] or ["- 无"]) + [""]
        L += ["## 最好 3 笔", ""] + ([_line(r) for r in list(reversed(by_ret))[:3]] or ["- 无"]) + [""]

        L += ["## 样本与提示（确定性判断，不做投资建议）", ""]
        if ov["n"] < 30:
            L.append(f"- 已对账 n={ov['n']} < 30：只够看方向，**不足以判定任何 setup 有效**（证据台账门槛 n≥30）")
        weak = [k for k, b in st.items() if b["n"] >= 10 and b["win_rate"] < 50 and (b["avg_alpha"] or 0) < 0]
        if weak:
            L.append("- 样本 ≥10 且 胜率<50%、超额<0 的 setup：" + "、".join(weak) + " → 暂停使用，回炉验证")
        if ov.get("brier") is not None and ov.get("n_prob", 0) >= 10 and ov["brier"] > 0.25:
            L.append("- Brier > 0.25：主观胜率没有区分度（或系统性偏离），先不要把'我觉得 60% 胜率'当依据")
        if not L[-1].startswith("- "):
            L.append("- 继续攒样本；每笔观点卡都落库，到期自动对账")
        L.append("")

    text = "\n".join(L)
    d = Path(out_dir) if out_dir else (journal_dir() / "reports")
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"attribution-{today.replace('-', '')}.md"
    path.write_text(text, encoding="utf-8")
    return path, text


def main():
    ap = argparse.ArgumentParser(description="决策日志 + 事后对账")
    sub = ap.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("add", help="记一笔决策（或用 --from-card 从观点卡落库）")
    a.add_argument("--symbol", default=None)
    a.add_argument("--direction", default=None, choices=["long", "short"])
    a.add_argument("--setup", default=None, help="pullback / breakout / turtle / thesis ...")
    a.add_argument("--horizon", type=int, default=None, help="持有期（交易日）")
    a.add_argument("--entry", type=float, default=None)
    a.add_argument("--stop", type=float, default=None)
    a.add_argument("--target", type=float, default=None)
    a.add_argument("--target-1r", type=float, default=None, dest="target_1r")
    a.add_argument("--shares", type=int, default=None)
    a.add_argument("--thesis", default="")
    a.add_argument("--invalidation", default="")
    a.add_argument("--benchmark", default="SPY.US")
    a.add_argument("--from-card", dest="from_card", default=None,
                   help="从观点卡 Markdown 落库（references/thesis-card.md 格式，自动归档卡片副本）")
    a.add_argument("--consensus", default="", help="分歧点：共识 vs 我的不同")
    a.add_argument("--catalyst", default="", help="催化剂与时间窗")
    a.add_argument("--probability", type=float, default=None, help="主观胜率（0.45 = 45%%）")
    a.add_argument("--odds", type=float, default=None, help="盈亏比")
    a.add_argument("--position-pct", type=float, default=None, dest="position_pct", help="仓位%%（观点仓 ≤1）")
    a.add_argument("--confidence", default="", help="⚠️ 初步 / ❓ 假设")

    l = sub.add_parser("list", help="列出决策")
    l.add_argument("--open", action="store_true")
    l.add_argument("--json", action="store_true")

    sub.add_parser("review", help="对到期决策做对账")
    sub.add_parser("stats", help="按 setup 汇总（胜率/超额/Brier）")
    sub.add_parser("report", help="生成归因报告（Markdown → journal/reports/）")

    fp = sub.add_parser("fill", help="记录实际入场（执行三态之一）")
    fp.add_argument("id")
    fp.add_argument("--entry", type=float, default=None)
    fp.add_argument("--shares", type=float, default=None)
    fp.add_argument("--date", dest="date", default=None)
    cp = sub.add_parser("cancel", help="放弃这张卡（未入场/过期不候）")
    cp.add_argument("id")
    cp.add_argument("--reason", default="")
    cp.add_argument("--date", dest="date", default=None)
    tp = sub.add_parser("track", help="持有期跟踪（每天跑：距止损/目标/是否进入区间）")
    tp.add_argument("--prices", default=None, help="调试用：SYM=price,SYM2=price（不走行情）")
    tp.add_argument("--json", action="store_true")

    args = ap.parse_args()

    if args.cmd == "add":
        if args.from_card:
            src = Path(args.from_card).expanduser()
            if not src.exists():
                print(f"找不到观点卡：{src}", file=sys.stderr)
                return 2
            rec_data = parse_card(src.read_text(encoding="utf-8"))
            rec_data["card"] = str(src)
        else:
            if not (args.symbol and args.direction and args.setup and args.horizon):
                print("需要 --symbol/--direction/--setup/--horizon，或用 --from-card", file=sys.stderr)
                return 2
            rec_data = {"symbol": args.symbol, "direction": args.direction, "setup": args.setup,
                        "horizon": args.horizon, "entry": args.entry, "stop": args.stop,
                        "target": args.target, "target_1r": args.target_1r,
                        "shares": args.shares, "thesis": args.thesis,
                        "invalidation": args.invalidation, "benchmark": args.benchmark,
                        "consensus": args.consensus, "catalyst": args.catalyst,
                        "probability": args.probability, "odds": args.odds,
                        "position_pct": args.position_pct, "confidence": args.confidence}
        try:
            rec = add(rec_data)
        except ValueError as e:
            print(f"❌ {e}", file=sys.stderr)
            return 2
        extra = ""
        if rec.get("probability") is not None:
            extra += f" · 胜率 {rec['probability']*100:.0f}%"
        if rec.get("position_pct") is not None:
            extra += f" · 仓位 {rec['position_pct']}%"
        print(f"已记录 {rec['id']}：{rec['symbol']} {rec['direction']} {rec['setup']} "
              f"{rec['horizon']}日{extra}")
        if rec.get("card_path"):
            print(f"  卡片副本：{rec['card_path']}")
    elif args.cmd == "list":
        rows = _load()
        if args.open:
            rows = [r for r in rows if r.get("status") == "open"]
        if args.json:
            print(json.dumps(rows, ensure_ascii=False, indent=2))
            return
        for r in rows:
            _st = "filled" if (r.get("status") == "open" and r.get("filled")) else r.get("status", "")
            print(f"{r.get('id',''):18s} {_st:9s} {r.get('symbol',''):9s} "
                  f"{r.get('direction',''):5s} {r.get('setup',''):9s} h={r.get('horizon')} "
                  f"entry={r.get('entry')} ret={r.get('ret_pct')} alpha={r.get('alpha_pct')}"
                  + (f" p={r.get('probability')}" if r.get("probability") is not None else ""))
        if not rows:
            print("（空）")
    elif args.cmd == "review":
        done = review()
        print(f"已对账 {len(done)} 笔（仅列出已完成的）")
        for r in done:
            print(f"  {r['id']} {r['symbol']} {r['direction']} {r['setup']} "
                  f"ret={r.get('ret_pct')}% alpha={r.get('alpha_pct')}% {r.get('outcome')}")
    elif args.cmd == "stats":
        st = stats()
        ov = st.pop("__overall__", None)
        if not st or not ov or not ov["n"]:
            print("还没有已对账的决策")
            return
        for k, b in st.items():
            print(f"{k:12s} n={b['n']:>2d} 胜率 {b['win_rate']:>5.1f}% 平均 {b['avg_ret']:>6.2f}% "
                  f"超额 {b['avg_alpha']}%" + (f" Brier {b['brier']}（n={b['n_prob']}）"
                                                if b.get("brier") is not None else ""))
        print(f"{'(总计)':12s} n={ov['n']:>2d} 胜率 {ov['win_rate']:>5.1f}% 平均 {ov['avg_ret']:>6.2f}% "
              f"超额 {ov['avg_alpha']}%" + (f" Brier {ov['brier']}（n={ov['n_prob']}）"
                                            if ov.get("brier") is not None else ""))
        if ov.get("brier") is not None:
            print("  ↑ Brier = mean((主观胜率 − 实际输赢)^2)；0.25 ≈ 无信息，越低说明概率越准")
    elif args.cmd == "report":
        path, text = report()
        print(text)
        print(f"\n已保存：{path}")
    elif args.cmd == "fill":
        try:
            r = fill(args.id, entry=args.entry, shares=args.shares, date_s=args.date)
        except ValueError as e:
            print(f"❌ {e}", file=sys.stderr)
            return 2
        print(f"✅ 已记录入场 {r['id']}：{r['symbol']} @{r.get('entry_actual')}（{r.get('filled_at')}）"
              f"｜ 持有期从入场日起算 {r.get('horizon')} 个交易日")
    elif args.cmd == "cancel":
        try:
            r = cancel(args.id, reason=args.reason, date_s=args.date)
        except ValueError as e:
            print(f"❌ {e}", file=sys.stderr)
            return 2
        print(f"已取消 {r['id']}：{r['symbol']} ｜ 原因：{r.get('cancel_reason') or '（未写）'}")
    elif args.cmd == "track":
        _pr = None
        if args.prices:
            _pr = {}
            for kv in args.prices.split(","):
                if "=" in kv:
                    k, v = kv.split("=", 1)
                    _pr[k.strip().upper()] = float(v)
        items = track(prices=_pr)
        if args.json:
            print(json.dumps(items, ensure_ascii=False, indent=2))
        else:
            print(format_track(items))


if __name__ == "__main__":
    main()
