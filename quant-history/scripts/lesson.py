#!/usr/bin/env python3
"""经验库：沉淀可复用的规律

为什么需要：每次分析都会发现一些规律（比如「MU 250日涨 200% 后中期必转跌」），
但这些发现散在报告里，下次分析时想不起来。经验库存下来，下次分析前先读。

一条经验 = 一句可检验的判断 + 证据 + 适用条件 + 失效条件

用法：
    # 新增
    python3 lesson.py add "存储周期见顶特征" \\
        --claim "250日涨幅>150%且60日跌幅>15%，大概率是周期顶" \\
        --evidence "MU 2026-12: 250日+214%, 60日-22.6%" \\
        --scope "存储/半导体周期股" \\
        --invalid "若创新高突破前高，则周期继续"

    # 查看
    python3 lesson.py list
    python3 lesson.py list --tag 周期
    python3 lesson.py search 相关性

    # 标记验证状态
    python3 lesson.py verify <id> --result hit|miss|pending
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
CFG_PATH = HERE.parent / "config" / "paths.json"


def load_cfg() -> dict:
    return json.loads(CFG_PATH.read_text(encoding="utf-8"))


def lessons_dir() -> Path:
    cfg = load_cfg()
    root = Path(cfg["root"]).expanduser()
    d = root / cfg["dirs"]["lessons"]
    d.mkdir(parents=True, exist_ok=True)
    return d


def index_path(d: Path) -> Path:
    return d / "index.json"


def load_index(d: Path) -> list[dict]:
    p = index_path(d)
    if not p.exists():
        return []
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return []


def save_index(d: Path, items: list[dict]) -> None:
    index_path(d).write_text(
        json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")


def next_id(items: list[dict]) -> str:
    n = 0
    for it in items:
        m = re.match(r"L(\d+)", it.get("id", ""))
        if m:
            n = max(n, int(m.group(1)))
    return f"L{n + 1:03d}"


def cmd_add(a) -> int:
    d = lessons_dir()
    items = load_index(d)
    lid = next_id(items)

    item = {
        "id": lid,
        "created_at": datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(),
        "title": a.title,
        "claim": a.claim,
        "evidence": a.evidence,
        "scope": a.scope,
        "invalid": a.invalid,
        "tags": [t.strip() for t in (a.tag or "").split(",") if t.strip()],
        "status": "pending",
        "verified_at": None,
        "notes": "",
    }
    items.append(item)
    save_index(d, items)

    # 同时写一份可读的 Markdown
    # Python3 的 \\w 默认匹配 Unicode（含中文），只需排除非单词字符
    safe = re.sub(r"[^\w]+", "-", a.title).strip("-")[:40] or "lesson"
    md = d / f"{lid}_{safe}.md"
    md.write_text(f"""# {lid} · {a.title}

> 创建：{item['created_at'][:10]} ｜ 状态：待验证

## 判断

{a.claim}

## 证据

{a.evidence}

## 适用范围

{a.scope or '（未指定）'}

## 失效条件

{a.invalid or '（未指定——这条经验不可证伪，建议补充）'}

## 验证记录

（尚无）
""", encoding="utf-8")

    print(f"✅ 已新增 {lid}：{a.title}")
    print(f"   {md}")
    if not a.invalid:
        print("   ⚠️ 未写失效条件——这条经验无法证伪，建议补上")
    return 0


def cmd_list(a) -> int:
    d = lessons_dir()
    items = load_index(d)
    if not items:
        print("经验库为空。用 add 添加第一条。")
        return 0

    if a.tag:
        items = [i for i in items if a.tag in i.get("tags", [])]
    if a.status:
        items = [i for i in items if i.get("status") == a.status]

    if not items:
        print("无匹配条目。")
        return 0

    print(f"{'ID':<6}{'状态':<8}{'标题':<28}{'标签'}")
    print("-" * 72)
    for i in items:
        tags = ",".join(i.get("tags", []))
        print(f"{i['id']:<6}{i.get('status',''):<8}{i['title'][:26]:<28}{tags}")
    print(f"\n共 {len(items)} 条。用 search 看详情。")
    return 0


def cmd_search(a) -> int:
    d = lessons_dir()
    items = load_index(d)
    kw = a.keyword.lower()
    hits = [i for i in items
            if kw in json.dumps(i, ensure_ascii=False).lower()]
    if not hits:
        print(f"未找到含「{a.keyword}」的经验。")
        return 0
    for i in hits:
        print(f"\n{'='*60}\n{i['id']} · {i['title']}  [{i.get('status')}]\n{'='*60}")
        print(f"判断：{i['claim']}")
        print(f"证据：{i['evidence']}")
        if i.get("scope"):
            print(f"适用：{i['scope']}")
        if i.get("invalid"):
            print(f"失效：{i['invalid']}")
    return 0


def cmd_verify(a) -> int:
    d = lessons_dir()
    items = load_index(d)
    for i in items:
        if i["id"] == a.id:
            i["status"] = a.result
            i["verified_at"] = datetime.now(ZoneInfo("Asia/Shanghai")).isoformat()
            if a.note:
                i["notes"] = a.note
            save_index(d, items)
            print(f"✅ {a.id} 状态更新为 {a.result}")
            return 0
    print(f"未找到 {a.id}", file=sys.stderr)
    return 1


def main():
    ap = argparse.ArgumentParser(description="经验库")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("add", help="新增经验")
    p.add_argument("title")
    p.add_argument("--claim", required=True, help="一句可检验的判断")
    p.add_argument("--evidence", required=True, help="支撑数据")
    p.add_argument("--scope", default="", help="适用条件")
    p.add_argument("--invalid", default="", help="失效条件（强烈建议填）")
    p.add_argument("--tag", default="", help="标签，逗号分隔")
    p.set_defaults(func=cmd_add)

    p = sub.add_parser("list", help="列出")
    p.add_argument("--tag", default=None)
    p.add_argument("--status", default=None, choices=["pending", "hit", "miss"])
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("search", help="搜索详情")
    p.add_argument("keyword")
    p.set_defaults(func=cmd_search)

    p = sub.add_parser("verify", help="标记验证结果")
    p.add_argument("id")
    p.add_argument("--result", required=True, choices=["hit", "miss", "pending"])
    p.add_argument("--note", default="")
    p.set_defaults(func=cmd_verify)

    a = ap.parse_args()
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
