#!/usr/bin/env python3
"""金十数据 MCP 客户端（HTTP JSON-RPC，只读，仅标准库）

数据源：金十数据智能开放平台 MCP（https://mcp.jin10.com/mcp）
提供四类数据：
  - 行情：get_quote / get_kline（97 个品种：黄金、原油、外汇、各国指数；**不含美股个股**）
  - 快讯：list_flash / search_flash（7x24 快讯，覆盖个股）
  - 资讯：list_news / search_news / get_news（深度文章）
  - 日历：list_calendar（当前自然周，含 star / actual / consensus / affect_txt）

Token 来源（不落仓库）：
  1) 环境变量 JIN10_TOKEN（可带或不带 "Bearer " 前缀）
  2) 本机 WorkBuddy 配置 ~/.workbuddy/mcp.json 的 mcpServers.jin10.headers.Authorization

用法：
    python3 jin10_client.py check                       # 连通性 + token 是否就绪
    python3 jin10_client.py calendar --star 3           # 本周 3 星及以上财经日历
    python3 jin10_client.py flash 英伟达 [--limit 10]    # 搜快讯
    python3 jin10_client.py news 美联储                  # 搜资讯
    python3 jin10_client.py quote XAUUSD                # 实时报价
    python3 jin10_client.py codes --search 黄金          # 可查品种列表
    python3 jin10_client.py calendar --star 3 --json

作为模块：
    from jin10_client import calendar_highlights, search_flash_for_symbol
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request

DEFAULT_URL = "https://mcp.jin10.com/mcp"
_MCP_JSON = "~/.workbuddy/mcp.json"


class Jin10Error(RuntimeError):
    """金十 MCP 调用失败（网络 / token / 协议错误）。"""


# ---------------------------------------------------------------- 配置


def _load_cfg() -> tuple[str, str | None]:
    """返回 (serverUrl, token)。先读本机 mcp.json，再用环境变量覆盖。"""
    url, token = DEFAULT_URL, None
    try:
        from pathlib import Path

        p = Path(_MCP_JSON).expanduser()
        if p.exists():
            d = json.loads(p.read_text(encoding="utf-8"))
            srv = (d.get("mcpServers") or {}).get("jin10") or {}
            if srv.get("serverUrl"):
                url = str(srv["serverUrl"])
            auth = str((srv.get("headers") or {}).get("Authorization") or "")
            if auth.lower().startswith("bearer "):
                token = auth.split(" ", 1)[1].strip()
            elif auth:
                token = auth.strip()
    except Exception:
        pass
    env_tok = os.environ.get("JIN10_TOKEN")
    if env_tok:
        token = env_tok.replace("Bearer ", "").strip()
    env_url = os.environ.get("JIN10_MCP_URL")
    if env_url:
        url = env_url
    return url, token


def available() -> bool:
    """token 是否已就绪（不代表网络可达）。"""
    return bool(_load_cfg()[1])


# ---------------------------------------------------------------- 协议


def _parse_body(raw: str) -> dict:
    """解析 MCP 响应：兼容 SSE（data: {...}）与纯 JSON。"""
    raw = (raw or "").strip()
    if not raw:
        return {}
    if raw.startswith("{"):
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            pass
    # SSE：可能多行 data: 或多条 event
    for line in raw.splitlines():
        line = line.strip()
        if line.startswith("data:"):
            body = line[5:].strip()
            if body:
                try:
                    return json.loads(body)
                except json.JSONDecodeError:
                    continue
    try:
        return json.loads(raw)
    except json.JSONDecodeError as e:
        raise Jin10Error(f"无法解析响应：{raw[:120]}") from e


def rpc(method: str, params: dict | None = None, timeout: int = 30) -> dict:
    """发一次 JSON-RPC 请求（stateless HTTP：每次独立 POST）。"""
    url, token = _load_cfg()
    if not token:
        raise Jin10Error(
            "未找到金十 token：在 ~/.workbuddy/mcp.json 配置 mcpServers.jin10 "
            "（headers.Authorization）或设环境变量 JIN10_TOKEN"
        )
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "Authorization": f"Bearer {token}",
    }
    payload: dict = {"jsonrpc": "2.0", "id": 1, "method": method}
    if params:
        payload["params"] = params
    req = urllib.request.Request(
        url, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers=headers, method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        raise Jin10Error(f"HTTP {e.code}（token 失效或额度用尽？）") from e
    except Exception as e:  # noqa: BLE001 - 网络异常统一转 Jin10Error
        raise Jin10Error(f"{type(e).__name__}: {e}") from e
    return _parse_body(raw)


def call_tool(name: str, arguments: dict | None = None) -> dict:
    """调一个 MCP 工具，返回解析后的 JSON（失败抛 Jin10Error）。"""
    res = rpc("tools/call", {"name": name, "arguments": arguments or {}})
    if res.get("error"):
        raise Jin10Error(str(res["error"])[:200])
    result = res.get("result") or {}
    if result.get("isError"):
        txt = " ".join(c.get("text", "") for c in (result.get("content") or []))
        raise Jin10Error(f"工具 {name} 返回错误：{txt[:200]}")
    txt = "\n".join(c.get("text", "") for c in (result.get("content") or [])
                    if isinstance(c, dict)).strip()
    if not txt:
        return {}
    try:
        return json.loads(txt)
    except json.JSONDecodeError:
        return {"raw": txt}


def _data(res: dict):
    """把 {"status":200,"data":...} 拆出 data。"""
    if isinstance(res, dict) and "data" in res:
        return res["data"]
    return res


# ---------------------------------------------------------------- 工具封装


def get_quote(code: str) -> dict:
    """实时报价。code 如 XAUUSD / SPX / USOIL（见 codes()）。"""
    return _data(call_tool("get_quote", {"code": code})) or {}


def get_kline(code: str, count: int = 100, start_ts: int | None = None) -> list[dict]:
    """分钟级 K 线（最多 100 根，范围 24 小时内）。"""
    args: dict = {"code": code, "count": min(int(count), 100)}
    if start_ts is not None:
        args["time"] = int(start_ts)
    d = _data(call_tool("get_kline", args)) or {}
    return list(d.get("klines") or []) if isinstance(d, dict) else []


def list_calendar() -> list[dict]:
    """当前自然周（周一–周日）财经日历。

    每项字段：title / pub_time / star / actual / consensus / previous / revised / affect_txt
    """
    d = _data(call_tool("list_calendar", {}))
    if isinstance(d, list):
        return d
    if isinstance(d, dict):
        for k in ("items", "list", "data"):
            if isinstance(d.get(k), list):
                return d[k]
    return []


def calendar_highlights(star_min: int = 3, keyword: str | None = None) -> list[dict]:
    """筛出星级 >= star_min 的日历事件（可选按标题关键词过滤）。"""
    out = []
    for it in list_calendar():
        try:
            star = int(it.get("star") or 0)
        except (TypeError, ValueError):
            star = 0
        if star < star_min:
            continue
        if keyword and keyword.lower() not in str(it.get("title") or "").lower():
            continue
        out.append(it)
    return out


def search_flash(keyword: str, limit: int = 150) -> list[dict]:
    """关键词搜快讯（最多 150 条，不支持翻页）。返回 items 列表。"""
    d = _data(call_tool("search_flash", {"keyword": keyword}))
    items = (d.get("items") if isinstance(d, dict) else None) or []
    return items[:limit]


def list_flash(cursor: str | None = None) -> dict:
    """快讯分页（返回 {items, next_offset, has_more}）。"""
    res = call_tool("list_flash", {"cursor": cursor} if cursor else {})
    d = _data(res)
    return d if isinstance(d, dict) else {"items": d or []}


def search_news(keyword: str, cursor: str | None = None) -> dict:
    """文章搜索（游标分页）。返回 {items, next_offset, has_more}。"""
    args: dict = {"keyword": keyword}
    if cursor:
        args["cursor"] = cursor
    d = _data(call_tool("search_news", args))
    return d if isinstance(d, dict) else {"items": d or []}


def get_news(news_id: str) -> dict:
    """文章详情（完整正文）。"""
    return _data(call_tool("get_news", {"id": str(news_id)})) or {}


def codes() -> list[dict]:
    """可查询的行情品种列表（来自 resource quote://codes）。"""
    res = rpc("resources/read", {"uri": "quote://codes"})
    for c in ((res.get("result") or {}).get("contents") or []):
        try:
            d = json.loads(c.get("text") or "{}")
            if isinstance(d.get("data"), list):
                return d["data"]
        except Exception:
            continue
    return []


# ---------------------------------------------------------------- 标的别名 / 快讯检索

# 只用于「用中文搜快讯」——金十快讯以中文为主；搜到的是线索，标题/正文仍需模型判断
_ALIASES: dict[str, list[str]] = {
    "NVDA": ["英伟达"], "AVGO": ["博通"], "AMD": ["超威"], "MU": ["美光"],
    "INTC": ["英特尔"], "MSFT": ["微软"], "GOOGL": ["谷歌"], "AMZN": ["亚马逊"],
    "META": ["Meta"], "AAPL": ["苹果"], "TSLA": ["特斯拉"], "ANT": ["Anthropic"],
    "SPCX": ["SpaceX"], "SMH": ["半导体"], "SPY": ["标普500"], "QQQ": ["纳指"],
}


def keywords_for(symbol: str) -> list[str]:
    """标的 → 快讯搜索关键词（先代码、再中文别名）。"""
    base = str(symbol).split(".")[0].strip().upper()
    out: list[str] = []
    for k in [base, *_ALIASES.get(base, [])]:
        if k and k not in out:
            out.append(k)
    return out


def _flash_dt(it: dict):
    from datetime import datetime

    t = it.get("time") or it.get("show_time") or ""
    try:
        return datetime.fromisoformat(str(t).replace("Z", "+00:00"))
    except Exception:
        return None


def search_flash_for_symbol(symbol: str, limit: int = 12, days: int | None = None) -> list[dict]:
    """按标的搜快讯（多关键词去重，按时间倒序）。

    返回项统一为：{time, content, url, kw}
    """
    from datetime import datetime, timedelta, timezone

    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)) if days else None
    seen: set[str] = set()
    out: list[dict] = []
    for kw in keywords_for(symbol)[:2]:        # 代码 + 一个中文别名，控制调用次数
        try:
            items = search_flash(kw, limit=150)
        except Jin10Error:
            continue
        for it in items:
            content = str(it.get("content") or it.get("title") or "").strip()
            if not content:
                continue
            key = content[:60]
            if key in seen:
                continue
            dt = _flash_dt(it)
            if cutoff is not None and dt is not None and dt.astimezone(timezone.utc) < cutoff:
                continue
            seen.add(key)
            out.append({"time": str(it.get("time") or ""), "content": content,
                        "url": str(it.get("url") or ""), "kw": kw})
            if len(out) >= limit:
                break
        if len(out) >= limit:
            break
    out.sort(key=lambda x: x["time"], reverse=True)
    return out[:limit]


# ---------------------------------------------------------------- 展示


def format_calendar(items: list[dict], limit: int = 30) -> str:
    if not items:
        return "（本周无符合条件的事件）"
    L = [f"📅 金十财经日历 · {len(items)} 条（按时间）"]
    for it in items[:limit]:
        star = "★" * int(it.get("star") or 0)
        parts = [f"[{it.get('pub_time', '')}] {star} {it.get('title', '')}"]
        if it.get("actual") is not None:
            parts.append(f"实际 {it.get('actual')}")
        if it.get("consensus") is not None:
            parts.append(f"预期 {it.get('consensus')}")
        if it.get("previous") is not None:
            parts.append(f"前值 {it.get('previous')}")
        if it.get("affect_txt"):
            parts.append(str(it.get("affect_txt")))
        L.append("  " + " ｜ ".join(parts))
    return "\n".join(L)


def format_flash(items: list[dict], limit: int = 10, width: int = 120) -> str:
    if not items:
        return "（无匹配快讯）"
    L = [f"📡 金十快讯 · {len(items)} 条（时间倒序）"]
    for it in items[:limit]:
        t = str(it.get("time") or "")[5:16].replace("T", " ")
        c = str(it.get("content") or "").replace("\n", " ").strip()
        L.append(f"  [{t}] {c[:width]}{'…' if len(c) > width else ''}")
    return "\n".join(L)


# ---------------------------------------------------------------- CLI


def main() -> int:
    ap = argparse.ArgumentParser(description="金十数据 MCP 客户端（只读）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("check", help="检查 token 与连通性")
    p_cal = sub.add_parser("calendar", help="本周财经日历")
    p_cal.add_argument("--star", type=int, default=3, help="最低星级（默认 3）")
    p_cal.add_argument("--keyword", default=None, help="按标题关键词过滤")
    p_cal.add_argument("--limit", type=int, default=30)
    p_cal.add_argument("--json", action="store_true")

    p_fl = sub.add_parser("flash", help="搜快讯（关键词）")
    p_fl.add_argument("keyword")
    p_fl.add_argument("--limit", type=int, default=10)
    p_fl.add_argument("--days", type=int, default=None, help="只看最近 N 天")
    p_fl.add_argument("--json", action="store_true")

    p_qu = sub.add_parser("quote", help="实时报价（XAUUSD/SPX/USOIL…）")
    p_qu.add_argument("code")
    p_qu.add_argument("--json", action="store_true")

    p_nw = sub.add_parser("news", help="搜资讯（文章）")
    p_nw.add_argument("keyword")
    p_nw.add_argument("--limit", type=int, default=8)
    p_nw.add_argument("--json", action="store_true")

    p_cd = sub.add_parser("codes", help="可查行情品种")
    p_cd.add_argument("--search", default=None)
    p_cd.add_argument("--json", action="store_true")

    a = ap.parse_args()
    try:
        if a.cmd == "check":
            ok = available()
            print(f"token: {'✅ 已配置' if ok else '❌ 未找到'}")
            if ok:
                r = rpc("tools/list")
                tools = [t.get("name") for t in (r.get("result") or {}).get("tools", [])]
                print(f"连通: ✅ 工具 {len(tools)} 个：{' '.join(tools)}")
            return 0 if ok else 1

        if a.cmd == "calendar":
            items = calendar_highlights(a.star, a.keyword)
            print(json.dumps(items, ensure_ascii=False, indent=2) if a.json
                  else format_calendar(items, a.limit))
            return 0

        if a.cmd == "flash":
            items = search_flash_for_symbol(a.keyword, limit=a.limit, days=a.days)
            print(json.dumps(items, ensure_ascii=False, indent=2) if a.json
                  else format_flash(items, a.limit))
            return 0

        if a.cmd == "quote":
            q = get_quote(a.code)
            print(json.dumps(q, ensure_ascii=False, indent=2) if a.json
                  else f"{q.get('name', a.code)} ({q.get('code', a.code)}) "
                       f"{q.get('close', q.get('price', '—'))}  "
                       f"{q.get('ups_percent', '')}%  时间 {q.get('time', '')}")
            return 0

        if a.cmd == "news":
            d = search_news(a.keyword)
            items = (d.get("items") or [])[: a.limit]
            if a.json:
                print(json.dumps(items, ensure_ascii=False, indent=2))
            else:
                for it in items:
                    print(f"[{str(it.get('time', ''))[:16]}] {it.get('title', '')[:90]}  (id={it.get('id')})")
            return 0

        if a.cmd == "codes":
            cs = codes()
            if a.search:
                cs = [c for c in cs if a.search.lower() in str(c.get("name", "") + c.get("code", "")).lower()]
            print(json.dumps(cs, ensure_ascii=False, indent=2) if a.json
                  else "\n".join(f"{c.get('code'):12s} {c.get('name')}" for c in cs[:60]))
            return 0
    except Jin10Error as e:
        print(f"❌ {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
