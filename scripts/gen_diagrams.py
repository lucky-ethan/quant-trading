#!/usr/bin/env python3
"""生成架构图的 SVG 与 drawio 双格式

一份布局定义 → 两个产物：
    docs/arch-layers.{svg,drawio}   五层架构
    docs/data-flow.{svg,drawio}     数据流
    docs/methodology.{svg,drawio}   方法论三层

用法：
    python3 scripts/gen_diagrams.py
    python3 scripts/gen_diagrams.py --only arch

设计约定：
- 浅色底 + 彩色描边，浅色/深色主题下都能看清
- SVG 用于 README 直接展示；drawio 用于二次编辑
"""

from __future__ import annotations

import argparse
import html
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "docs"

# 配色（浅底 + 深描边，通用可读）
PALETTE = {
    "blue":   {"fill": "#e8f1fe", "stroke": "#2563eb", "text": "#0f2a5c", "sub": "#3b6299"},
    "green":  {"fill": "#e7f8f0", "stroke": "#0d9f6e", "text": "#0a4732", "sub": "#1d7a58"},
    "purple": {"fill": "#f1ecfd", "stroke": "#7c5cf0", "text": "#2e1d63", "sub": "#5b45a8"},
    "amber":  {"fill": "#fef4e6", "stroke": "#d97706", "text": "#5c3306", "sub": "#996014"},
    "slate":  {"fill": "#eef2f7", "stroke": "#64748b", "text": "#1e293b", "sub": "#4a5b70"},
}


# ================================================================
# 图定义
# ================================================================

DIAGRAMS = {
    "arch-layers": {
        "title": "五层架构",
        "w": 820, "h": 560,
        "nodes": [
            {"id": "wf",  "x": 290, "y": 70,  "w": 240, "h": 76, "c": "blue",
             "t": "quant-workflow", "s": "编排：日报 · 扫描 · 个股诊断（依赖全部）"},
            {"id": "rs",  "x": 290, "y": 186, "w": 240, "h": 76, "c": "green",
             "t": "quant-research", "s": "研究：回测 · 选股 · 滚动验证"},
            {"id": "sg",  "x": 150, "y": 302, "w": 200, "h": 76, "c": "green",
             "t": "quant-signals", "s": "市况 · 战法 · 闸门"},
            {"id": "pf",  "x": 470, "y": 302, "w": 200, "h": 76, "c": "green",
             "t": "quant-portfolio", "s": "凯利仓位 · 组合"},
            {"id": "co",  "x": 250, "y": 430, "w": 320, "h": 76, "c": "slate",
             "t": "quant-core", "s": "数据 · 指标 · 市场规则 · 校验（零依赖）"},
        ],
        "edges": [
            {"a": "co", "b": "sg", "solid": True},
            {"a": "co", "b": "pf", "solid": True},
            {"a": "sg", "b": "rs", "solid": True},
            {"a": "pf", "b": "rs", "solid": True},
            {"a": "rs", "b": "wf", "solid": True},
            {"a": "sg", "b": "wf", "solid": False},
            {"a": "pf", "b": "wf", "solid": False},
        ],
        "note": "实线 = 强依赖；虚线 = 编排层可选调用",
    },

    "data-flow": {
        "title": "数据流",
        "w": 1080, "h": 520,
        "nodes": [
            {"id": "lb", "x": 28,  "y": 216, "w": 176, "h": 88, "c": "slate",
             "t": "Longbridge", "s": "CLI 唯一数据源"},
            {"id": "da", "x": 232, "y": 216, "w": 176, "h": 88, "c": "blue",
             "t": "data_adapter", "s": "缓存 · 降级 · 完整性"},
            {"id": "in", "x": 448, "y": 56,  "w": 168, "h": 76, "c": "green",
             "t": "indicators", "s": "ADX/Hurst/ATR/均线"},
            {"id": "rg", "x": 448, "y": 158, "w": 168, "h": 76, "c": "green",
             "t": "regime", "s": "市况 + 交叉验证"},
            {"id": "mf", "x": 448, "y": 260, "w": 168, "h": 76, "c": "green",
             "t": "money_flow", "s": "资金流 · 温度 · 盘口"},
            {"id": "op", "x": 448, "y": 362, "w": 168, "h": 76, "c": "green",
             "t": "options", "s": "PCR · 行权价密度"},
            {"id": "sc", "x": 664, "y": 208, "w": 168, "h": 104, "c": "blue",
             "t": "scan.py", "s": "六维交叉 → A/B/C/D"},
            {"id": "lm", "x": 876, "y": 200, "w": 172, "h": 120, "c": "purple",
             "t": "模型判断", "s": "矛盾分析 · 输出收敛"},
        ],
        "edges": [
            {"a": "lb", "b": "da", "solid": True},
            {"a": "da", "b": "in", "solid": True},
            {"a": "da", "b": "rg", "solid": True},
            {"a": "da", "b": "mf", "solid": True},
            {"a": "da", "b": "op", "solid": False},
            {"a": "in", "b": "sc", "solid": True},
            {"a": "rg", "b": "sc", "solid": True},
            {"a": "mf", "b": "sc", "solid": True},
            {"a": "op", "b": "sc", "solid": False},
            {"a": "sc", "b": "lm", "solid": True},
        ],
        "note": "虚线 = 可选维度（默认不取，显式开启）",
    },

    "methodology": {
        "title": "方法论三层",
        "w": 1000, "h": 400,
        "nodes": [
            {"id": "a", "x": 60,  "y": 90, "w": 230, "h": 92, "c": "blue",
             "t": "① 矛盾分析", "s": "定方向"},
            {"id": "b", "x": 385, "y": 90, "w": 230, "h": 92, "c": "green",
             "t": "② 信号解读", "s": "验方向"},
            {"id": "c", "x": 710, "y": 90, "w": 230, "h": 92, "c": "amber",
             "t": "③ 工作流 SOP", "s": "定执行"},
            {"id": "a1", "x": 60,  "y": 240, "w": 230, "h": 80, "c": "slate",
             "t": "主要矛盾 · 主要方面", "s": "转化信号", "small": True},
            {"id": "b1", "x": 385, "y": 240, "w": 230, "h": 80, "c": "slate",
             "t": "背离 · 极端值", "s": "时效衰减", "small": True},
            {"id": "c1", "x": 710, "y": 240, "w": 230, "h": 80, "c": "slate",
             "t": "组合层五段", "s": "技术层六步", "small": True},
        ],
        "edges": [
            {"a": "a", "b": "b", "solid": True},
            {"a": "b", "b": "c", "solid": True},
            {"a": "a", "b": "a1", "solid": False},
            {"a": "b", "b": "b1", "solid": False},
            {"a": "c", "b": "c1", "solid": False},
        ],
        "note": "先定方向、再验方向、最后落到执行——顺序反了就会陷入「数据很多但没有结论」",
    },
}


# ================================================================
# SVG 渲染
# ================================================================

def _esc(t: str) -> str:
    return html.escape(t or "", quote=True)


def render_svg(name: str, spec: dict) -> str:
    w, h = spec["w"], spec["h"]
    nodes = {n["id"]: n for n in spec["nodes"]}

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" '
        f'font-family="-apple-system,BlinkMacSystemFont,\'Segoe UI\',PingFang SC,sans-serif">',
        '<defs>',
        '<filter id="sh" x="-20%" y="-20%" width="140%" height="140%">',
        '<feDropShadow dx="0" dy="2" stdDeviation="3" flood-color="#0f172a" flood-opacity="0.10"/>',
        '</filter>',
        '<marker id="ar" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">',
        '<path d="M0 0 L10 5 L0 10 z" fill="#64748b"/></marker>',
        '<marker id="ard" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">',
        '<path d="M0 0 L10 5 L0 10 z" fill="#a8b6c9"/></marker>',
        '</defs>',
        f'<rect width="{w}" height="{h}" fill="#fbfcfe"/>',
    ]

    # 背景网格
    parts.append('<g stroke="#e3e9f2" stroke-width="1">')
    for gx in range(0, w, 40):
        parts.append(f'<path d="M{gx} 0 V{h}"/>')
    for gy in range(0, h, 40):
        parts.append(f'<path d="M0 {gy} H{w}"/>')
    parts.append('</g>')

    # 连线（先画，压在节点下）
    for e in spec["edges"]:
        a, b = nodes.get(e["a"]), nodes.get(e["b"])
        if not a or not b:
            continue
        ax, ay = a["x"] + a["w"] / 2, a["y"] + a["h"] / 2
        bx, by = b["x"] + b["w"] / 2, b["y"] + b["h"] / 2
        # 出口/入口点：按相对位置取边中点
        if abs(bx - ax) < 30:                     # 垂直
            sx, sy = ax, (a["y"] if by < ay else a["y"] + a["h"])
            ex, ey = bx, (b["y"] + b["h"] if by < ay else b["y"])
            d = f"M{sx} {sy} L{ex} {ey}"
        else:                                     # 水平/斜向
            sx = a["x"] + a["w"] if bx > ax else a["x"]
            sy = ay
            ex = b["x"] if bx > ax else b["x"] + b["w"]
            ey = by
            mx = (sx + ex) / 2
            d = f"M{sx} {sy} C{mx} {sy} {mx} {ey} {ex} {ey}"
        dash = "" if e.get("solid", True) else ' stroke-dasharray="5 4"'
        marker = "ar" if e.get("solid", True) else "ard"
        color = "#64748b" if e.get("solid", True) else "#a8b6c9"
        parts.append(
            f'<path d="{d}" fill="none" stroke="{color}" stroke-width="1.8"{dash} '
            f'marker-end="url(#{marker})" opacity="0.85"/>')

    # 节点
    for n in spec["nodes"]:
        p = PALETTE[n["c"]]
        x, y, nw, nh = n["x"], n["y"], n["w"], n["h"]
        small = n.get("small")
        r = 10 if not small else 8
        parts.append(
            f'<g filter="url(#sh)">'
            f'<rect x="{x}" y="{y}" width="{nw}" height="{nh}" rx="{r}" ry="{r}" '
            f'fill="{p["fill"]}" stroke="{p["stroke"]}" stroke-width="1.6"/>'
            f'</g>')
        # 左侧色条
        parts.append(
            f'<rect x="{x}" y="{y + 8}" width="3.5" height="{nh - 16}" rx="2" fill="{p["stroke"]}" opacity="0.9"/>')

        cx = x + nw / 2
        if small:
            parts.append(f'<text x="{cx}" y="{y + nh/2 - 4}" text-anchor="middle" '
                         f'font-size="13" font-weight="600" fill="{p["text"]}">{_esc(n["t"])}</text>')
            parts.append(f'<text x="{cx}" y="{y + nh/2 + 16}" text-anchor="middle" '
                         f'font-size="11.5" fill="{p["sub"]}">{_esc(n["s"])}</text>')
        else:
            ty = y + nh / 2 - 2
            parts.append(f'<text x="{cx}" y="{ty}" text-anchor="middle" '
                         f'font-size="14.5" font-weight="700" fill="{p["text"]}">{_esc(n["t"])}</text>')
            parts.append(f'<text x="{cx}" y="{ty + 18}" text-anchor="middle" '
                         f'font-size="11.5" fill="{p["sub"]}">{_esc(n["s"])}</text>')

    # 标题与说明
    parts.append(f'<text x="24" y="34" font-size="13" font-weight="700" fill="#475569" '
                 f'letter-spacing="0.5">{_esc(spec["title"])}</text>')
    if spec.get("note"):
        parts.append(f'<text x="{w/2}" y="{h - 18}" text-anchor="middle" font-size="11.5" '
                     f'fill="#7c8ba1">{_esc(spec["note"])}</text>')

    parts.append('</svg>')
    return "\n".join(parts)


# ================================================================
# drawio 渲染
# ================================================================

def render_drawio(name: str, spec: dict) -> str:
    nodes = {n["id"]: n for n in spec["nodes"]}
    cells = [
        '<mxCell id="0"/>',
        '<mxCell id="1" parent="0"/>',
    ]

    for n in spec["nodes"]:
        p = PALETTE[n["c"]]
        small = n.get("small")
        fs = 12 if small else 15
        # mxCell 的 value 属性内嵌 HTML：必须先整体做 XML 实体转义，
        # 否则裸 <b> 会被解析成 XML 标签，破坏文档
        label_raw = (f'<b style="font-size:{fs}px">{_esc(n["t"])}</b><br>'
                     f'<span style="font-size:{fs-2}px;color:{p["sub"]}">{_esc(n["s"])}</span>')
        label = html.escape(label_raw, quote=True)
        style = (
            "rounded=1;whiteSpace=wrap;html=1;"
            f"fillColor={p['fill']};strokeColor={p['stroke']};strokeWidth=1.5;"
            f"fontColor={p['text']};align=center;verticalAlign=middle;"
            "arcSize=12;shadow=1;"
        )
        cells.append(
            f'<mxCell id="{n["id"]}" value="{label}" style="{style}" vertex="1" parent="1">'
            f'<mxGeometry x="{n["x"]}" y="{n["y"]}" width="{n["w"]}" height="{n["h"]}" as="geometry"/>'
            f'</mxCell>')

    for i, e in enumerate(spec["edges"], 1):
        solid = e.get("solid", True)
        style = (
            "edgeStyle=orthogonalEdgeStyle;rounded=1;html=1;"
            f"strokeColor={'#64748b' if solid else '#a8b6c9'};"
            f"strokeWidth={'1.6' if solid else '1.4'};"
            f"dashed={'0' if solid else '1'};"
            "endArrow=block;endFill=1;endSize=6;"
        )
        cells.append(
            f'<mxCell id="e{i}" style="{style}" edge="1" parent="1" '
            f'source="{e["a"]}" target="{e["b"]}">'
            f'<mxGeometry relative="1" as="geometry"/></mxCell>')

    body = "\n        ".join(cells)
    return f'''<mxfile host="app.diagrams.net" modified="2026-12-13T00:00:00.000Z" agent="quant" version="24.0.0">
  <diagram id="{name}" name="{_esc(spec["title"])}">
    <mxGraphModel dx="1200" dy="800" grid="0" gridSize="10" guides="1" tooltips="1" connect="1"
                  arrows="1" fold="1" page="1" pageScale="1" pageWidth="{spec["w"]}" pageHeight="{spec["h"]}"
                  math="0" shadow="1">
      <root>
        {body}
      </root>
    </mxGraphModel>
  </diagram>
</mxfile>
'''


def main():
    ap = argparse.ArgumentParser(description="生成 SVG 与 drawio 架构图")
    ap.add_argument("--only", default=None, help="只生成指定图（arch-layers/data-flow/methodology）")
    a = ap.parse_args()

    OUT.mkdir(parents=True, exist_ok=True)
    targets = [a.only] if a.only else list(DIAGRAMS.keys())

    for name in targets:
        spec = DIAGRAMS.get(name)
        if not spec:
            print(f"未知图名: {name}")
            continue
        svg_path = OUT / f"{name}.svg"
        dio_path = OUT / f"{name}.drawio"
        svg_path.write_text(render_svg(name, spec), encoding="utf-8")
        dio_path.write_text(render_drawio(name, spec), encoding="utf-8")
        print(f"  ✅ {name}: {svg_path.name} ({svg_path.stat().st_size//1024}KB) "
              f"+ {dio_path.name} ({dio_path.stat().st_size//1024}KB)")


if __name__ == "__main__":
    main()
