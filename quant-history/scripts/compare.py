#!/usr/bin/env python3
"""快照对比：找出两次之间的显著变化

用途：
- 复盘：上次判断之后，市场结构变了什么
- 验证：策略改动是否让信号更准
- 预警：regime 切换、波动率突变、相关性漂移

用法：
    python3 compare.py                 # 最近两次
    python3 compare.py --from A --to B # 指定两份快照（文件名或路径）
    python3 compare.py --save          # 同时存一份对比报告
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
SKILL_ROOT = HERE.parent
CFG_PATH = SKILL_ROOT / "config" / "paths.json"


def load_cfg() -> dict:
    return json.loads(CFG_PATH.read_text(encoding="utf-8"))


def resolve(p: str, snap_dir: Path) -> Path:
    path = Path(p).expanduser()
    if path.exists():
        return path
    cand = snap_dir / (p if p.endswith(".json") else f"{p}.json")
    if cand.exists():
        return cand
    raise FileNotFoundError(f"找不到快照：{p}")


def index(rows: list[dict]) -> dict[str, dict]:
    return {r["symbol"]: r for r in rows if not r.get("error")}


def main():
    ap = argparse.ArgumentParser(description="快照对比")
    ap.add_argument("--from", dest="src", default=None)
    ap.add_argument("--to", dest="dst", default=None)
    ap.add_argument("--save", action="store_true")
    a = ap.parse_args()

    cfg = load_cfg()
    root = Path(cfg["root"]).expanduser()
    snap_dir = root / cfg["dirs"]["snapshots"]
    cmp_dir = root / cfg["dirs"]["comparisons"]

    files = sorted(snap_dir.glob("*.json"), key=lambda p: p.name)
    files = [f for f in files if f.name != "latest.json"]
    if len(files) < 2 and not (a.src and a.dst):
        print("快照不足两份，无法对比。先多跑几次 snapshot.py", file=sys.stderr)
        return 2

    src = resolve(a.src, snap_dir) if a.src else files[-2]
    dst = resolve(a.dst, snap_dir) if a.dst else files[-1]

    A = json.loads(src.read_text(encoding="utf-8"))
    B = json.loads(dst.read_text(encoding="utf-8"))
    ia, ib = index(A["data"]["rows"]), index(B["data"]["rows"])

    th = cfg.get("compare", {}).get("significant", {})
    out = [
        f"# 快照对比",
        "",
        f"> 基准：`{src.stem}`  →  `{dst.stem}`",
        f"> 时间：{A.get('taken_at', '')[:10]} → {B.get('taken_at', '')[:10]}",
    ]
    if A.get("note") or B.get("note"):
        out.append(f"> 备注：{A.get('note','')} / {B.get('note','')}")

    # regime 变化
    reg_changes = []
    for sym, rb in ib.items():
        ra = ia.get(sym)
        if ra and ra["regime"] != rb["regime"]:
            reg_changes.append((sym, ra["regime"], rb["regime"]))
    out += ["", "## Regime 变化", ""]
    if reg_changes:
        out += ["| 标的 | 前 | 后 |", "|---|---|---|"]
        out += [f"| {s} | {x} | {y} |" for s, x, y in reg_changes]
    else:
        out.append("无 regime 切换。")

    # 显著数值变化
    fields = [
        ("r60", "60日涨跌", "%", th.get("pct_change_abs", 10)),
        ("ann_vol", "年化波动", "%", th.get("vol_change_abs", 5)),
        ("adx", "ADX", "", th.get("adx_change_abs", 8)),
        ("corr_nvda", "vs NVDA 相关性", "", th.get("corr_change_abs", 0.15)),
    ]
    out += ["", "## 显著变化", ""]
    any_sig = False
    for key, label, unit, limit in fields:
        items = []
        for sym, rb in ib.items():
            ra = ia.get(sym)
            if not ra:
                continue
            va, vb = ra.get(key), rb.get(key)
            if va is None or vb is None:
                continue
            d = vb - va
            if abs(d) >= limit:
                items.append((sym, va, vb, d))
        if items:
            any_sig = True
            out += [f"### {label}（变化 ≥ {limit}{unit}）", "",
                    f"| 标的 | 前 | 后 | 变化 |", "|---|---|---|---|"]
            for sym, va, vb, d in sorted(items, key=lambda x: -abs(x[3])):
                out.append(f"| {sym} | {va} | {vb} | {d:+.1f}{unit} |")
            out.append("")
    if not any_sig:
        out.append("无超过阈值的变化。")

    # 新增/消失标的
    new_syms = set(ib) - set(ia)
    gone = set(ia) - set(ib)
    if new_syms or gone:
        out += ["", "## 标的变动", ""]
        if new_syms:
            out.append(f"- 新增：{', '.join(sorted(new_syms))}")
        if gone:
            out.append(f"- 移除：{', '.join(sorted(gone))}")

    # 一句话结论
    out += ["", "## 一句话", ""]
    if reg_changes:
        ups = sum(1 for _, x, y in reg_changes if "UP" in y)
        downs = sum(1 for _, x, y in reg_changes if "DOWN" in y)
        out.append(f"{len(reg_changes)} 只切换 regime（转多 {ups} / 转空 {downs}）。")
    else:
        out.append("结构未变，原有判断仍然适用（但仍需检查证伪条件）。")

    text = "\n".join(out) + "\n"
    print(text)

    if a.save:
        cmp_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d_%H%M")
        fp = cmp_dir / f"{stamp}_{src.stem}_vs_{dst.stem}.md"
        fp.write_text(text, encoding="utf-8")
        print(f"\n已保存：{fp}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
