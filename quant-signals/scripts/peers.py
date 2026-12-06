"""同业对比与行业树下钻

Longbridge 提供的三块能力（此前被忽略）：
  industry-valuation   同行业公司的估值与财务对比（含历史 PE/PB/PS 序列）
  valuation-rank       个股在同一行业的估值分位（89 家中排第几）
  industry-peers       多层级行业树（level 0/1/2，带股票数与涨跌幅）

能回答的问题：
  - 这只股票贵不贵？（同业 PE/PB/PS 对比 + 分位）
  - 它的 ROE/净利率在同业里什么水平？
  - 哪个子行业在涨？里面有哪些公司？

不能回答的：
  - 谁给谁供货（供应链上下游关系）——接口里没有，这是分类关系不是供货关系

用法：
    python3 peers.py --symbol NVDA.US
    python3 peers.py --symbol NVDA.US --peers-only
    python3 peers.py --tree IN00258.US          # 展开子行业树
    python3 peers.py --rank NVDA.US --days 60   # 估值分位历史
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_sys = sys
_sys.path.insert(0, str(Path(__file__).resolve().parent))
import _bootstrap as _bs  # noqa: E402
_bs.ensure_paths("signals", Path(__file__).resolve().parent.parent)

from datetime import datetime  # noqa: E402

from data_adapter import DataError, get_provider  # noqa: E402

BASE = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------- 数据获取

def _num(v) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def peer_comparison(symbol: str) -> dict:
    """同行业对比：返回同业公司的估值与财务指标。"""
    p = get_provider()
    try:
        raw = p._run(["industry-valuation", symbol])
    except (DataError, AttributeError) as e:
        return {"symbol": symbol, "error": f"取数失败：{str(e)[:60]}"}

    items = raw.get("list") or []
    if not items:
        return {"symbol": symbol, "error": "无同业数据"}

    rows = []
    for it in items:
        rows.append({
            "symbol": it.get("symbol"),
            "name": (it.get("name") or "")[:20],
            "price": _num(it.get("price_close")),
            "mkt_cap": _num(it.get("market_value")),
            "pe": _num(it.get("pe")),
            "pb": _num(it.get("pb")),
            "ps": _num(it.get("ps")),
            "roe": _num(it.get("roe")),
            "net_margin": _num(it.get("net_margin")),
            "div_yld": _num(it.get("div_yld")),
            "leverage": _num(it.get("liabilities_assets")),
        })

    # 找出目标公司
    target = next((r for r in rows if (r["symbol"] or "").upper() == symbol.upper()), None)
    if target is None:
        target = rows[0]

    # 计算同业中位数（排除自己）
    others = [r for r in rows if r is not target]
    import statistics as st

    def _med(key):
        vals = [r[key] for r in others if r.get(key) is not None]
        return round(st.median(vals), 2) if vals else None

    median = {k: _med(k) for k in ("pe", "pb", "ps", "roe", "net_margin")}

    # 相对位置判断
    verdict = []
    if target.get("pe") and median.get("pe"):
        diff = target["pe"] / median["pe"] - 1
        verdict.append(("PE", target["pe"], median["pe"], diff))
    if target.get("pb") and median.get("pb"):
        diff = target["pb"] / median["pb"] - 1
        verdict.append(("PB", target["pb"], median["pb"], diff))
    if target.get("roe") is not None and median.get("roe") is not None:
        verdict.append(("ROE", target["roe"], median["roe"],
                        target["roe"] - median["roe"]))

    return {
        "symbol": symbol,
        "peers": len(rows),
        "target": target,
        "median": median,
        "rows": rows,
        "comparison": verdict,
    }


def valuation_rank(symbol: str, days: int = 20) -> dict:
    """个股在同行业中的估值分位（最近 N 天）。"""
    import subprocess
    import shutil

    exe = shutil.which("longbridge")
    if not exe:
        return {"symbol": symbol, "error": "Longbridge CLI 未安装"}

    try:
        r = subprocess.run([exe, "valuation-rank", symbol],
                           capture_output=True, text=True, timeout=60)
        text = r.stdout or ""
        if not text.strip():
            return {"symbol": symbol, "error": "无返回"}

        # 解析表格：日期 + PE/PB/PS/Div 形如 16/89
        lines = [l for l in text.split("\n") if l.strip() and "/" in l]
        parsed = []
        for line in lines[-days:]:
            parts = line.split()
            if not parts:
                continue
            date = parts[0]
            nums = [x for x in parts[1:] if "/" in x]
            if len(nums) < 3:
                continue
            def _f(s):
                a, b = s.split("/")
                return {"rank": int(a), "total": int(b),
                        "pct": round(int(a) / int(b) * 100, 1) if int(b) else None}
            parsed.append({
                "date": date,
                "pe": _f(nums[0]), "pb": _f(nums[1]), "ps": _f(nums[2]),
            })
        if not parsed:
            return {"symbol": symbol, "error": "解析失败（格式可能变化）"}

        latest = parsed[-1]
        return {
            "symbol": symbol,
            "period": f"{parsed[0]['date']} ~ {parsed[-1]['date']}",
            "latest": latest,
            "history": parsed,
            "total_peers": latest["pe"]["total"],
        }
    except Exception as e:
        return {"symbol": symbol, "error": f"{type(e).__name__}: {str(e)[:50]}"}


def industry_tree(industry_symbol: str, max_depth: int = 2) -> dict:
    """展开行业树（含子行业与各层股票数、涨跌幅）。"""
    p = get_provider()

    def walk(node: dict, depth: int = 0) -> dict:
        out = {
            "name": node.get("name", ""),
            "code": node.get("code", ""),
            "level": node.get("level", depth),
            "stock_num": node.get("stock_num", 0),
            "chg": _num(node.get("chg")),
            "ytd_chg": _num(node.get("ytd_chg")),
            "children": [],
        }
        if depth < max_depth:
            for child in (node.get("next") or []):
                out["children"].append(walk(child, depth + 1))
        return out

    try:
        raw = p._run(["industry-peers", industry_symbol])
    except (DataError, AttributeError) as e:
        return {"industry": industry_symbol, "error": f"取数失败：{str(e)[:60]}"}

    chain = raw.get("chain") or {}
    if not chain:
        return {"industry": industry_symbol, "error": "无行业数据"}

    return {"industry": industry_symbol, "tree": walk(chain)}


def industry_rank(market: str = "US") -> list[dict]:
    """行业涨幅排名（用于找强势行业）。"""
    p = get_provider()
    try:
        raw = p._run(["industry-rank", "--market", market])
    except (DataError, AttributeError):
        return []

    out = []
    for grp in (raw.get("items") or []):
        for it in (grp.get("lists") or []):
            out.append({
                "symbol": it.get("symbol"),
                "name": it.get("name"),
                "chg": _num(it.get("chg")),
                "leading": it.get("leading_ticker"),
                "leading_name": it.get("leading_name"),
            })
    return sorted(out, key=lambda x: (x["chg"] or -9), reverse=True)


def sector_members(industry_symbol: str, top_n: int = 20,
                   market: str = "US") -> list[str]:
    """取某行业的成分股。

    做法：用该行业的「领头企业」作为种子，取它的同业对比表；
    再把每个同业当作新种子继续扩展，去重后返回。
    （industry-valuation 只接受个股，没有直接的「行业→成分股」接口）
    """
    rk = industry_rank(market)
    seed = next((r for r in rk if r.get("symbol") == industry_symbol), None)
    if not seed or not seed.get("leading"):
        return []

    mkt = industry_symbol.split(".")[-1]
    queue = [f"{seed['leading']}.{mkt}"]
    seen: set[str] = set()
    result: list[str] = []

    while queue and len(result) < top_n:
        sym = queue.pop(0)
        if sym in seen:
            continue
        seen.add(sym)
        comp = peer_comparison(sym)
        if "error" in comp:
            continue
        for row in comp["rows"]:
            s2 = row.get("symbol")
            if not s2 or s2 in seen:
                continue
            seen.add(s2)          # 立即标记，避免多轮重复
            result.append(s2)
            if len(result) >= top_n:
                break
            queue.append(s2)
    return result


# ---------------------------------------------------------------- 输出

def _fmt(v, suffix="", digits=2):
    if v is None:
        return "—"
    if isinstance(v, float):
        return f"{v:.{digits}f}{suffix}"
    return f"{v}{suffix}"


def render_peers(r: dict) -> str:
    if "error" in r:
        return f"⚠️ {r['symbol']}：{r['error']}"

    t = r["target"]
    m = r["median"]
    lines = [f"## {r['symbol']} 同业对比（共 {r['peers']} 家）", ""]

    lines += [
        "| 指标 | 本公司 | 同业中位 | 相对 |",
        "|---|---|---|---|",
    ]
    for name, val, med, diff in r["comparison"]:
        if name == "ROE":
            rel = f"{diff:+.1f}pp"
        else:
            rel = f"{diff:+.0%}"
        lines.append(f"| {name} | {_fmt(val)} | {_fmt(med)} | {rel} |")

    lines += ["", "**同业明细（按市值排序）**", "",
              "| 代码 | 名称 | 市值 | PE | PB | ROE% | 净利率% | 股息% |",
              "|---|---|---|---|---|---|---|---|"]
    for row in sorted(r["rows"], key=lambda x: -(x["mkt_cap"] or 0))[:10]:
        cap = row["mkt_cap"]
        cap_s = f"{cap/1e9:.0f}B" if cap and cap > 1e9 else _fmt(cap, "", 0)
        mark = "**" if row["symbol"] == r["symbol"] else ""
        lines.append(
            f"| {mark}{row['symbol']}{mark} | {row['name']} | {cap_s} | "
            f"{_fmt(row['pe'])} | {_fmt(row['pb'])} | "
            f"{_fmt(row['roe'], '', 1)} | {_fmt(row['net_margin'], '', 1)} | "
            f"{_fmt(row['div_yld'], '', 2)} |")

    # 一句话结论
    pe_items = [c for c in r["comparison"] if c[0] == "PE"]
    if pe_items:
        _, val, med, diff = pe_items[0]
        if diff < -0.2:
            lines += ["", f"> PE 较同业中位低 {abs(diff):.0%}，估值处于同业偏低位置。"]
        elif diff > 0.2:
            lines += ["", f"> PE 较同业中位高 {diff:.0%}，估值处于同业偏高位置。"]
        else:
            lines += ["", "> PE 与同业中位接近，估值无明显偏离。"]
    return "\n".join(lines)


def render_rank(r: dict) -> str:
    if "error" in r:
        return f"⚠️ {r['symbol']}：{r['error']}"

    lt = r["latest"]
    lines = [f"## {r['symbol']} 同业估值分位（共 {r['total_peers']} 家）", "",
             f"区间：{r['period']}", "",
             "| 指标 | 排名 | 分位 |", "|---|---|---|"]
    for key, label in (("pe", "PE"), ("pb", "PB"), ("ps", "PS")):
        d = lt[key]
        lines.append(f"| {label} | {d['rank']}/{d['total']} | {d['pct']}% |")

    lines += ["", "> 排名数字越小 = 越便宜（1/89 表示同业最便宜，89/89 最贵）。"]

    # 分位背离提示
    pe_pct, pb_pct = lt["pe"]["pct"], lt["pb"]["pct"]
    if pe_pct is not None and pb_pct is not None:
        if pb_pct - pe_pct > 30:
            lines += ["", f"> ⚠️ **PE 分位 {pe_pct}% 与 PB 分位 {pb_pct}% 严重背离**："
                      "PE 便宜而 PB 贵，通常意味着高 ROE 支撑（盈利强、净资产少），"
                      "需确认 ROE 可持续。"]
        elif pe_pct - pb_pct > 30:
            lines += ["", f"> ⚠️ **PE 分位 {pe_pct}% 与 PB 分位 {pb_pct}% 背离**："
                      "PB 便宜而 PE 贵，可能意味着盈利下滑（E 变小导致的 PE 抬升）。"]
    return "\n".join(lines)


def render_tree(r: dict) -> str:
    if "error" in r:
        return f"⚠️ {r['industry']}：{r['error']}"

    lines = [f"## 行业树 · {r['tree']['name']}", ""]

    def walk(node: dict, depth: int = 0):
        indent = "  " * depth
        chg = node.get("chg")
        chg_s = f"{chg*100:+.2f}%" if chg is not None else "—"
        lines.append(f"{indent}- **{node['name']}**（{node['stock_num']} 只，"
                     f"当日 {chg_s}）")
        for c in node.get("children", []):
            walk(c, depth + 1)

    walk(r["tree"])
    return "\n".join(lines)


# ---------------------------------------------------------------- CLI

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbol", help="个股：同业对比 + 估值分位")
    ap.add_argument("--tree", help="行业代码（如 IN00258.US）：展开子行业")
    ap.add_argument("--rank", help="只查估值分位历史")
    ap.add_argument("--days", type=int, default=20)
    ap.add_argument("--peers-only", action="store_true", dest="peers_only")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    if args.tree:
        r = industry_tree(args.tree)
        print(json.dumps(r, ensure_ascii=False, indent=2) if args.json else render_tree(r))
        return

    if args.rank:
        r = valuation_rank(args.rank, args.days)
        print(json.dumps(r, ensure_ascii=False, indent=2) if args.json else render_rank(r))
        return

    if not args.symbol:
        ap.error("需要 --symbol / --tree / --rank 之一")

    comp = peer_comparison(args.symbol)
    rank = None if args.peers_only else valuation_rank(args.symbol, args.days)

    if args.json:
        print(json.dumps({"peers": comp, "rank": rank}, ensure_ascii=False, indent=2))
        return

    print(render_peers(comp))
    if rank:
        print()
        print(render_rank(rank))


if __name__ == "__main__":
    main()
