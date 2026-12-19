"""股票池（universe）读取：跨 skill 共用的单一定义

为什么放在 core：quant-research 的回测、quant-signals 的拥挤度都要读股票池，
但它们不许依赖 quant-workflow（workflow 在最上层，反向依赖会成环）。
之前 scan.load_universe 被 research/signals 直接 import，导致
「python backtest_multi.py」直接 ModuleNotFoundError: No module named 'scan'。

配置位置：<root>/quant-workflow/config/universe.json（用户可编辑，单一真相源）
可用环境变量 QUANT_UNIVERSE_JSON 覆盖。

用法：
    from universe import load_universe
    load_universe("core")       # → ["NVDA.US", ...]
    load_universe("sector")     # → 板块池
    load_universe("defensive")  # → 防守池
"""
from __future__ import annotations

import json
import os
from pathlib import Path

ENV_KEY = "QUANT_UNIVERSE_JSON"


def universe_path() -> Path:
    """定位 universe.json。按优先级：环境变量 → 同级 quant-workflow/config。"""
    env = os.environ.get(ENV_KEY, "").strip()
    if env:
        p = Path(env).expanduser()
        if p.exists():
            return p
    # quant-core/scripts/universe.py → 上两级即 <root>
    root = Path(__file__).resolve().parents[2]
    return root / "quant-workflow" / "config" / "universe.json"


def load_config() -> dict:
    p = universe_path()
    if not p.exists():
        raise FileNotFoundError(
            f"找不到股票池配置：{p}\n"
            f"请确认 quant-workflow/config/universe.json 存在，"
            f"或用环境变量 {ENV_KEY} 指定路径。"
        )
    return json.loads(p.read_text(encoding="utf-8"))


def load_universe(kind: str = "core") -> list[str]:
    """按名称取股票池。kind 不存在时退回 core，仍不存在则抛错。"""
    cfg = load_config()
    if kind == "sector":
        return list(cfg.get("sector", {}).keys())
    if kind == "defensive":
        return list(cfg.get("defensive", []))
    out = cfg.get(kind)
    if out is None:
        out = cfg.get("core")
    if out is None:
        raise KeyError(f"股票池配置里没有「{kind}」，也没有 core。可用键：{list(cfg.keys())}")
    return list(out)
