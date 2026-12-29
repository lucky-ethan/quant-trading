#!/usr/bin/env python3
"""回撤熔断（Drawdown Circuit Breaker）

把 `references/risk-and-sizing.md` §4 的表变成可执行乘数——
在此之前它只是文档，代码里没有任何一处真的拦。

| 组合回撤 | 动作（文档原文）                              | size_mult |
|---|---|---|
| < 5%     | 正常                                         | 1.0 |
| 5–10%    | 检查是否某战法失效，暂停该战法 2 周            | 1.0（警戒） |
| 10–15%   | 总仓位降到 50%，只保留 A 级信号               | 0.5 |
| 15–20%   | 总仓位降到 30%，全面复盘                      | 0.3 |
| ≥ 20%    | 清仓，重新回测，确认不是策略逻辑崩了           | 0.0 |

口径：`dd_pct` 是**正数**的回撤幅度（12.0 表示从峰值回撤 12%）。
用法：
    python3 guard.py --dd 12        # 查某回撤对应的乘数
    from guard import drawdown_mult, format_guard
"""
from __future__ import annotations

import argparse
import json


def drawdown_mult(dd_pct: float | None) -> dict:
    """回撤幅度 → 仓位乘数（确定性映射，纯函数）。"""
    d = max(0.0, float(dd_pct or 0.0))
    if d < 5:
        return {"dd_pct": round(d, 2), "size_mult": 1.0, "level": "NORMAL",
                "action": "正常"}
    if d < 10:
        return {"dd_pct": round(d, 2), "size_mult": 1.0, "level": "WARN",
                "action": "警戒：检查是否某个战法失效，暂停该战法 2 周"}
    if d < 15:
        return {"dd_pct": round(d, 2), "size_mult": 0.5, "level": "CUT50",
                "action": "总仓位降到 50%，只保留 A 级信号"}
    if d < 20:
        return {"dd_pct": round(d, 2), "size_mult": 0.3, "level": "CUT70",
                "action": "总仓位降到 30%，全面复盘"}
    return {"dd_pct": round(d, 2), "size_mult": 0.0, "level": "FLAT",
            "action": "清仓，重新回测，确认不是策略逻辑崩了"}


def format_guard(g: dict) -> str:
    return (f"🧯 回撤熔断：回撤 {g['dd_pct']}% ｜ 档位 {g['level']} ｜ "
            f"仓位乘数 ×{g['size_mult']} ｜ {g['action']}")


def main():
    ap = argparse.ArgumentParser(description="回撤熔断乘数")
    ap.add_argument("--dd", type=float, required=True, help="组合回撤幅度（正数，12 = −12%%）")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    g = drawdown_mult(a.dd)
    if a.json:
        print(json.dumps(g, ensure_ascii=False, indent=2))
    else:
        print(format_guard(g))


if __name__ == "__main__":
    main()
