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

    # 复利规则（2026-12-30 第 2 批）：用记录换仓位
    python3 journal.py grade                # 按 setup 评级 → 仓位上限（L0/L1=1%、L2=2%、L3=3%、SUSPEND=0%）
    python3 journal.py kelly --setup thesis # 用实测战绩喂半凯利（n<30 强制先验 45% + 1% 上限）
    python3 journal.py equity --record 12650 # 手记账户净值（portfolio.py 也会自动写）
    python3 journal.py equity               # 总收益 / CAGR / 最大回撤 / 当前回撤 / Sharpe / 熔断档位
    python3 journal.py guard                # 当前回撤 → 熔断乘数（−10%→×0.5、−15%→×0.3、−20%→×0）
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


def _has_entry(r: dict) -> bool:
    """是否已有入场价：用户 fill 的，或 review 时按触及区间模拟成交的。"""
    return bool(r.get("filled") or r.get("simulated_fill"))


def track(today: str | None = None, prices: dict | None = None) -> list[dict]:
    """持有期跟踪（每天跑）：对 open 的卡算 现价 / 是否进入入场区间 / 距止损 / 距目标 / 已过交易日。

    prices: 调试/测试用 {symbol: price}，给了就不拉行情（此时 td_held / regime 为 None）。
    2027-01-02 新增 regime 冲突标记：做多卡遇到 TREND_DOWN/CRISIS、做空卡遇到 TREND_UP →
    regime_conflict=True（12-31 教训：观点卡说「回踩做多」、regime 说「禁止新开多单」，只靠口头提醒不够）。
    """
    rows = _load()
    today = today or datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d")
    out: list[dict] = []
    p = None
    df_cache: dict = {}
    reg_cache: dict = {}
    reg_dfs: dict = {}
    if prices is None:
        from data_adapter import completed_bars, get_provider
        p = get_provider()

    def _regime(bm: str) -> dict:
        if bm in reg_cache:
            return reg_cache[bm]
        try:
            from regime import detect as _detect
            if bm not in reg_dfs:
                reg_dfs[bm] = completed_bars(p.kline(bm, "day", 300))
            r = _detect(reg_dfs[bm])
        except Exception:  # noqa: BLE001
            r = {}
        reg_cache[bm] = r
        return r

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
        hi = r.get("entry_high") or r.get("entry")
        entry = (r.get("entry_actual") if _has_entry(r) else r.get("entry"))
        stop, target = r.get("stop"), r.get("target")
        h = int(r.get("horizon", 5))
        sign = 1 if r.get("direction") == "long" else -1
        d = {"id": r.get("id"), "symbol": sym, "direction": r.get("direction"),
             "setup": r.get("setup"), "filled": _has_entry(r),
             "simulated_fill": bool(r.get("simulated_fill")),
             "close": close, "entry": entry, "entry_high": hi,
             "stop": stop, "target": target, "horizon": h,
             "td_held": td_held,
             "td_left": (max(h - td_held, 0) if td_held is not None else None),
             "expired": bool(td_held is not None and td_held >= h)}
        if prices is None:
            bm = r.get("benchmark") or "SPY.US"
            rg = _regime(bm)
            label = rg.get("regime")
            if label and label != "UNKNOWN":
                d["regime"] = label
                d["regime_as_of"] = str(rg.get("as_of", ""))[:10]
                d["regime_confidence"] = rg.get("confidence")
                d["regime_conflict"] = bool(
                    (r.get("direction") == "long" and label in ("TREND_DOWN", "CRISIS"))
                    or (r.get("direction") == "short" and label == "TREND_UP"))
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
            _sim = "（模拟成交）" if d.get("simulated_fill") else ""
            seg.append(f"已入场{_sim} @{d['entry']}（浮盈 {d.get('unrealized_pct', 0):+.1f}%）")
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
        if d.get("expired"):
            seg.append("⏰ 已到期未对账（请跑 journal.py review）")
        line = head + " ｜ ".join(seg)
        if d.get("regime"):
            line += f" ｜ regime {d['regime']}"
        if d.get("regime_conflict"):
            _side = "多" if d.get("direction") == "long" else "空"
            line += f" ｜ ⛔ regime 冲突：{d['regime']} 禁止新开{_side}单（卡只跟踪、不要 fill）"
        L.append(line)
    L.append("  ↑ 只是位置事实；fill / cancel 由你确认：journal.py fill <id> --entry <价> ｜ journal.py cancel <id>")
    # 利率/美联储逆风提示（2027-01-01 新增）：12-31 教训——卡还在报「进入区间」，
    # 当日却是美联储纪要偏鹰 + 10y 急升；方向逆风时必须显式压下执行意愿
    try:
        import macro_fed as _mf
        snap = _mf.snapshot()
        fed = (snap.get("fed") or {}).get("stance")
        if fed == "HAWKISH":
            L.append("  ⚠️ 利率逆风：美联储定调偏鹰（×0.85）——大盘/高久期标的的做多卡先降级为「仅跟踪」，"
                     "不要在事件日新开多单；等纪要消化后再决定 fill")
    except Exception:
        pass
    return "\n".join(L)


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
    entry = _num(t, r"入场[：:]\s*([\d.]+)")
    stop = _num(t, r"止损[：:]\s*([\d.]+)")
    target = _num(t, r"目标[：:]\s*([\d.]+)")
    # 2027-01-02 新增：场外口径 —— 「止损距离 x%」+「股数 N」+「风险预算 x% 权益」（观点卡按风险预算反推股数）
    sd_m = re.search(r"止损距离[^\n]{0,16}?(\d+(?:\.\d+)?)%", t)
    sh_m = re.search(r"股数[^\n]{0,12}?(\d+)", t)
    rp_m = re.search(r"风险(?:预算|金额)[^\n]{0,12}?(\d+(?:\.\d+)?)%", t)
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
        "stop_dist_pct": float(sd_m.group(1)) if sd_m else None,
        "shares": int(sh_m.group(1)) if sh_m else None,
        "risk_budget_pct": float(rp_m.group(1)) if rp_m else None,
        "confidence": conf_m.group(1).strip() if conf_m else "",
        "thesis": view.replace("\n", " ").strip()[:600],
        "consensus": _sec(t, "分歧点")[:800],
        "catalyst": _sec(t, "催化剂")[:600],
        "invalidation": _sec(t, "证伪条件")[:400],
        "source": "thesis-card",
    }


def _first_index_on_or_after(df, date_s: str) -> int | None:
    """df 里第一个日期 >= date_s 的行号；全晚于数据末尾返回 None。"""
    d = str(date_s)[:10]
    idx = [str(x)[:10] for x in df.index]
    for i, x in enumerate(idx):
        if x >= d:
            return i
    return None


def _zone(r: dict) -> tuple[float | None, float | None]:
    """入场区间 → (低, 高)；只有单一 entry 时区间退化为一个点。"""
    e = r.get("entry")
    eh = r.get("entry_high")
    if e is None and eh is None:
        return None, None
    vals = [float(x) for x in (e, eh) if x is not None]
    return min(vals), max(vals)


def _touch_index(window, lo_z: float, hi_z: float) -> int | None:
    """入场区间 [lo_z, hi_z] 在窗口内首次被触及的行号（0-based）——日线最高/最低有重叠即算触及。"""
    lows = window["low"].to_numpy(dtype=float)
    highs = window["high"].to_numpy(dtype=float)
    for i in range(len(window)):
        if lows[i] <= hi_z and highs[i] >= lo_z:
            return i
    return None


def review(today: str | None = None) -> list[dict]:
    """对已到期的决策做对账：算收益、超额、是否先触止损/目标、胜率。

    2027-01-02 修复（未成交卡假成交）：
      - 未记录 fill 的卡**不能**直接拿 `entry` 当成交价（观点卡的 entry 常是区间下沿，
        12-30 NVDA 卡 entry=133 但当日收盘 141.85，从没成交过 → 会被记成 133 买入的假赢家）。
      - 到期时先在 [created, created+h] 内检查是否**触及入场区间**：
          没触及 → status="expired" / outcome="unfilled" / exit_reason="unfilled"，不进胜率/Brier/grade；
          触到了 → 记为 simulated_fill（保守成交：做多按区间上沿、做空按区间下沿），从触价日起算持有期。
      - 已 fill / 已 simulated_fill 的卡照旧从 filled_at 起算。
    """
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
        h = int(r.get("horizon", 5))
        created = str(r.get("created", ""))[:10]
        sign = 1.0 if r.get("direction") == "long" else -1.0

        # 到期判断：已入场（真实 fill / 模拟成交）从 filled_at 起算；否则从建卡日起算。
        # 2027-01-02 修（第二次）：持有期 = h 个交易日（含起算日）→ 第 s+h-1 根收盘；
        # 数据还不够 h 根 → **不是到期**（原实现用 min(s+n, len-1) 截断，数据只到 1-2 天
        # 时会把 10 日卡提前判到期，1-2 实跑把 NVDA 卡误对账成「12-30 模拟成交 loss」）。
        start_base = str(r.get("filled_at") or created)[:10] if _has_entry(r) else created
        s0 = _first_index_on_or_after(df, start_base)
        if s0 is None:
            continue
        deadline = s0 + h - 1
        if deadline >= len(df):
            continue  # K 线还没覆盖到到期日 → 持有期未走完
        if str(df.index[deadline])[:10] >= today:
            continue  # 到期日还没收盘

        entry = r.get("entry_actual") if _has_entry(r) else None
        if not _has_entry(r):
            lo_z, hi_z = _zone(r)
            touch_rows = df.iloc[s0: deadline + 1]
            ti = _touch_index(touch_rows, lo_z, hi_z) if lo_z is not None else None
            if ti is None:
                r.update({"status": "expired", "outcome": "unfilled", "exit_reason": "unfilled",
                          "reviewed_at": today,
                          "note_unfilled": "有效期内从未触及入场区间 → 未成交，不计入胜率/Brier/grade"})
                changed = True
                continue
            touch_idx = s0 + ti
            touch_date = str(df.index[touch_idx])[:10]
            # 保守成交：做多在区间上沿（最差价），做空在区间下沿
            entry = float(hi_z if sign > 0 else lo_z)
            r.update({"simulated_fill": True, "filled_at": touch_date,
                      "entry_actual": round(entry, 4),
                      "fill_note": f"未记录 fill：{touch_date} 首次触及区间 [{lo_z}, {hi_z}]，"
                                   f"按{'上沿' if sign > 0 else '下沿'} {round(entry, 4)} 保守成交"})
            changed = True
            # 持有期从触价日重新起算 h 个交易日；还没走完就保持 open（已记 simulated_fill）
            deadline = touch_idx + h - 1
            if deadline >= len(df) or str(df.index[deadline])[:10] >= today:
                continue
            start_base = touch_date
        elif entry is None:
            continue
        idx = deadline
        exit_date = str(df.index[idx])[:10]
        window = df.iloc[max(0, idx - h + 1): idx + 1]
        stop = r.get("stop")
        target = r.get("target")
        # 按「先触哪个」判（原来 any() 会丢掉路径依赖）
        first_hit = None
        lo_vals = window["low"].values
        hi_vals = window["high"].values
        for i in range(len(window)):
            stop_today = bool(stop and ((lo_vals[i] <= float(stop)) if sign > 0 else (hi_vals[i] >= float(stop))))
            target_today = bool(target and ((hi_vals[i] >= float(target)) if sign > 0 else (lo_vals[i] <= float(target))))
            if stop_today and target_today:
                first_hit = "both"
                break
            if stop_today:
                first_hit = "stop"
                break
            if target_today:
                first_hit = "target"
                break
        hit_stop = first_hit == "stop" or first_hit == "both"
        hit_target = first_hit == "target" or first_hit == "both"

        # MAE / MFE（相对入场价的最大不利 / 最大有利偏移）
        if sign > 0:
            mae = (float(lo_vals.min()) / float(entry) - 1) * 100
            mfe = (float(hi_vals.max()) / float(entry) - 1) * 100
        else:
            mae = (float(entry) / float(hi_vals.max()) - 1) * 100
            mfe = (float(entry) / float(lo_vals.min()) - 1) * 100

        exit_px = float(df["close"].iloc[idx])
        ret = (exit_px / float(entry) - 1) * 100 * sign
        # 基准同期收益
        bench = r.get("benchmark", "SPY.US")
        if bench not in kls:
            try:
                kls[bench] = completed_bars(p.kline(bench, "day", 400))
            except Exception:  # noqa: BLE001
                kls[bench] = None
        alpha = None
        bdf = kls.get(bench)
        if bdf is not None:
            b_start = _first_index_on_or_after(bdf, start_base)
            if b_start is not None:
                bi = min(b_start + h - 1, len(bdf) - 1)
                if b_start < len(bdf):
                    alpha = round(((1 + ret / 100) / (float(bdf["close"].iloc[bi]) / float(bdf["close"].iloc[b_start])) - 1) * 100, 2)

        if first_hit == "both":
            exit_reason = "both(同一天双触，先后未知)"
        elif first_hit == "stop":
            exit_reason = "stop"
        elif first_hit == "target":
            exit_reason = "target"
        else:
            exit_reason = "time"
        # 胜负按「先触」判——先触止损即 loss（哪怕期末收正）；both → 不进胜负/Brier
        if exit_reason == "stop":
            outcome = "loss"
        elif exit_reason == "target":
            outcome = "win"
        elif exit_reason == "both(同一天双触，先后未知)":
            outcome = "unknown"
        else:
            outcome = "win" if ret > 0 else "loss"
        r.update({
            "status": "reviewed",
            "exit_date": exit_date,
            "exit_px": round(exit_px, 2),
            "ret_pct": round(ret, 2),
            "alpha_pct": alpha,
            "hit_stop": hit_stop,
            "hit_target": hit_target,
            "outcome": outcome,
            "exit_reason": exit_reason,          # stop / target / time —— 归因第一层
            "direction_right": (abs(ret) > 1e-9) and (ret > 0),
            "mae_pct": round(mae, 2),
            "mfe_pct": round(mfe, 2),
            "reviewed_at": today,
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

    def _is_win(r: dict) -> bool:
        """2027-01-02 修：先触止损即 loss（用 outcome 而不是期末 ret 符号）；both 不算。"""
        oc = r.get("outcome")
        if oc == "unknown":
            return False
        if oc in ("win", "loss"):
            return oc == "win"
        return r.get("ret_pct", 0) > 0

    def bump(b: dict, r: dict) -> None:
        if r.get("outcome") == "unknown":
            return                      # 同日双触，先后未知：不进统计
        b["n"] += 1
        b["wins"] += 1 if _is_win(r) else 0
        b["ret"] += r.get("ret_pct", 0.0)
        if r.get("alpha_pct") is not None:
            b["alpha"] += r["alpha_pct"]
            b["alpha_n"] += 1
        p = r.get("probability")
        if p is not None:
            y = 1.0 if _is_win(r) else 0.0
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


# ---------------------------------------------------------------- 复利规则（2026-12-30 第 2 批）
#
# 逻辑闭环：小仓位试错（n<30，先验 45%，上限 1%）→ 真实战绩达标才放大上限
#   L0（n<10）          上限 1%   试错
#   L1（10≤n<30）       上限 1%   有雏形，不足以扩仓
#   L2（n≥30 且 胜率≥50% 且 平均超额>0）          上限 2%
#   L3（L2 且 n≥60 且 Brier≤0.22 且 近20笔超额>0） 上限 3%
#   SUSPEND（n≥10 但 胜率<50% 或 平均超额≤0）      上限 0 → 暂停开新仓
#   额外降档：Brier>0.30（概率无区分度）→ 降回 L1；连续亏损 ≥3 笔 → 降一档
#
# 所有阈值都是确定性的、可复算的；`grade.json` 留档每次结果。

GRADE_CAPS = {"L0": 1.0, "L1": 1.0, "L2": 2.0, "L3": 3.0, "SUSPEND": 0.0}
GRADE_LABELS = {
    "L0": "L0 试错（n<10）",
    "L1": "L1 试单（10≤n<30）",
    "L2": "L2 标准（n≥30，胜率≥50% 且平均超额>0）",
    "L3": "L3 加强（n≥60，Brier≤0.22，近 20 笔仍为正）",
    "SUSPEND": "SUSPEND 暂停（胜率<50% 或平均超额≤0）",
}


def _streak(rows: list[dict]) -> int:
    """末尾连续亏损笔数（按记录顺序）。"""
    n = 0
    for r in reversed(rows):
        if r.get("status") != "reviewed":
            continue
        if r.get("ret_pct", 0) <= 0:
            n += 1
        else:
            break
    return n


def _bucket(rows: list[dict]) -> dict:
    """把一组已对账记录压成评级用的统计量（n / 胜率 / 平均收益 / 平均超额 / Brier / 近20超额 / 连亏）。"""
    rs = [r for r in rows if r.get("status") == "reviewed"]
    n = len(rs)
    wins = sum(1 for r in rs if r.get("ret_pct", 0) > 0)
    al = [r["alpha_pct"] for r in rs if r.get("alpha_pct") is not None]
    pr = [r for r in rs if r.get("probability") is not None]
    recent = rs[-20:]
    ral = [r["alpha_pct"] for r in recent if r.get("alpha_pct") is not None]
    return {
        "n": n,
        "win_rate": round(wins / n * 100, 1) if n else 0.0,
        "avg_ret": round(sum(r.get("ret_pct", 0.0) for r in rs) / n, 2) if n else 0.0,
        "avg_alpha": round(sum(al) / len(al), 2) if al else None,
        "brier": round(sum((float(r["probability"]) - (1.0 if r.get("ret_pct", 0) > 0 else 0.0)) ** 2
                           for r in pr) / len(pr), 3) if pr else None,
        "n_prob": len(pr),
        "recent20_alpha": round(sum(ral) / len(ral), 2) if ral else None,
        "streak": _streak(rs),
    }


def evaluate_grade(b: dict) -> dict:
    """纯函数：统计量 → 等级 / 仓位上限 / 理由。"""
    n, wr, aa, br, ra = b.get("n", 0), b.get("win_rate", 0.0), b.get("avg_alpha"), b.get("brier"), b.get("recent20_alpha")
    reasons: list[str] = []
    hi_ok = (aa is not None and aa > 0)
    if n >= 30 and wr >= 50 and hi_ok:
        if n >= 60 and br is not None and br <= 0.22 and ra is not None and ra > 0:
            level = "L3"
            reasons.append(f"n={n}≥60、Brier {br}≤0.22、近 20 笔超额 {ra:+.2f}%>0")
        else:
            level = "L2"
            reasons.append(f"n={n}≥30、胜率 {wr}%≥50%、平均超额 {aa:+.2f}%>0")
            if n < 60:
                reasons.append(f"n={n}<60，未到 L3")
            if br is None:
                reasons.append("无主观胜率记录 → 无法评 Brier，停在 L2")
            elif br > 0.22:
                reasons.append(f"Brier {br}>0.22，未到 L3")
            if ra is not None and ra <= 0:
                reasons.append(f"近 20 笔超额 {ra:+.2f}%≤0，停在 L2")
    elif n >= 10 and (wr < 50 or (aa is not None and aa <= 0)):
        level = "SUSPEND"
        bits = []
        if wr < 50:
            bits.append(f"胜率 {wr}%<50%")
        if aa is not None and aa <= 0:
            bits.append(f"平均超额 {aa:+.2f}%≤0")
        reasons.append("；".join(bits) or "样本≥10 但战绩不达标")
    elif n >= 10:
        level = "L1"
        reasons.append(f"n={n}∈[10,30)，样本不足 n≥30")
        if aa is None:
            reasons.append("无基准超额数据（缺 benchmark 收益）")
    else:
        level = "L0"
        reasons.append(f"n={n}<10，仅试错")
    if level in ("L2", "L3") and br is not None and br > 0.30:
        level = "L1"
        reasons.append(f"Brier {br}>0.30（概率无区分度）→ 降回 L1")
    if b.get("streak", 0) >= 3 and level in ("L2", "L3"):
        level = "L1" if level == "L2" else "L2"
        reasons.append(f"连续亏损 {b['streak']} 笔 → 降一档")
    cap = GRADE_CAPS[level]
    action = ("暂停开新仓（只观察）" if level == "SUSPEND"
              else ("可开新仓" if cap >= 1.0 else "不允许"))
    return {"level": level, "label": GRADE_LABELS[level], "cap_pct": cap, "action": action,
            "reasons": reasons}


def grade(write: bool = True, today: str | None = None) -> dict:
    """按 setup 的战绩给复利评级（→ journal/grade.json + grade_history.jsonl）。"""
    rows = _load()
    today = today or datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d")
    by: dict[str, list[dict]] = {}
    for r in rows:
        if r.get("status") == "reviewed":
            by.setdefault(r.get("setup", "unknown"), []).append(r)
    setups: dict[str, dict] = {}
    for k, rs in by.items():
        b = _bucket(rs)
        setups[k] = {**b, **evaluate_grade(b)}
    ob = _bucket(rows)
    out = {"as_of": today, "setups": setups, "overall": {**ob, **evaluate_grade(ob)}}
    if write:
        d = journal_dir()
        d.mkdir(parents=True, exist_ok=True)
        (d / "grade.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        with (d / "grade_history.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps({
                "date": today,
                "setups": {k: {kk: v.get(kk) for kk in ("level", "cap_pct", "n", "win_rate",
                                                         "avg_alpha", "brier", "streak")}
                           for k, v in setups.items()},
                "overall": {kk: out["overall"].get(kk) for kk in ("level", "cap_pct", "n", "win_rate",
                                                                   "avg_alpha", "brier", "streak")},
            }, ensure_ascii=False) + "\n")
    return out


def format_grade(out: dict) -> str:
    L = [f"🏅 复利评级 · {out['as_of']}（按实盘已对账记录 → 仓位上限；n<30 不扩仓）"]
    sts = out.get("setups") or {}
    if not sts:
        L.append("  还没有已对账的决策 → 全部按 L0 试错（上限 1%）")
    for k, v in sts.items():
        br = f"Brier {v['brier']}" if v.get("brier") is not None else "Brier n/a"
        L.append(f"  {k:10s} {v['level']:7s} 上限 {v['cap_pct']:.0f}% ｜ n={v['n']} 胜率 {v['win_rate']}% "
                 f"平均超额 {v['avg_alpha']}% {br} 连亏 {v['streak']} ｜ {'；'.join(v['reasons'])}")
    ov = out.get("overall") or {}
    if ov:
        L.append(f"  {'(总计)':10s} {ov['level']:7s} 上限 {ov['cap_pct']:.0f}% ｜ n={ov['n']} 胜率 {ov['win_rate']}% "
                 f"平均超额 {ov['avg_alpha']}% ｜ {'；'.join(ov.get('reasons') or [])}")
    return "\n".join(L)


def kelly_from_journal(setup: str = "thesis", equity: float = 100000.0,
                       price: float | None = None, vix: float | None = None,
                       gate_mult: float = 1.0, dd_pct: float | None = None,
                       haircut: bool | None = None) -> dict:
    """用 journal 的真实战绩喂半凯利（`kelly.suggest`）。

    规则（确定性）：
      - n < 30：**强制** 先验胜率 45%，且上限 1%（grade L0/L1）——实测胜率不许用来放大仓位
      - n ≥ 30：用实测胜率（默认仍 haircut 0.85），上限取 grade（L2=2% / L3=3%）
      - SUSPEND（cap=0）→ blocked，不给仓位
      - 赔率优先用实测胜家均值 ÷ 负家均值绝对值；没有就取记录里 odds 中位数；再没有 2.0
      - 回撤熔断：dd_pct（不给则读净值曲线的当前回撤）→ guard.drawdown_mult；乘数为 0 → blocked
    """
    import kelly as _kelly
    from guard import drawdown_mult

    rows = [r for r in _load() if r.get("status") == "reviewed" and r.get("setup", "unknown") == setup]
    b = _bucket(rows)
    g = evaluate_grade(b)
    base = {"setup": setup, "n": b["n"], "bucket": b, "grade": g, "equity": equity}
    if g["cap_pct"] <= 0:
        return {**base, "blocked": True, "reason": f"{g['level']}：{g['action']}（{'；'.join(g['reasons'])}）"}
    wins = [r["ret_pct"] for r in rows if r.get("ret_pct", 0) > 0]
    losses = [-r["ret_pct"] for r in rows if r.get("ret_pct", 0) < 0]
    if wins and losses:
        payoff = round((sum(wins) / len(wins)) / (sum(losses) / len(losses)), 3)
        psrc = f"实测（{len(wins)} 胜 / {len(losses)} 负）"
    else:
        odds = [float(r["odds"]) for r in rows if r.get("odds") not in (None, 0)]
        if odds:
            payoff = round(sorted(odds)[len(odds) // 2], 3)
            psrc = "记录里 odds 中位数"
        else:
            payoff = 2.0
            psrc = "默认 2.0（无数据）"
    if b["n"] < 30:
        wr, wsrc, hc = 0.45, "先验 45%（n<30，实测胜率不用于放大仓位）", False
    else:
        wr, wsrc = b["win_rate"] / 100.0, f"实测 {b['win_rate']}%（n={b['n']}）"
        hc = True if haircut is None else haircut
    if dd_pct is None:
        try:
            sm = equity_summary(equity_points())
            dd_pct = sm.get("current_dd_pct", 0.0) if sm.get("n") else 0.0
        except Exception:  # noqa: BLE001
            dd_pct = 0.0
    gm = drawdown_mult(dd_pct)
    if gm["size_mult"] <= 0:
        return {**base, "guard": gm, "blocked": True,
                "reason": f"回撤 {gm['dd_pct']}% 触发熔断：{gm['action']}"}
    sug = _kelly.suggest(wr, payoff, equity, price=price, vix=vix, gate_mult=gate_mult,
                         guard_mult=gm["size_mult"], haircut=hc, max_pct=g["cap_pct"] / 100.0)
    return {**base, "guard": gm, "blocked": False, "win_rate_used": round(wr, 3),
            "win_rate_source": wsrc, "payoff": payoff, "payoff_source": psrc,
            "cap_pct": g["cap_pct"], "kelly": sug}


def format_kelly(res: dict) -> str:
    g = res["grade"]
    L = [f"🎯 战绩凯利 · setup={res['setup']} ｜ n={res['n']} ｜ 评级 {g['level']}（仓位上限 {g['cap_pct']:.0f}%）"]
    if res.get("blocked"):
        L.append(f"  ⛔ 不开仓：{res.get('reason')}")
        return "\n".join(L)
    s = res["kelly"]
    i = s["input"]
    _hc = "开" if i["win_rate_used"] < i["win_rate_raw"] - 1e-9 else "关"
    L.append(f"  胜率：{res['win_rate_source']} → 计入 {i['win_rate_used']:.1%}（haircut {_hc}）")
    L.append(f"  赔率：{res['payoff']}（{res['payoff_source']}）")
    L.append(f"  乘数链：理论 {s['kelly_full_pct']}% → 半凯利 {s['half_kelly_pct']}% → 波动 ×{s['volatility_factor']}"
             f" → 闸门 ×{i['gate_mult']} → 熔断 ×{res['guard']['size_mult']} → 上限 {res['cap_pct']:.0f}%")
    L.append(f"  → 建议仓位 {s['final_pct']}%（≈ {s['final_amount']:,.0f} 美元）｜ {s['position_level']} ｜ 优势：{s['edge_grade']}")
    if res["n"] < 30:
        L.append("  ↑ n<30：用先验 45% 与 1% 上限，实测胜率不参与放大——攒样本才有扩仓资格")
    return "\n".join(L)


# ---------------------------------------------------------------- 账户净值（复利的另一半）

def equity_file() -> Path:
    return journal_dir() / "equity.jsonl"


def equity_add(value: float, date_s: str | None = None, note: str = "") -> dict:
    """手记一条净值（账户总权益：现金 + 持仓市值）。纯文本追加。"""
    if not value or value <= 0:
        raise ValueError("净值必须 > 0")
    d = date_s or datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d")
    rec = {"date": d, "equity": round(float(value), 2), "note": note}
    jd = journal_dir()
    jd.mkdir(parents=True, exist_ok=True)
    with equity_file().open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return rec


def equity_points(include_portfolio: bool = True) -> list[dict]:
    """合并两个来源：quant-portfolio 自动写的 equity_history.jsonl + 手记 equity.jsonl。"""
    out: list[dict] = []
    if include_portfolio:
        try:
            root = _bs.find_root(SKILL_ROOT)
            ph = root / "quant-portfolio" / "output" / "equity_history.jsonl"
        except Exception:  # noqa: BLE001
            ph = None
        if ph and ph.exists():
            for line in ph.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    d = json.loads(line)
                except Exception:  # noqa: BLE001
                    continue
                if d.get("equity") and d.get("ts"):
                    out.append({"date": str(d["ts"])[:10], "equity": float(d["equity"]), "source": "portfolio"})
    f = equity_file()
    if f.exists():
        for line in f.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except Exception:  # noqa: BLE001
                continue
            if d.get("equity") and d.get("date"):
                out.append({"date": str(d["date"])[:10], "equity": float(d["equity"]),
                            "source": "manual", "note": d.get("note", "")})
    return out


def equity_summary(points: list[dict]) -> dict:
    """纯函数：净值点 → 总收益 / CAGR / 最大回撤 / 当前回撤 / 年化波动 / Sharpe / 单日最好最差。"""
    dedup: dict[str, float] = {}
    for p in sorted(points, key=lambda x: str(x.get("date", ""))):
        if p.get("equity"):
            dedup[str(p["date"])[:10]] = float(p["equity"])
    dates = sorted(dedup)
    vals = [dedup[d] for d in dates]
    if not vals:
        return {"n": 0}
    peak, max_dd = vals[0], 0.0
    for v in vals:
        peak = max(peak, v)
        max_dd = max(max_dd, (peak - v) / peak * 100.0)
    out: dict = {
        "n": len(vals),
        "first_date": dates[0], "last_date": dates[-1],
        "start": round(vals[0], 2), "end": round(vals[-1], 2),
        "total_return_pct": round((vals[-1] / vals[0] - 1) * 100, 2),
        "max_dd_pct": round(max_dd, 2),
        "current_dd_pct": round((max(vals) - vals[-1]) / max(vals) * 100, 2) if max(vals) > 0 else 0.0,
    }
    try:
        d0 = datetime.strptime(dates[0], "%Y-%m-%d")
        d1 = datetime.strptime(dates[-1], "%Y-%m-%d")
        days = (d1 - d0).days
    except Exception:  # noqa: BLE001
        days = 0
    out["days"] = days
    out["cagr_pct"] = (round(((vals[-1] / vals[0]) ** (365.25 / days) - 1) * 100, 2)
                       if days >= 30 and vals[0] > 0 else None)
    rets = [(vals[i] / vals[i - 1] - 1) for i in range(1, len(vals)) if vals[i - 1] > 0]
    if len(rets) >= 2:
        import statistics as _stt
        m = sum(rets) / len(rets)
        sd = _stt.stdev(rets)
        out["vol_ann_pct"] = round(sd * (252 ** 0.5) * 100, 2)
        out["sharpe"] = round((m * 252) / (sd * (252 ** 0.5)), 2) if sd > 0 else None
        out["best_day_pct"] = round(max(rets) * 100, 2)
        out["worst_day_pct"] = round(min(rets) * 100, 2)
    else:
        out["vol_ann_pct"] = None
        out["sharpe"] = None
        out["best_day_pct"] = None
        out["worst_day_pct"] = None
    return out


def format_equity(sm: dict) -> str:
    if not sm or not sm.get("n"):
        return ("📈 账户净值：还没有记录。手记：`journal.py equity --record 12650`（或每次跑 "
                "portfolio.py 会自动写 equity_history.jsonl）")
    from guard import drawdown_mult
    L = [f"📈 账户净值 · {sm['n']} 条（{sm['first_date']} → {sm['last_date']}，{sm['days']} 天）",
         f"  {sm['start']:,.2f} → {sm['end']:,.2f} ｜ 总收益 {sm['total_return_pct']:+.2f}%"
         + (f" ｜ 年化 CAGR {sm['cagr_pct']:+.2f}%" if sm.get("cagr_pct") is not None else " ｜ CAGR 需 ≥30 天"),
         f"  最大回撤 −{sm['max_dd_pct']:.2f}% ｜ 当前回撤 −{sm['current_dd_pct']:.2f}%"
         + (f" ｜ 年化波动 {sm['vol_ann_pct']}% ｜ Sharpe {sm['sharpe']}" if sm.get("vol_ann_pct") is not None else ""),
         f"  单日最好 {sm.get('best_day_pct')}% / 最差 {sm.get('worst_day_pct')}%"
         if sm.get("best_day_pct") is not None else "  单日样本不足（需 ≥3 条记录）"]
    g = drawdown_mult(sm.get("current_dd_pct", 0.0))
    L.append("  " + format_guard_line(g))
    return "\n".join(L)


def format_guard_line(g: dict) -> str:
    return (f"🧯 熔断：回撤 {g['dd_pct']}% ｜ {g['level']} ｜ 仓位乘数 ×{g['size_mult']} ｜ {g['action']}")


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

    gp = sub.add_parser("grade", help="复利评级：按 setup 战绩给仓位上限（1/2/3%/暂停）")
    gp.add_argument("--no-write", action="store_true", help="不写 journal/grade.json")
    gp.add_argument("--json", action="store_true")
    kp = sub.add_parser("kelly", help="用实盘战绩喂半凯利（n<30 强制先验 45% + 1% 上限）")
    kp.add_argument("--setup", default="thesis")
    kp.add_argument("--equity", type=float, default=100000.0)
    kp.add_argument("--price", type=float, default=None)
    kp.add_argument("--vix", type=float, default=None)
    kp.add_argument("--gate", type=float, default=1.0)
    kp.add_argument("--dd", type=float, default=None, help="组合回撤%%（正数；不给则读净值曲线）")
    kp.add_argument("--no-haircut", action="store_true")
    kp.add_argument("--json", action="store_true")
    ep = sub.add_parser("equity", help="账户净值：CAGR / 最大回撤 / 当前回撤 / Sharpe / 熔断档位")
    ep.add_argument("--record", type=float, default=None, help="手记一条净值（如 --record 12650）")
    ep.add_argument("--date", dest="date", default=None)
    ep.add_argument("--note", default="")
    ep.add_argument("--no-portfolio", action="store_true", help="不读 quant-portfolio 的历史净值")
    ep.add_argument("--json", action="store_true")
    gd = sub.add_parser("guard", help="回撤熔断乘数（按当前净值回撤或 --dd）")
    gd.add_argument("--dd", type=float, default=None)
    gd.add_argument("--json", action="store_true")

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
        # 2027-01-02：风险预算反推股数（卡里写了股数用卡里的；没写就给建议）
        try:
            _entry = rec.get("entry") or rec.get("entry_high") or 0
            _stop = rec.get("stop") or 0
            if rec.get("shares") is not None:
                print(f"  股数（卡内声明）：{rec['shares']} ｜ 止损距离 "
                      f"{rec.get('stop_dist_pct')}% ｜ 风险预算 {rec.get('risk_budget_pct')}% 权益")
            elif _entry and _stop:
                import sizing as _sz
                _rv = _sz.thesis_size(100000.0, _entry, _stop)
                if _rv["shares"] > 0:
                    print(f"  ⚠️ 卡内未写股数：按 10 万权益、风险预算 0.25% 反推 ≈ {_rv['shares']} 股"
                          f"（{_rv['notional_pct']}% 仓位，风险 {_rv['risk_pct_actual']}% 权益）——请按自己权益重算并补进卡里")
                else:
                    print(f"  ⚠️ 卡内未写股数，10 万权益按风险预算算 0 股：{_rv['reject']}")
        except Exception as _e:
            print(f"  （股数提示跳过：{type(_e).__name__}）")
        # 2027-01-02 新增：到期提醒（新卡没有自动对账任务，必须提醒人去建/去跑 review）
        try:
            from datetime import timedelta
            _base = str(rec.get("filled_at") or rec.get("created", ""))[:10]
            _d = datetime.strptime(_base, "%Y-%m-%d") + timedelta(days=int(rec["horizon"]) * 7 // 5)
            print(f"  ⏰ 预计 {rec['horizon']} 个交易日（约 {_d:%Y-%m-%d}）到期 → 记得跑 `journal.py review`"
                  f" 对账（或建一个到期 automation）")
        except Exception:
            pass
    elif args.cmd == "list":
        rows = _load()
        if args.open:
            rows = [r for r in rows if r.get("status") == "open"]
        if args.json:
            print(json.dumps(rows, ensure_ascii=False, indent=2))
            return
        for r in rows:
            _st = ("filled" if (r.get("status") == "open" and r.get("filled"))
                   else ("sim-fill" if (r.get("status") == "open" and r.get("simulated_fill"))
                         else r.get("status", "")))
            print(f"{r.get('id',''):18s} {_st:9s} {r.get('symbol',''):9s} "
                  f"{r.get('direction',''):5s} {r.get('setup',''):9s} h={r.get('horizon')} "
                  f"entry={r.get('entry')} ret={r.get('ret_pct')} alpha={r.get('alpha_pct')}"
                  + (f" p={r.get('probability')}" if r.get("probability") is not None else ""))
        if not rows:
            print("（空）")
    elif args.cmd == "review":
        before = {r.get("id"): r.get("status") for r in _load()}
        done = review()
        rows_after = _load()
        expired = [r for r in rows_after if r.get("status") == "expired"
                   and before.get(r.get("id")) != "expired"]
        if expired:
            print(f"未成交过期 {len(expired)} 张（有效期内未触及入场区间，不计入统计）：")
            for r in expired:
                print(f"  {r['id']} {r['symbol']} {r['direction']} {r['setup']}")
        print(f"已对账 {len(done)} 笔（仅列出已完成的）")
        for r in done:
            _sim = " ［模拟成交］" if r.get("simulated_fill") else ""
            print(f"  {r['id']} {r['symbol']} {r['direction']} {r['setup']}{_sim} "
                  f"ret={r.get('ret_pct')}% alpha={r.get('alpha_pct')}% {r.get('outcome')}")
        if not expired and not done:
            print("  还没有到期可对账的卡（track 里 ⏰ 已到期未对账 的才会被 review）")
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
    elif args.cmd == "grade":
        out = grade(write=not args.no_write)
        if args.json:
            print(json.dumps(out, ensure_ascii=False, indent=2))
        else:
            print(format_grade(out))
    elif args.cmd == "kelly":
        res = kelly_from_journal(setup=args.setup, equity=args.equity, price=args.price,
                                 vix=args.vix, gate_mult=args.gate, dd_pct=args.dd,
                                 haircut=False if args.no_haircut else None)
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(format_kelly(res))
    elif args.cmd == "equity":
        if args.record is not None:
            try:
                rec = equity_add(args.record, date_s=args.date, note=args.note)
            except ValueError as e:
                print(f"❌ {e}", file=sys.stderr)
                return 2
            print(f"✅ 已记录净值 {rec['date']}：{rec['equity']:,.2f}" + (f"（{rec['note']}）" if rec["note"] else ""))
        pts = equity_points(include_portfolio=not args.no_portfolio)
        sm = equity_summary(pts)
        if args.json:
            print(json.dumps(sm, ensure_ascii=False, indent=2))
        else:
            print(format_equity(sm))
    elif args.cmd == "guard":
        from guard import drawdown_mult
        if args.dd is not None:
            dd = args.dd
        else:
            sm = equity_summary(equity_points())
            dd = sm.get("current_dd_pct", 0.0) if sm.get("n") else 0.0
        g = drawdown_mult(dd)
        if args.json:
            print(json.dumps(g, ensure_ascii=False, indent=2))
        else:
            print(format_guard_line(g))


if __name__ == "__main__":
    main()
