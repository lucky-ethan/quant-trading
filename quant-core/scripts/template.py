"""轻量模板渲染（不依赖 jinja2）

支持的语法（够用且不容易写错）：
    {{name}}                     变量替换
    {{#items}} ... {{/items}}    循环，循环内用 {{.}} 或 {{field}}
    {{^items}} ... {{/items}}    列表为空时显示

不支持的（故意不做，避免模板里写逻辑）：
    条件判断、表达式、函数调用 —— 该由 Python 算好再传进来

设计原则：模板只负责排版，所有计算都在 Python 里完成。
"""
from __future__ import annotations

import re
from pathlib import Path

# core 自己的模板目录
TEMPLATE_DIR = Path(__file__).resolve().parent.parent / "templates"
# 各 skill 的模板目录（下游 skill 可放自己的模板，这里统一搜索）
_SEARCH_DIRS = [TEMPLATE_DIR]


def register_templates(dir_path) -> None:
    """注册额外的模板搜索目录（如 workflow/templates）。"""
    p = Path(dir_path)
    if p.exists() and p not in _SEARCH_DIRS:
        _SEARCH_DIRS.append(p)

_VAR = re.compile(r"\{\{\s*([\w.]+)\s*\}\}")
_LOOP = re.compile(r"\{\{#\s*(\w+)\s*\}\}(.*?)\{\{/\s*\1\s*\}\}", re.S)
_EMPTY = re.compile(r"\{\{\^\s*(\w+)\s*\}\}(.*?)\{\{/\s*\1\s*\}\}", re.S)
_DOT = re.compile(r"\{\{\s*\.\s*\}\}")


def _get(obj, key):
    """支持 dict 与对象属性。"""
    if isinstance(obj, dict):
        return obj.get(key, "")
    return getattr(obj, key, "")


_SECTION_RE = re.compile(r"\{\{\s*#\s*(\w+)\s*\}\}(.*?)\{\{\s*/\s*\1\s*\}\}", re.S)
_INV_RE = re.compile(r"\{\{\s*\^\s*(\w+)\s*\}\}(.*?)\{\{\s*/\s*\1\s*\}\}", re.S)


def render(template: str, ctx: dict) -> str:
    """渲染模板字符串。

    两套语法并存：
      - 循环/条件块：{{#name}}...{{/name}} 与 {{^name}}...{{/name}}
        （name 为真/非空时保留块体；块体内不再做变量替换——用于段落块，
        例如 {{#gate_line}}有内容时显示这段{{/gate_line}}）
      - 普通变量：{{name}}（{{#name}}{{.}}{{/name}} 与 {{^name}}...{{/name}} 兼容旧用法）

    修复（2027-01-01）：旧实现把 {{#X}} 当「循环」处理，ctx[X] 是字符串时会按
    字符串的每个字符循环 → 日报闸门段被渲染 50 多次。现在：值为 list 才循环，
    值为字符串则按「条件块」处理一次。
    """
    # 1) 空/反向分支（先处理，避免与正向块互相吞）
    def _inv(m):
        key, body = m.group(1), m.group(2)
        v = ctx.get(key)
        return body if not v else ""

    out = _INV_RE.sub(_inv, template)

    # 2) 正向块：list → 循环；str/其他真值 → 条件块（一次）
    def _block(m):
        key, body = m.group(1), m.group(2)
        items = ctx.get(key)
        if isinstance(items, (list, tuple)):
            if not items:
                return ""
            parts = []
            for it in items:
                seg = _DOT.sub(lambda _: str(it), body)
                seg = re.sub(r"\{\{\s*(\w+)\s*\}\}",
                             lambda mm: str(_get(it, mm.group(1))), seg)
                parts.append(seg)
            return "".join(parts)
        if not items:
            return ""
        # 块体内可能还有嵌套块（如 gate_detail 里嵌 gate_auto）：先递归渲染再返回
        seg = render(body, ctx) if ("{{#" in body or "{{^" in body) else body
        seg = _DOT.sub(lambda _: str(items), seg)
        return seg

    out = _SECTION_RE.sub(_block, out)

    # 3) 普通变量
    out = _VAR.sub(lambda m: str(ctx.get(m.group(1), "")), out)
    return out


def _find(name: str) -> Path | None:
    for d in _SEARCH_DIRS:
        p = d / name
        if p.exists():
            return p
    # 兜底：在 skills 根目录下找任意 skill 的 templates
    root = Path(__file__).resolve().parent.parent.parent
    if root.exists():
        for cand in sorted(root.glob("quant-*/templates/" + name)):
            return cand
    return None


def render_file(name: str, ctx: dict) -> str:
    """渲染模板文件（在已注册目录与各 skill 的 templates 中搜索）。"""
    p = _find(name)
    if p is None:
        return ""
    return render(p.read_text(encoding="utf-8"), ctx)


def has_template(name: str) -> bool:
    return _find(name) is not None


def _selftest():
    t = "标题 {{title}}\n{{#rows}}- {{symbol}} {{grade}}\n{{/rows}}{{^rows}}无数据{{/rows}}"
    print(render(t, {"title": "测试", "rows": [
        {"symbol": "NVDA", "grade": "D"},
        {"symbol": "AAPL", "grade": "C"}]}))
    print("---")
    print(render(t, {"title": "空", "rows": []}))


if __name__ == "__main__":
    _selftest()
