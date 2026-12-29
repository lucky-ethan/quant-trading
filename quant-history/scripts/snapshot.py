#!/usr/bin/env python3
"""历史快照：跑一次观察池特征并存档

为什么存档：单次统计只能看"现在长什么样"，存下来才能对比
"上次判断对不对"「策略改动有没有效果」。

用法：
    python3 snapshot.py                       # 全池快照
    python3 snapshot.py --group ai_semis      # 单组
    python3 snapshot.py --note "策略v2前基线"  # 带说明
    python3 snapshot.py --no-compare          # 不做自动对比
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

# --- 跨 skill 路径引导（勿删）---
import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _bootstrap as _bs
_bs.ensure_paths("history", _Path(__file__).resolve().parent.parent)
# --- end ---

HERE = Path(__file__).resolve().parent
SKILL_ROOT = HERE.parent
CFG_PATH = SKILL_ROOT / "config" / "paths.json"


def _wf_path(*parts: str) -> Path:
    """quant-workflow 下的路径（随项目位置定位，不写死 ~/.workbuddy）。"""
    root = _bs.find_root(SKILL_ROOT)
    if root is None:
        raise RuntimeError(
            "找不到 quant 项目根目录（quant-* 需与 quant-core 平级）；"
            "可设置环境变量 QUANT_SKILLS_ROOT=/path/to/parent")
    return root.joinpath("quant-workflow", *parts)


def load_cfg() -> dict:
    return json.loads(CFG_PATH.read_text(encoding="utf-8"))


def resolve_root(cfg: dict) -> Path:
    raw = cfg.get("root", "~/work/AI量化/历史借鉴")
    return Path(raw).expanduser()


def run_stats(group: str) -> dict:
    """调用 watchlist_stats.py 拿结构化数据（复用 quant-workflow 的统计能力）"""
    script = _wf_path("scripts", "watchlist_stats.py")
    if not script.exists():
        raise RuntimeError(f"找不到统计脚本：{script}")
    r = subprocess.run(
        [sys.executable, str(script), "--group", group, "--json"],
        capture_output=True, text=True, timeout=600,
        cwd=str(script.parent),
    )
    if r.returncode != 0:
        raise RuntimeError(f"统计失败：{(r.stderr or r.stdout)[:300]}")
    # 输出前面可能有日志行，取最后一个 JSON 对象
    txt = r.stdout
    i = txt.find("{")
    if i < 0:
        raise RuntimeError("统计脚本未返回 JSON")
    return json.loads(txt[i:])


def to_markdown(data: dict, note: str, stamp: str, group: str) -> str:
    rows = [r for r in data.get("rows", []) if not r.get("error")]
    lines = [
        f"# 观察池快照 · {stamp}",
        "",
        f"> 分组 `{group}` ｜ 标的 {len(rows)} 只 ｜ 基准 {data.get('bench', 'QQQ.US')}",
    ]
    if note:
        lines.append(f"> 备注：{note}")
    lines += ["", "## 特征", "",
              "| 标的 | 收盘 | regime | ADX | RSI | 距MA20 | 距MA50 | 5日 | 20日 | 60日 | 250日 | 年化波动 | 最大回撤 |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]

    def v(x, suf=""):
        return f"{x}{suf}" if x is not None else "—"

    for r in rows:
        lines.append(
            f"| {r['symbol']} | {r['close']} | {r['regime']} | {v(r['adx'])} | {v(r['rsi'])} | "
            f"{v(r['ma20_dev'])} | {v(r['ma50_dev'])} | {v(r['r5'])} | {v(r['r20'])} | "
            f"{v(r['r60'])} | {v(r['r250'])} | {v(r['ann_vol'])} | {v(r['max_dd'])} |")

    lines += ["", "## 相关性", "", "| 标的 | vs QQQ | vs NVDA |", "|---|---|---|"]
    for r in rows:
        lines.append(f"| {r['symbol']} | {v(r.get('corr_qqq'))} | {v(r.get('corr_nvda'))} |")
    return "\n".join(lines) + "\n"


def previous_snapshot(snap_dir: Path, current: Path) -> Path | None:
    files = sorted(snap_dir.glob("*.json"), key=lambda p: p.name)
    prev = [f for f in files if f != current]
    return prev[-1] if prev else None


def main():
    ap = argparse.ArgumentParser(description="历史快照存档")
    ap.add_argument("--group", default="all")
    ap.add_argument("--note", default="", help="这次快照的说明，如「策略v2前基线」")
    ap.add_argument("--no-compare", action="store_true")
    a = ap.parse_args()

    cfg = load_cfg()
    root = resolve_root(cfg)
    snap_dir = root / cfg["dirs"]["snapshots"]
    cmp_dir = root / cfg["dirs"]["comparisons"]
    snap_dir.mkdir(parents=True, exist_ok=True)
    cmp_dir.mkdir(parents=True, exist_ok=True)

    now = datetime.now(ZoneInfo("Asia/Shanghai"))
    stamp = now.strftime("%Y-%m-%d_%H%M")
    tag = a.group if a.group != "all" else "all"
    base = f"{stamp}_{tag}"

    print(f"[快照] {now:%Y-%m-%d %H:%M} 分组 {tag} …", flush=True)
    data = run_stats(a.group)

    payload = {
        "taken_at": now.isoformat(),
        "group": a.group,
        "note": a.note,
        "data": data,
    }
    jp = snap_dir / f"{base}.json"
    mp = snap_dir / f"{base}.md"
    jp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    mp.write_text(to_markdown(data, a.note, stamp, a.group), encoding="utf-8")

    latest = snap_dir / "latest.json"
    try:
        if latest.is_symlink() or latest.exists():
            latest.unlink()
        shutil.copy2(jp, latest)
    except Exception:
        pass

    ok = len([r for r in data.get("rows", []) if not r.get("error")])
    print(f"  ✅ {jp.name}（{ok} 只）")
    print(f"  ✅ {mp.name}")

    # 自动对比
    if cfg.get("snapshot", {}).get("auto_compare_with") == "previous" and not a.no_compare:
        prev = previous_snapshot(snap_dir, jp)
        if prev:
            print(f"\n[对比] 与上次 {prev.stem} …")
            r = subprocess.run(
                [sys.executable, str(HERE / "compare.py"),
                 "--from", str(prev), "--to", str(jp)],
                capture_output=True, text=True, timeout=120,
            )
            print(r.stdout.strip() or r.stderr[:300])
        else:
            print("\n[对比] 这是第一份快照，无历史可比")
    return 0


if __name__ == "__main__":
    sys.exit(main())
