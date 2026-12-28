#!/usr/bin/env python3
"""新闻审计（News Audit）—— 抓正文、算密度、排「必读清单」

解决的问题（2026-12-20）：
  ANT 分析漏掉了两条能影响走势的新闻——
    1) 招股书披露承诺支出 9009 亿美元（在文章正文，不在标题）
    2) 预训练禁令升级为 MITNC 代码级封锁（标题不含任何既有红旗词）
  根因：events.scan_news 只看标题 + 只匹配静态词表；流程里也没有
  「新闻突然变多 → 必须读正文」这一步。

做法（脚本只做确定性的事，判断交给模型）：
  1. 取近期新闻列表（40 条）→ 算密度（近 24h/48h vs 之前日均基线）
  2. 取最新 top 条的正文（缓存到 output/news_cache.json，避免重复 CLI）
  3. 标题+正文 匹配 severe / moderate / narrative 三档词，命中者优先
  4. 结合价格异动（1 日 / 5 日涨跌、ATR%、量比）给出 flag
  5. 输出「必读清单」= 命中关键词的 + 最新的，每条附正文摘录

它不判断利多利空、不降级——那是模型的事（写进报告「重大新闻核对」）。

用法：
    python3 news_audit.py --symbol NVDA.US
    python3 news_audit.py --symbols NVDA.US AMD.US --top 6 --days 5
    python3 news_audit.py --symbol NVDA.US --json
    from news_audit import audit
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
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import indicators as ind
from data_adapter import DataError, completed_bars, get_provider
import events as ev_mod

BASE = Path(__file__).resolve().parent.parent
CACHE = BASE / "output" / "news_cache.json"
_CACHE_LOCK = threading.Lock()
CACHE_MAX = 800


def _parse_ts(v) -> datetime | None:
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except Exception:
        return None


_SIG_WORDS = re.compile(
    r"(billion|million|trillion|commit|committed|netback|loss|revenue|guidance|debt|"
    r"downgrade|ban|block|restrict|boycott|license|layoff|recall|investigat|probe|resign)", re.I)


def _clean(text: str, limit: int = 420) -> str:
    """去掉 markdown 图片/链接，压平空白，截断。"""
    t = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", str(text or ""))
    t = re.sub(r"https?://\S+", "", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t[:limit] + ("…" if len(t) > limit else "")


def _excerpt(text: str, limit: int = 420) -> str:
    """带数字/信号词的句子优先的摘录。

    纯截前 N 字会漏掉正文后半段的炸弹（例：ANT 的 9009 亿承诺支出在正文 ~1300 字处）。
    做法：首句 + 按「含数字 / 含 billion 等信号词」挑出的句子，拼到 limit。
    """
    t = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", str(text or ""))
    t = re.sub(r"https?://\S+", "", t)
    t = re.sub(r"[*#`>]+", "", t)
    t = re.sub(r"\s+", " ", t).strip()
    if len(t) <= limit:
        return t
    sents = [s.strip() for s in re.split(r"(?<=[.!?。！？])\s+", t) if s.strip()]
    head = sents[0][:160] if sents else t[:160]
    rest = sents[1:]

    def _score(s: str) -> int:
        return (min(len(re.findall(r"\d+(?:\.\d+)?", s)), 4)
                + 2 * len(_SIG_WORDS.findall(s))
                + (2 if re.search(r"\$\s*\d", s) else 0))

    picked, used = [head], len(head)
    for s in sorted(rest, key=_score, reverse=True):
        if _score(s) == 0 or used >= limit - 40:
            continue
        part = s[: max(80, limit - used)]
        picked.append(part)
        used += len(part)
        if used >= limit - 40:
            break
    out = " … ".join(picked)
    return out[:limit] + ("…" if len(t) > len(out) else "")


# ---------------------------------------------------------------- 取数

def fetch_news(symbol: str, count: int = 40, days: int = 5) -> list[dict]:
    """近期新闻列表（时间倒序），自带 _ts 字段。"""
    p = get_provider()
    try:
        items = p.news(symbol, count=count)
    except DataError:
        return []
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    out = []
    for it in items:
        ts = _parse_ts(it.get("published_at") or it.get("time"))
        if ts is not None and ts < cutoff:
            continue
        out.append({**it, "_ts": ts})
    out.sort(key=lambda x: x.get("_ts") or datetime.min.replace(tzinfo=timezone.utc), reverse=True)
    return out


def _load_cache() -> dict:
    try:
        return json.loads(CACHE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_cache(cache: dict) -> None:
    try:
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        CACHE.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def fetch_bodies(items: list[dict], ids: list[str], workers: int = 4) -> list[dict]:
    """给指定 id 的新闻补上正文 content（带磁盘缓存，并发取）。"""
    ids = [str(i) for i in ids if i]
    with _CACHE_LOCK:
        cache = _load_cache()
    need = [i for i in ids if i not in cache]
    if need:
        p = get_provider()

        def _one(i):
            d = p.news_detail(i)
            return i, {"title": str(d.get("title") or ""),
                       "content": str(d.get("content") or d.get("body") or "")}

        with ThreadPoolExecutor(max_workers=max(1, min(workers, len(need)))) as ex:
            for i, v in ex.map(_one, need):
                cache[i] = v
        if len(cache) > CACHE_MAX:
            cache = dict(list(cache.items())[-CACHE_MAX:])
        with _CACHE_LOCK:
            _save_cache(cache)
    for it in items:
        it["content"] = (cache.get(str(it.get("id")), {}) or {}).get("content", "")
    return items


# ---------------------------------------------------------------- 评分

def score_item(it: dict, flags: dict | None = None) -> dict:
    """确定性打分：severe=3 / narrative=2 / moderate=1；标题命中权重 ×2。"""
    flags = flags or ev_mod.load_flags()
    title = str(it.get("title") or "")
    body = str(it.get("content") or "")[:4000]
    text = f"{title} {body}"

    def _hit(words):
        hits = ev_mod._match(text, words)
        return hits, set(hits) & set(ev_mod._match(title, words))

    sev, sev_t = _hit(flags.get("severe", []))
    mod, mod_t = _hit(flags.get("moderate", []))
    nar, nar_t = _hit(flags.get("narrative", []))
    idx, idx_t = _hit(flags.get("index_event", []))

    score = (3 * len(sev) + 2 * len(nar) + 2 * len(idx) + 1 * len(mod)
             + 3 * len(sev_t) + 2 * len(nar_t) + 2 * len(idx_t) + 1 * len(mod_t))
    words = ([f"S:{w}" for w in sev] + [f"N:{w}" for w in nar]
             + [f"I:{w}" for w in idx] + [f"M:{w}" for w in mod])[:12]
    return {"score": score, "severe": sev, "narrative": nar, "index_event": idx,
            "moderate": mod, "words": words}


# ---------------------------------------------------------------- 被动买盘提取

_AMT = re.compile(r"\$\s*([\d.,]+)\s*(billion|bn|million|m)\b", re.I)
_FLOW = re.compile(r"passive|inflow|bid size|index fund|etf buying|tracking fund|买盘|被动|流入|权重", re.I)


def extract_passive_flow(text: str) -> list[dict]:
    """从文本里抓「被动买盘/流入」相关的金额（$X billion / million → 统一为 bn）。

    2026-12-21 新增：ANT 入纳指这类事件的量级核心就是「被动买盘有多少」。
    只做正则提取（确定性），是否「利好/已定价」由模型判断。
    """
    t = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", str(text or ""))
    t = re.sub(r"[*#`>]+", "", t)
    t = re.sub(r"\s+", " ", t).strip()
    out: list[dict] = []
    for s in re.split(r"(?<=[.!?。！？])\s+", t):
        if not _FLOW.search(s):
            continue
        for m in _AMT.finditer(s):
            try:
                v = float(m.group(1).replace(",", ""))
            except ValueError:
                continue
            unit = m.group(2).lower()
            bn = v if unit.startswith("b") else v / 1000.0
            if bn <= 0:
                continue
            out.append({"usd_bn": round(bn, 2), "text": s.strip()[:140]})
    return out


# ---------------------------------------------------------------- 价格异动

def price_context(symbol: str, provider=None) -> dict:
    """价格/量能的确定性上下文：判断「新闻是否配着异动」。"""
    try:
        p = provider or get_provider()
        df = completed_bars(p.kline(symbol, "day", 120))
        if len(df) < 20:
            return {}
        c = df["close"].astype(float)
        chg1 = (c.iloc[-1] / c.iloc[-2] - 1) * 100
        chg5 = (c.iloc[-1] / c.iloc[-6] - 1) * 100
        atr = float(ind.adx(df, 14)["atr"].iloc[-1])
        atr_pct = atr / float(c.iloc[-1]) * 100 if c.iloc[-1] else 0.0
        vol = df["volume"].astype(float)
        vm = float(vol.tail(20).mean())
        vol_ratio = float(vol.iloc[-1] / vm) if vm > 0 else None
        move = (abs(chg1) >= max(3.0, 0.8 * atr_pct)) or (abs(chg5) >= 2 * atr_pct) \
            or (vol_ratio is not None and vol_ratio >= 1.5)
        return {"chg1_pct": round(chg1, 2), "chg5_pct": round(chg5, 2),
                "atr_pct": round(atr_pct, 2),
                "vol_ratio": round(vol_ratio, 2) if vol_ratio is not None else None,
                "price_move": bool(move)}
    except Exception:
        return {}


# ---------------------------------------------------------------- 主函数

def _jin10_flash(symbol: str, days: int, flags: dict, limit: int = 8) -> list[dict]:
    """金十快讯补充（2026-12-28 新增）：按标的搜中文快讯，评分并按相关度排序。

    失败一律静默返回 []（MCP 不可用不应阻断主审计）。
    """
    try:
        import jin10_client as j10
        items = j10.search_flash_for_symbol(symbol, limit=30, days=days)
    except Exception:
        return []
    out: list[dict] = []
    for it in items:
        sc = score_item({"title": "", "content": it.get("content", "")}, flags)
        out.append({
            "time": it.get("time", ""),
            "content": str(it.get("content") or "").replace("\n", " ").strip(),
            "url": it.get("url", ""),
            "score": sc["score"],
            "words": sc["words"][:4],
        })
    out.sort(key=lambda x: (x.get("score", 0), x.get("time", "")), reverse=True)
    return out[:limit]


def audit(symbol: str, top: int = 5, days: int = 5,
          with_body: bool = True, excerpt: int = 420, list_max: int = 30,
          with_jin10: bool = False) -> dict:
    items = fetch_news(symbol, count=40, days=days)
    flags = ev_mod.load_flags()
    if with_body and items:
        # 先按标题粗筛：要抓正文的 = 最新 top 条 + 标题命中关键词的（最多多抓 4 条）
        for it in items:
            it["_score"] = score_item(it, flags)
        ids: list[str] = []
        for it in items[:top] + [x for x in items if x["_score"]["score"] > 0]:
            i = str(it.get("id") or "")
            if i and i not in ids:
                ids.append(i)
        fetch_bodies(items, ids[: top + 4])
    for it in items:
        it["_score"] = score_item(it, flags)

    burst = ev_mod.news_burst(items)
    pc = price_context(symbol)
    flagged = [it for it in items if it["_score"]["score"] > 0]

    must: list[dict] = []
    for it in flagged + items:
        if it not in must:
            must.append(it)
        if len(must) >= top:
            break
    must.sort(key=lambda x: x.get("_ts") or datetime.min.replace(tzinfo=timezone.utc), reverse=True)

    # 指数事件线索（纳入/再平衡/被动买盘）+ 被动买盘金额提取
    idx_items = [it for it in items if it["_score"].get("index_event")]
    hints: list[dict] = []
    seen = set()
    for it in idx_items[:6]:
        for h in extract_passive_flow(f"{it.get('title', '')} {it.get('content', '')}"):
            key = (h["usd_bn"], h["text"][:40])
            if key in seen:
                continue
            seen.add(key)
            hints.append({**h, "title": str(it.get("title") or "")[:80]})
    hints = hints[:6]

    # 金十快讯补充（可选）：中文 7x24 快讯，覆盖个股；仅作线索，判断仍由模型做
    jin10_flash = _jin10_flash(symbol, days, flags) if with_jin10 else []

    return {
        "symbol": symbol,
        "as_of": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "days": days,
        "total": len(items),
        "burst": burst,
        "price": pc,
        "flagged_count": len(flagged),
        "index_events": [{
            "at": str(it.get("published_at") or "")[:16],
            "title": str(it.get("title") or "")[:110],
            "words": it["_score"].get("index_event", [])[:4],
        } for it in idx_items[:6]],
        "passive_flow_hints": hints,
        "jin10_flash": jin10_flash,
        # 标题全览：即使排名没进 top，模型也能看到标题并决定要不要读正文
        "headlines": [{
            "at": str(it.get("published_at") or "")[5:16],
            "title": str(it.get("title") or "")[:110],
            "hit": it["_score"]["words"][:3],
        } for it in items[:list_max]],
        "must_read": [{
            "id": it.get("id"),
            "title": str(it.get("title") or "")[:120],
            "at": str(it.get("published_at") or "")[:16],
            "score": it["_score"]["score"],
            "words": it["_score"]["words"],
            "excerpt": _excerpt(it.get("content", ""), excerpt),
        } for it in must],
    }


def format_digest(res: dict) -> str:
    L = [f"📰 新闻审计 · {res['symbol']}（{res['as_of']}，近 {res.get('days', 5)} 天共 {res['total']} 条）"]
    b = res.get("burst") or {}
    base_txt = (f"基线 {b.get('baseline_per_day')}/日（阈值 {b.get('threshold')}）"
                if b.get("baseline_per_day") else f"无可比基线（按绝对阈值 {int(b.get('threshold') or 8)} 条）")
    if b.get("burst"):
        L.append(f"  ⚠️ 新闻密集：近24h {b.get('recent_24h')} 条 / 近48h {b.get('recent_48h')} 条"
                 f" vs {base_txt} → 必须通读正文")
    else:
        L.append(f"  新闻密度正常：近48h {b.get('recent_48h')} 条 vs {base_txt}")
    pc = res.get("price") or {}
    if pc:
        flag = "⚠️ 价格异动" if pc.get("price_move") else "价格无异动"
        L.append(f"  {flag}：1日 {pc.get('chg1_pct'):+.2f}% / 5日 {pc.get('chg5_pct'):+.2f}% /"
                 f" ATR {pc.get('atr_pct')}% / 量比 {pc.get('vol_ratio')}")
    ie = res.get("index_events") or []
    if ie:
        L.append(f"  🏷 指数事件线索 {len(ie)} 条（纳入/再平衡/被动买盘）→ 要分清「短期是否已定价」与「长期是否利多」：")
        for it in ie[:4]:
            L.append(f"     [{it['at']}] {it['title']}")
        for h in (res.get("passive_flow_hints") or [])[:4]:
            L.append(f"     💰 被动买盘线索 ${h['usd_bn']:.1f}B ← {h['text'][:110]}")
    hl = res.get("headlines") or []
    if hl:
        L.append(f"  ── 近期标题全览（{len(hl)} 条，时间倒序）──")
        for h in hl:
            mark = "  ← " + " ".join(h["hit"]) if h.get("hit") else ""
            L.append(f"    [{h['at']}] {h['title']}{mark}")
    L.append(f"  ── 必读 {len(res['must_read'])} 条正文（关键词命中 {res.get('flagged_count', 0)} 条，其余取最新）──")
    for i, it in enumerate(res["must_read"], 1):
        w = ("  ← " + " ".join(it["words"][:6])) if it["words"] else ""
        L.append(f"  {i}) [{it['at']}] {it['title']}{w}")
        if it["excerpt"]:
            L.append(f"     正文：{it['excerpt']}")
    jf = res.get("jin10_flash") or []
    if jf:
        L.append(f"  ── 📡 金十快讯补充 {len(jf)} 条（中文快讯，相关度优先）──")
        for it in jf:
            tt = str(it.get("time") or "")[5:16].replace("T", " ")
            c = str(it.get("content") or "").replace("\n", " ")
            w = ("  ← " + " ".join(it.get("words") or [])) if it.get("words") else ""
            L.append(f"    [{tt}] {c[:160]}{'…' if len(c) > 160 else ''}{w}")
        L.append("    ↑ 金十快讯只有一段话，原文链接在 json 的 url 字段；要深挖用 jin10_client.py news <关键词>")
    L.append("  ↑ 以上只是事实摘录。利多/利空/中性、已定价/未定价，由模型判断后写入报告「重大新闻核对」；"
             "指数纳入/被动买盘要另写「短期（是否已定价）vs 长期（中性偏多）」。")
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser(description="新闻审计：抓正文 + 算密度 + 出必读清单")
    ap.add_argument("--symbol", help="单个标的，如 NVDA.US")
    ap.add_argument("--symbols", nargs="+", help="多个标的")
    ap.add_argument("--top", type=int, default=5, help="每个标的必读正文条数（默认 5）")
    ap.add_argument("--days", type=int, default=5, help="回看天数（默认 5）")
    ap.add_argument("--excerpt", type=int, default=420, help="正文摘录字符数（默认 420）")
    ap.add_argument("--list-max", type=int, default=30, dest="list_max", help="标题全览最多显示条数（默认 30）")
    ap.add_argument("--no-body", action="store_true", dest="no_body", help="不抓正文（只看标题）")
    ap.add_argument("--jin10", action="store_true", help="附带金十快讯（需已配置 jin10 MCP token）")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    syms = ([a.symbol] if a.symbol else []) + (a.symbols or [])
    if not syms:
        ap.error("给 --symbol 或 --symbols")

    out = []
    for s in syms:
        r = audit(s, top=a.top, days=a.days, with_body=not a.no_body,
                  excerpt=a.excerpt, list_max=a.list_max, with_jin10=a.jin10)
        out.append(r)
        if not a.json:
            print(format_digest(r))
            print()
    if a.json:
        print(json.dumps(out if len(out) > 1 else out[0], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
