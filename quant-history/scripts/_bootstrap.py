"""跨模块路径引导（平台无关）

这个项目可以在任何地方运行——不绑定特定 AI 工具或目录约定。

定位顺序（找到第一个包含 quant-core 的目录即为根）：
  1. 环境变量 QUANT_SKILLS_ROOT（显式指定，优先级最高）
  2. 调用方传入的 this_dir 的父目录（默认情形 <root>/quant-xxx/scripts/）
  3. 从本文件位置向上逐级探测（最多 5 层）
  4. 从当前工作目录向上逐级探测

只要 quant-* 目录平级放在任意位置即可，例如：
    ~/projects/quant/{quant-core, quant-signals, ...}
    ~/.workbuddy/skills/...       （WorkBuddy）
    ~/.claude/skills/...          （Claude Code）
    ./quant/                      （直接放在自己的项目里）
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

# 依赖表从 core/config/_deps.json 读取（单一真相源）
_FALLBACK = {
    "core": [],
    "signals": ["core"],
    "portfolio": ["core"],
    "research": ["core", "signals"],
    "workflow": ["core", "signals", "portfolio", "research"],
    "history": ["workflow"],
}

PREFIX = "quant-"
ENV_ROOT = "QUANT_SKILLS_ROOT"

# 兼容旧引用
DEPENDS = _FALLBACK


def _load_deps(root: Path | None) -> dict:
    if root:
        f = root / f"{PREFIX}core" / "config" / "_deps.json"
        if f.exists():
            try:
                import json
                return json.loads(f.read_text(encoding="utf-8")).get("depends", _FALLBACK)
            except Exception:
                pass
    return _FALLBACK


def _valid(p: Path | None) -> bool:
    return bool(p) and p.exists() and (p / f"{PREFIX}core").exists()


def _walk_up(start: Path, depth: int = 5) -> Path | None:
    cur = start.resolve()
    for _ in range(depth):
        if _valid(cur):
            return cur
        if cur.parent == cur:
            break
        cur = cur.parent
    return None


def find_root(this_dir: Path | None = None) -> Path | None:
    """定位包含所有 quant-* 目录的根目录。"""
    # 1) 环境变量
    env = os.environ.get(ENV_ROOT, "").strip()
    if env:
        p = Path(env).expanduser()
        if _valid(p):
            return p.resolve()

    # 2) 调用方所在 skill 的父目录
    if this_dir:
        parent = Path(this_dir).resolve().parent
        if _valid(parent):
            return parent

    # 3) 从本文件位置向上探测
    r = _walk_up(Path(__file__).resolve().parent)
    if r:
        return r

    # 4) 从当前工作目录向上探测
    return _walk_up(Path.cwd())


# 兼容旧函数名
_skills_root = find_root


def _chain(this: str, deps: dict | None = None) -> list[str]:
    """按依赖顺序展开（去重）。"""
    table = deps or DEPENDS
    order: list[str] = []

    def collect(name: str):
        if name in order:
            return
        for dep in table.get(name, []):
            collect(dep)
        order.append(name)

    collect(this)
    return order


def ensure_paths(this: str, this_dir: Path | None = None) -> list[str]:
    """把 this 及其所有上游依赖的 scripts 加入 sys.path。

    this_dir: 调用方 skill 的根目录（通常是 Path(__file__).parent.parent）。
    找不到根目录时返回空列表——此时应提示用户设置 QUANT_SKILLS_ROOT。
    """
    root = find_root(this_dir)
    if root is None:
        return []

    added = []
    for name in _chain(this, _load_deps(root)):
        p = root / f"{PREFIX}{name}" / "scripts"
        if p.exists():
            s = str(p)
            if s not in sys.path:
                sys.path.insert(0, s)
            added.append(f"{PREFIX}{name}")
    return added


def require(this: str, this_dir: Path | None = None) -> None:
    """确保依赖加载，否则抛出带修复提示的错误。"""
    added = ensure_paths(this, this_dir)
    if not added:
        raise RuntimeError(
            "找不到 quant 项目根目录（应包含 quant-core 等兄弟目录）。\n"
            "请确认 quant-* 目录平级放置，或用环境变量显式指定：\n"
            "  macOS/Linux:  export QUANT_SKILLS_ROOT=/path/to/parent\n"
            '  PowerShell:   $env:QUANT_SKILLS_ROOT="C:\\path\\to\\parent"'
        )


def skill_dir(this: str) -> Path:
    return Path(__file__).resolve().parent.parent


def config_dir(this: str) -> Path:
    d = skill_dir(this) / "config"
    d.mkdir(parents=True, exist_ok=True)
    return d


def output_dir(this: str) -> Path:
    d = skill_dir(this) / "output"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _selftest():
    root = find_root()
    print(f"项目根目录：{root}")
    if root is None:
        print(f"❌ 未找到，请设置环境变量 {ENV_ROOT}")
        return
    for name in DEPENDS:
        print(f"  {PREFIX}{name}: {_chain(name)}")


if __name__ == "__main__":
    _selftest()
