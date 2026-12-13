#!/usr/bin/env python3
"""生成架构图的 SVG 与 drawio 双格式

设计语言（追求专业架构图观感）：
- 白色卡片 + 左侧色条 + 线性图标 + 双层文字
- 渐变填充 + 柔和投影
- 正交连线（绕行，不穿过节点）
- 左侧层级标签，右侧主体
- 点阵底纹，浅色/深色主题都可读

一份布局定义 → 两个产物：
    docs/arch-layers.{svg,drawio}   五层架构
    docs/data-flow.{svg,drawio}     数据流
    docs/methodology.{svg,drawio}   方法论三层

用法：
    python3 scripts/gen_diagrams.py
    python3 scripts/gen_diagrams.py --only arch-layers
"""

from __future__ import annotations

import argparse
import html
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "docs"

P = {
    "blue":   {"main": "#2563eb", "bg1": "#ffffff", "bg2": "#f0f6ff", "txt": "#0f2a5c", "sub": "#516b8f"},
    "green":  {"main": "#059669", "bg1": "#ffffff", "bg2": "#eefaf4", "txt": "#064e3b", "sub": "#3f7264"},
    "purple": {"main": "#7c3aed", "bg1": "#ffffff", "bg2": "#f5f0ff", "txt": "#31205e", "sub": "#5f4b8f"},
    "amber":  {"main": "#d97706", "bg1": "#ffffff", "bg2": "#fff8ed", "txt": "#5c3306", "sub": "#8f6420"},
    "slate":  {"main": "#475569", "bg1": "#ffffff", "bg2": "#f6f8fb", "txt": "#1e293b", "sub": "#5b6b80"},
    "cyan":   {"main": "#0891b2", "bg1": "#ffffff", "bg2": "#eefaff", "txt": "#0a3d4a", "sub": "#3d6b78"},
}

ICONS = {
    "workflow": "M4 6h6v4H4zM14 6h6v4h-6zM4 15h6v4H4zM14 15h6v4h-6zM10 8h4M7 10v5M17 10v5",
    "research": "M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14zM16.5 16.5L21 21",
    "signal":   "M3 17l4-6 3 4 4-8 3 5 4-7",
    "pie":      "M12 3a9 9 0 1 0 9 9h-9V3zM13 3v8h8a8 8 0 0 0-8-8z",
    "database": "M4 6c0-1.7 3.6-3 8-3s8 1.3 8 3-3.6 3-8 3-8-1.3-8-3zM4 6v12c0 1.7 3.6 3 8 3s8-1.3 8-3V6M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3",
    "cloud":    "M7 18h10a4 4 0 0 0 .5-8 6 6 0 0 0-11.5 1.5A3.5 3.5 0 0 0 7 18z",
    "chip":     "M8 8h8v8H8zM4 10h4M4 14h4M16 10h4M16 14h4M10 4v4M14 4v4M10 16v4M14 16v4",
    "flow":     "M5 7h5v5H5zM14 12h5v5h-5zM10 9.5h2a2 2 0 0 1 2 2v.5",
    "gate":     "M12 3l8 4v6c0 4-3.5 7-8 8-4.5-1-8-4-8-8V7l8-4z",
    "chart":    "M4 20V10M10 20V4M16 20v-7M22 20H2",
    "book":     "M4 5a2 2 0 0 1 2-2h12v18H6a2 2 0 0 1-2-2V5zM8 7h8M8 11h6",
}


DIAGRAMS = {
    "arch-layers": {
        "title": "五层架构",
        "w": 880, "h": 660,
        "layers": [
            {"label": "编排层", "y": 100, "h": 92},
            {"label": "研究层", "y": 232, "h": 92},
            {"label": "能力层", "y": 364, "h": 92},
            {"label": "基础层", "y": 496, "h": 92},
        ],
        "nodes": [
            {"id": "wf", "x": 296, "y": 100, "w": 288, "h": 88, "c": "blue",
             "icon": "workflow", "t": "quant-workflow",
             "s": "编排：日报 · 扫描 · 个股诊断", "tag": "依赖全部"},
            {"id": "rs", "x": 296, "y": 232, "w": 288, "h": 88, "c": "purple",
             "icon": "research", "t": "quant-research",
             "s": "研究：回测 · 选股 · 滚动验证", "tag": ""},
            {"id": "sg", "x": 148, "y": 364, "w": 258, "h": 88, "c": "green",
             "icon": "signal", "t": "quant-signals",
             "s": "市况 · 战法 · 闸门", "tag": ""},
            {"id": "pf", "x": 474, "y": 364, "w": 258, "h": 88, "c": "green",
             "icon": "pie", "t": "quant-portfolio",
             "s": "凯利仓位 · 组合", "tag": ""},
            {"id": "co", "x": 276, "y": 496, "w": 328, "h": 88, "c": "slate",
             "icon": "database", "t": "quant-core",
             "s": "数据 · 指标 · 市场规则 · 校验", "tag": "零依赖"},
        ],
        "edges": [
            {"a": "co", "b": "sg", "mode": "left"},
            {"a": "co", "b": "pf", "mode": "right"},
            {"a": "sg", "b": "rs", "mode": "left"},
            {"a": "pf", "b": "rs", "mode": "right"},
            {"a": "rs", "b": "wf", "mode": "straight"},
            {"a": "sg", "b": "wf", "mode": "bypass-left", "dashed": True},
            {"a": "pf", "b": "wf", "mode": "bypass-right", "dashed": True},
        ],
        "note": "实线 = 强依赖　　虚线 = 编排层可选调用",
    },

    "data-flow": {
        "title": "数据流",
        "w": 1160, "h": 570,
        "layers": [],
        "nodes": [
            {"id": "lb", "x": 40, "y": 262, "w": 186, "h": 96, "c": "slate",
             "icon": "cloud", "t": "Longbridge", "s": "CLI 唯一数据源", "tag": ""},
            {"id": "da", "x": 272, "y": 262, "w": 186, "h": 96, "c": "cyan",
             "icon": "gate", "t": "data_adapter", "s": "缓存 · 降级 · 校验", "tag": ""},
            {"id": "in", "x": 504, "y": 56, "w": 190, "h": 92, "c": "green",
             "icon": "chart", "t": "indicators", "s": "ADX / Hurst / ATR", "tag": ""},
            {"id": "rg", "x": 504, "y": 176, "w": 190, "h": 92, "c": "green",
             "icon": "signal", "t": "regime", "s": "市况 + 交叉验证", "tag": ""},
            {"id": "mf", "x": 504, "y": 296, "w": 190, "h": 92, "c": "green",
             "icon": "database", "t": "money_flow", "s": "资金流 · 温度 · 盘口", "tag": ""},
            {"id": "op", "x": 504, "y": 416, "w": 190, "h": 92, "c": "green",
             "icon": "chip", "t": "options", "s": "PCR · 行权价密度", "tag": "可选"},
            {"id": "sc", "x": 748, "y": 242, "w": 190, "h": 136, "c": "blue",
             "icon": "workflow", "t": "scan.py", "s": "六维交叉", "tag": "→ A/B/C/D"},
            {"id": "lm", "x": 982, "y": 250, "w": 158, "h": 120, "c": "purple",
             "icon": "book", "t": "模型判断", "s": "矛盾分析 · 收敛", "tag": ""},
        ],
        "edges": [
            {"a": "lb", "b": "da", "mode": "straight"},
            {"a": "da", "b": "in", "mode": "fan"},
            {"a": "da", "b": "rg", "mode": "straight"},
            {"a": "da", "b": "mf", "mode": "straight"},
            {"a": "da", "b": "op", "mode": "fan"},
            {"a": "in", "b": "sc", "mode": "fan-in"},
            {"a": "rg", "b": "sc", "mode": "straight"},
            {"a": "mf", "b": "sc", "mode": "straight"},
            {"a": "op", "b": "sc", "mode": "fan-in", "dashed": True},
            {"a": "sc", "b": "lm", "mode": "straight"},
        ],
        "note": "虚线 = 可选维度（默认不取，显式开启）",
    },

    "methodology": {
        "title": "方法论三层",
        "w": 1080, "h": 460,
        "layers": [],
        "nodes": [
            {"id": "a", "x": 56, "y": 96, "w": 288, "h": 104, "c": "blue",
             "icon": "gate", "t": "① 矛盾分析", "s": "定方向", "tag": ""},
            {"id": "b", "x": 396, "y": 96, "w": 288, "h": 104, "c": "green",
             "icon": "signal", "t": "② 信号解读", "s": "验方向", "tag": ""},
            {"id": "c", "x": 736, "y": 96, "w": 288, "h": 104, "c": "amber",
             "icon": "workflow", "t": "③ 工作流 SOP", "s": "定执行", "tag": ""},
            {"id": "a1", "x": 56, "y": 268, "w": 288, "h": 92, "c": "slate",
             "icon": "book", "t": "主要矛盾 · 主要方面", "s": "转化信号", "tag": "", "small": True},
            {"id": "b1", "x": 396, "y": 268, "w": 288, "h": 92, "c": "slate",
             "icon": "book", "t": "背离 · 极端值", "s": "时效衰减", "tag": "", "small": True},
            {"id": "c1", "x": 736, "y": 268, "w": 288, "h": 92, "c": "slate",
             "icon": "book", "t": "组合层五段", "s": "技术层六步", "tag": "", "small": True},
        ],
        "edges": [
            {"a": "a", "b": "b", "mode": "straight"},
            {"a": "b", "b": "c", "mode": "straight"},
            {"a": "a", "b": "a1", "mode": "straight", "dashed": True},
            {"a": "b", "b": "b1", "mode": "straight", "dashed": True},
            {"a": "c", "b": "c1", "mode": "straight", "dashed": True},
        ],
        "note": "先定方向、再验方向、最后落到执行——顺序反了就会陷入「数据很多但没有结论」",
    },
}


def _esc(t: str) -> str:
    return html.escape(t or "", quote=True)


def render_svg(name: str, spec: dict) -> str:
    w, h = spec["w"], spec["h"]
    nodes = {n["id"]: n for n in spec["nodes"]}

    grads = []
    for key, c in P.items():
        grads.append(
            f'<linearGradient id="g-{key}" x1="0" y1="0" x2="0" y2="1">'
            f'<stop offset="0%" stop-color="{c["bg1"]}"/>'
            f'<stop offset="100%" stop-color="{c["bg2"]}"/></linearGradient>')

    o = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" '
        f'font-family="-apple-system,BlinkMacSystemFont,\'Segoe UI\',PingFang SC,Helvetica,sans-serif">',
        '<defs>',
        *grads,
        '<filter id="card" x="-30%" y="-30%" width="160%" height="180%">',
        '<feDropShadow dx="0" dy="3" stdDeviation="6" flood-color="#0f172a" flood-opacity="0.10"/>',
        '</filter>',
        '<filter id="cardSm" x="-30%" y="-30%" width="160%" height="180%">',
        '<feDropShadow dx="0" dy="2" stdDeviation="4" flood-color="#0f172a" flood-opacity="0.07"/>',
        '</filter>',
        '<marker id="ar" viewBox="0 0 12 12" refX="10" refY="6" markerWidth="8" markerHeight="8" orient="auto-start-reverse">',
        '<path d="M1 1 L11 6 L1 11 z" fill="#94a3b8"/></marker>',
        '<marker id="ard" viewBox="0 0 12 12" refX="10" refY="6" markerWidth="8" markerHeight="8" orient="auto-start-reverse">',
        '<path d="M1 1 L11 6 L1 11 z" fill="#cbd5e1"/></marker>',
        '</defs>',
        f'<rect width="{w}" height="{h}" fill="#f8fafc"/>',
    ]

    o.append('<g fill="#dbe3ee">')
    for gx in range(16, w, 26):
        for gy in range(16, h, 26):
            o.append(f'<circle cx="{gx}" cy="{gy}" r="0.85"/>')
    o.append('</g>')

    for ly in spec.get("layers", []):
        o.append(f'<rect x="26" y="{ly["y"]}" width="3" height="{ly["h"]}" rx="1.5" fill="#cbd5e1"/>')
        o.append(f'<text x="40" y="{ly["y"] + ly["h"]/2 + 4}" font-size="11.5" font-weight="600" '
                 f'fill="#94a3b8" letter-spacing="1.5">{_esc(ly["label"])}</text>')

    for e in spec["edges"]:
        a, b = nodes.get(e["a"]), nodes.get(e["b"])
        if not a or not b:
            continue
        mode = e.get("mode", "straight")
        dashed = e.get("dashed", False)
        color = "#cbd5e1" if dashed else "#94a3b8"
        dash = ' stroke-dasharray="6 5"' if dashed else ""
        marker = "ard" if dashed else "ar"
        ax, ay, aw, ah = a["x"], a["y"], a["w"], a["h"]
        bx, by, bw, bh = b["x"], b["y"], b["w"], b["h"]

        if mode == "straight":
            if abs((ax + aw / 2) - (bx + bw / 2)) < 8:
                d = f"M{ax + aw/2} {ay} L{bx + bw/2} {by + bh}"
            else:
                d = f"M{ax + aw} {ay + ah/2} L{bx} {by + bh/2}"
        elif mode == "left":
            sx, sy = ax + aw * 0.28, ay
            ex, ey = bx + bw * 0.28, by + bh
            m = (sy + ey) / 2
            d = f"M{sx} {sy} L{sx} {m} L{ex} {m} L{ex} {ey}"
        elif mode == "right":
            sx, sy = ax + aw * 0.72, ay
            ex, ey = bx + bw * 0.72, by + bh
            m = (sy + ey) / 2
            d = f"M{sx} {sy} L{sx} {m} L{ex} {m} L{ex} {ey}"
        elif mode == "fan":
            sy = ay + ah / 2
            ex, ey = bx, by + bh / 2
            d = f"M{ax + aw} {sy} C{ax + aw + 56} {sy} {ex - 56} {ey} {ex} {ey}"
        elif mode == "fan-in":
            sx, sy = ax + aw, ay + ah / 2
            ey = by + bh / 2
            d = f"M{sx} {sy} C{sx + 56} {sy} {bx - 56} {ey} {bx} {ey}"
        elif mode == "bypass-left":
            sx, sy = ax, ay + ah / 2
            ex, ey = bx, by + bh * 0.74
            gx = 122
            d = f"M{sx} {sy} L{gx} {sy} L{gx} {ey} L{ex} {ey}"
        elif mode == "bypass-right":
            sx, sy = ax + aw, ay + ah / 2
            ex, ey = bx + bw, by + bh * 0.74
            gx = w - 122
            d = f"M{sx} {sy} L{gx} {sy} L{gx} {ey} L{ex} {ey}"
        else:
            continue

        o.append(f'<path d="{d}" fill="none" stroke="{color}" stroke-width="1.8" '
                 f'stroke-linecap="round" stroke-linejoin="round"{dash} '
                 f'marker-end="url(#{marker})"/>')

    for n in spec["nodes"]:
        c = P[n["c"]]
        x, y, nw, nh = n["x"], n["y"], n["w"], n["h"]
        small = n.get("small", False)
        r = 10 if not small else 8

        o.append(f'<rect x="{x}" y="{y}" width="{nw}" height="{nh}" rx="{r}" ry="{r}" '
                 f'fill="#ffffff" filter="url(#{"cardSm" if small else "card"})"/>')
        o.append(f'<rect x="{x}" y="{y}" width="{nw}" height="{nh}" rx="{r}" ry="{r}" '
                 f'fill="url(#g-{n["c"]})" stroke="{c["main"]}" stroke-opacity="0.32" stroke-width="1"/>')
        # 左色条（用 clipPath 裁剪，避免溢出圆角）
        cid = f"cp-{n['id']}"
        o.append(f'<clipPath id="{cid}"><rect x="{x}" y="{y}" width="{nw}" height="{nh}" '
                 f'rx="{r}" ry="{r}"/></clipPath>')
        o.append(f'<rect x="{x}" y="{y}" width="5" height="{nh}" fill="{c["main"]}" '
                 f'clip-path="url(#{cid})"/>')

        if not small:
            ix, iy = x + 24, y + nh / 2 - 14
            o.append(f'<rect x="{ix - 7}" y="{iy - 7}" width="42" height="42" rx="11" '
                     f'fill="{c["main"]}" fill-opacity="0.10"/>')
            o.append(f'<g transform="translate({ix + 2},{iy + 2})">'
                     f'<path d="{ICONS.get(n.get("icon","flow"), ICONS["flow"])}" fill="none" '
                     f'stroke="{c["main"]}" stroke-width="1.7" stroke-linecap="round" '
                     f'stroke-linejoin="round"/></g>')

        if small:
            cx = x + nw / 2
            o.append(f'<text x="{cx}" y="{y + nh/2 - 6}" text-anchor="middle" font-size="13.5" '
                     f'font-weight="600" fill="{c["txt"]}">{_esc(n["t"])}</text>')
            o.append(f'<text x="{cx}" y="{y + nh/2 + 15}" text-anchor="middle" font-size="11.5" '
                     f'fill="{c["sub"]}">{_esc(n["s"])}</text>')
        else:
            tx, ty = x + 78, y + nh / 2 - 7
            o.append(f'<text x="{tx}" y="{ty}" font-size="15" font-weight="700" '
                     f'fill="{c["txt"]}" letter-spacing="-0.3">{_esc(n["t"])}</text>')
            o.append(f'<text x="{tx}" y="{ty + 21}" font-size="11.8" '
                     f'fill="{c["sub"]}">{_esc(n["s"])}</text>')

        if n.get("tag"):
            t = n["tag"]
            tw = len(t) * 6.6 + 18
            tx2, ty2 = x + nw - tw - 12, y + 12
            o.append(f'<rect x="{tx2}" y="{ty2}" width="{tw}" height="18" rx="9" '
                     f'fill="{c["main"]}" fill-opacity="0.10"/>')
            o.append(f'<text x="{tx2 + tw/2}" y="{ty2 + 13}" text-anchor="middle" font-size="10" '
                     f'font-weight="600" fill="{c["main"]}">{_esc(t)}</text>')

    o.append(f'<text x="30" y="42" font-size="14" font-weight="700" fill="#334155" '
             f'letter-spacing="0.6">{_esc(spec["title"])}</text>')
    o.append('<rect x="30" y="50" width="26" height="3" rx="1.5" fill="#2563eb"/>')
    if spec.get("note"):
        o.append(f'<text x="{w/2}" y="{h - 20}" text-anchor="middle" font-size="11.5" '
                 f'fill="#94a3b8">{_esc(spec["note"])}</text>')

    o.append('</svg>')
    return "\n".join(o)


def render_drawio(name: str, spec: dict) -> str:
    cells = ['<mxCell id="0"/>', '<mxCell id="1" parent="0"/>']

    for i, ly in enumerate(spec.get("layers", [])):
        cells.append(
            f'<mxCell id="layer{i}" value="{_esc(ly["label"])}" '
            f'style="text;html=1;align=left;verticalAlign=middle;fontSize=12;'
            f'fontColor=#94a3b8;fontStyle=1;spacingLeft=2;" vertex="1" parent="1">'
            f'<mxGeometry x="26" y="{ly["y"] + ly["h"]/2 - 10}" width="90" height="20" as="geometry"/>'
            f'</mxCell>')

    for n in spec["nodes"]:
        c = P[n["c"]]
        small = n.get("small", False)
        fs = 13 if small else 15
        tag = (f'<span style="font-size:10px;color:{c["main"]};">{_esc(n["tag"])}</span><br>'
               if n.get("tag") else "")
        raw = (f'{tag}<b style="font-size:{fs}px;color:{c["txt"]}">{_esc(n["t"])}</b><br>'
               f'<span style="font-size:{fs-2.5}px;color:{c["sub"]}">{_esc(n["s"])}</span>')
        label = html.escape(raw, quote=True)

        style = (
            "rounded=1;whiteSpace=wrap;html=1;"
            f"fillColor={c['bg1']};gradientColor={c['bg2']};gradientDirection=south;"
            f"strokeColor={c['main']};strokeWidth=1;fontColor={c['txt']};"
            "align=center;verticalAlign=middle;arcSize=10;shadow=1;"
            "spacingLeft=8;spacingRight=8;"
        )
        cells.append(
            f'<mxCell id="{n["id"]}" value="{label}" style="{style}" vertex="1" parent="1">'
            f'<mxGeometry x="{n["x"]}" y="{n["y"]}" width="{n["w"]}" height="{n["h"]}" as="geometry"/>'
            f'</mxCell>')

    for i, e in enumerate(spec["edges"], 1):
        dashed = e.get("dashed", False)
        style = (
            "edgeStyle=orthogonalEdgeStyle;rounded=1;html=1;"
            f"strokeColor={'#cbd5e1' if dashed else '#94a3b8'};"
            f"strokeWidth={'1.5' if dashed else '1.8'};"
            f"dashed={'1' if dashed else '0'};"
            "endArrow=block;endFill=1;endSize=6;"
        )
        cells.append(
            f'<mxCell id="e{i}" style="{style}" edge="1" parent="1" '
            f'source="{e["a"]}" target="{e["b"]}">'
            f'<mxGeometry relative="1" as="geometry"/></mxCell>')

    body = "\n        ".join(cells)
    return f'''<mxfile host="app.diagrams.net" agent="quant" version="24.0.0">
  <diagram id="{name}" name="{_esc(spec["title"])}">
    <mxGraphModel dx="1400" dy="900" grid="0" gridSize="10" guides="1" tooltips="1" connect="1"
                  arrows="1" fold="1" page="1" pageScale="1" pageWidth="{spec["w"]}" pageHeight="{spec["h"]}"
                  background="#f8fafc" math="0" shadow="1">
      <root>
        {body}
      </root>
    </mxGraphModel>
  </diagram>
</mxfile>
'''


def main():
    ap = argparse.ArgumentParser(description="生成 SVG 与 drawio 架构图")
    ap.add_argument("--only", default=None)
    a = ap.parse_args()

    OUT.mkdir(parents=True, exist_ok=True)
    targets = [a.only] if a.only else list(DIAGRAMS.keys())

    for name in targets:
        spec = DIAGRAMS.get(name)
        if not spec:
            print(f"未知图名: {name}")
            continue
        svg_p = OUT / f"{name}.svg"
        dio_p = OUT / f"{name}.drawio"
        svg_p.write_text(render_svg(name, spec), encoding="utf-8")
        dio_p.write_text(render_drawio(name, spec), encoding="utf-8")
        print(f"  ✅ {name}: {svg_p.stat().st_size//1024}KB + {dio_p.stat().st_size//1024}KB")


if __name__ == "__main__":
    main()
