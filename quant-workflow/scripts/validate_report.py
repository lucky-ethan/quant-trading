#!/usr/bin/env python3
"""分析报告结构与质量校验

解决的问题：LLM 输出的分析经常"看起来完整但缺关键环节"——
没写反方观点、风险点是形容词、没有证伪条件。

本脚本按固定结构逐项检查，不合格就报出来。

用法：
    python3 validate_report.py report.md
    python3 validate_report.py report.md --json

被校验的结构见 references/output-template.md（完整报告）、
references/thesis-card.md（观点卡，--profile thesis）。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

# 必填章节（顺序不强制，但必须出现）
REQUIRED_SECTIONS = {
    "结论": "一句话核心判断",
    "看多": "多方论证（至少 3 条，每条带数据）",
    "看空": "空方论证（至少 3 条，每条带数据）",
    "裁决": "哪方占优，为什么",
    "风险点": "至少 1 条，每条必须含具体数字",
    "证伪条件": "什么信号出现时判断失效",
    "判断有效期": "这个结论多长时间内有效（3日/1周/到下次财报）",
    "数据边界": "哪些数据有、哪些没有、因此哪些结论不能下",
    "重大新闻": "近期影响走势的新闻核对（≥3 条，逐条标 利多/利空/中性 + 已定价/未定价）",
    "预期与筹码": "卖方预期迁移 / 内部人交易 / 财报 surprise（或注明数据不可得及原因）",
}

# 无依据的禁用短语（出现即判不合格）
FORBIDDEN_PHRASES = [
    "根据经验", "一般来说", "通常情况", "通常来说",
    "市场普遍认为", "大家认为", "业内认为",
    "主力吸筹", "主力建仓", "机构在吸筹", "机构建仓",
    # 2026-12-29：去掉「大概率上涨/大概率下跌/有望/或将」——
    # 观点卡要求「敢下判断 + 给概率」，这类方向性词不再判违规；
    # 无依据的含糊表述改由「主观胜率/赔率必须给数」来卡。
    "不言而喻", "显而易见", "众所周知",
]

MIN_BULLET = 3          # 多空各至少几条
MIN_RISK = 1


def _split_sections(text: str) -> dict[str, str]:
    """按二级标题（##）切分章节，返回 {标题: 内容}

    只切 ## 不切 ###——否则「## 交易计划」下的「### 入场 / ### 退出」
    会被切成独立章节，导致主章节内容被掏空、检查失效。
    """
    out: dict[str, str] = {}
    cur = None
    buf: list[str] = []
    for line in text.split("\n"):
        m = re.match(r'^##\s+(.+?)\s*$', line)
        if m:
            if cur is not None:
                out[cur] = "\n".join(buf).strip()
            cur = m.group(1)
            buf = []
        else:
            if cur is not None:
                buf.append(line)
    if cur is not None:
        out[cur] = "\n".join(buf).strip()
    return out


def _count_bullets(block: str) -> int:
    """数列表项（- / * / 1. 开头）"""
    n = 0
    for line in block.split("\n"):
        if re.match(r'^\s*(?:[-*+]|\d+\.)\s+\S', line):
            n += 1
    return n


def _has_number(block: str) -> bool:
    """是否含具体数字（排除纯序号）"""
    # 去掉列表序号后找数字
    body = re.sub(r'^\s*(?:[-*+]|\d+\.)\s+', '', block, flags=re.M)
    return bool(re.search(r'\d+(?:\.\d+)?', body))


def _first_line(block: str) -> str:
    for line in block.split("\n"):
        t = line.strip()
        if t:
            return t
    return ""


def validate(text: str) -> dict:
    secs = _split_sections(text)
    checks = []

    def add(name: str, passed: bool, detail: str, weight: int = 1):
        checks.append({"item": name, "passed": passed,
                       "detail": detail, "weight": weight})

    # 1) 必填章节
    for name, desc in REQUIRED_SECTIONS.items():
        hit = any(name in k for k in secs)
        add(f"章节「{name}」", hit, desc if hit else f"缺失：{desc}")

    # 2) 多空论证条数
    for name in ("看多", "看空"):
        key = next((k for k in secs if name in k), None)
        if key:
            n = _count_bullets(secs[key])
            add(f"{name}论证条数", n >= MIN_BULLET, f"实测 {n} 条（要求 ≥{MIN_BULLET}）")
        else:
            add(f"{name}论证条数", False, "章节缺失")

    # 3) 多空论证是否带数据（抽第一条看）
    for name in ("看多", "看空"):
        key = next((k for k in secs if name in k), None)
        if key:
            has_num = _has_number(secs[key])
            add(f"{name}论证含数据", has_num,
                "含数字" if has_num else "全是定性描述，缺具体数字")

    # 4) 裁决非空且有理由
    key = next((k for k in secs if "裁决" in k), None)
    if key:
        body = secs[key].strip()
        add("裁决有实质内容", len(body) >= 20, f"{len(body)} 字")
    else:
        add("裁决有实质内容", False, "章节缺失")

    # 5) 风险点带数字
    key = next((k for k in secs if "风险点" in k), None)
    if key:
        block = secs[key]
        n = _count_bullets(block)
        add("风险点数量", n >= MIN_RISK, f"{n} 条（要求 ≥{MIN_RISK}）")
        add("风险点含具体数字", _has_number(block),
            "含数字" if _has_number(block) else "只有形容词，无可验证数据")
    else:
        add("风险点数量", False, "章节缺失")

    # 5.5) 交易计划必须含退出要素
    key = next((k for k in secs if "交易计划" in k or "操作建议" in k), None)
    if key:
        body = secs[key]
        has_stop = bool(re.search(r'止损', body))
        has_exit = bool(re.search(r'止盈|移动止损|分批|目标', body))
        has_pos = bool(re.search(r'仓位|\d+\s*%', body))
        add("计划含止损", has_stop, "有" if has_stop else "缺止损位")
        add("计划含退出规则", has_exit,
            "有" if has_exit else "只有止损没有止盈/移动止损")
        add("计划含仓位", has_pos, "有" if has_pos else "缺仓位比例")
    else:
        add("交易计划存在", False, "章节缺失")

    # 6) 证伪条件非空
    key = next((k for k in secs if "证伪条件" in k), None)
    if key:
        body = secs[key].strip()
        add("证伪条件可检验", len(body) >= 10 and _has_number(body),
            f"{len(body)} 字，{'含数字' if _has_number(body) else '缺量化阈值'}")
    else:
        add("证伪条件可检验", False, "章节缺失")

    # 7) 判断有效期（没有有效期的结论等于永久有效，等于没结论）
    key = next((k for k in secs if "有效期" in k), None)
    if key:
        body = secs[key].strip()
        has_period = bool(re.search(r'(\d+\s*个?\s*(交易日|日|周|月|天)|财报|到期)', body))
        add("判断有效期明确", len(body) >= 4 and has_period,
            f"{len(body)} 字" if has_period else "未说明时间跨度")
    else:
        add("判断有效期明确", False, "章节缺失")

    # 7.5) 数据边界：必须列出缺失维度
    key = next((k for k in secs if "数据边界" in k), None)
    if key:
        body = secs[key]
        n_rows = body.count("|")
        has_gap = ("❌" in body) or ("⚠️" in body) or ("无" in body) or ("不可用" in body)
        add("数据边界展开", n_rows >= 6, f"{n_rows} 个表格分隔符")
        add("承认数据缺失", has_gap,
            "有缺失标注" if has_gap else "全是 ✅，未承认任何缺失——不可信")
    else:
        add("数据边界章节", False, "缺失：必须列出哪些数据没有")

    # 7.65) 重大新闻核对（2026-12-20 新增）
    # 起因：ANT 报告通过了旧校验却漏掉两条能影响走势的新闻（9009 亿承诺支出、
    # MITNC 代码级封锁）。校验器不判断新闻真假，但强制「逐条给出方向与定价状态」，
    # 让模型必须先读过新闻才能下结论（正文来源：news_audit.py）。
    key = next((k for k in secs if "重大新闻" in k), None)
    if key:
        body = secs[key]
        n = _count_bullets(body)
        ok_n = n >= 3 or ("无重大新闻" in body and _has_number(body))
        add("重大新闻核对条数", ok_n, f"实测 {n} 条（要求 ≥3，或注明无重大新闻并给出核查条数）")
        has_dir = bool(re.search(r"利多|利空|中性", body))
        add("重大新闻标注方向", has_dir, "含利多/利空/中性" if has_dir else "缺方向标注")
        has_priced = bool(re.search(r"已定价|未定价", body))
        add("重大新闻标注定价状态", has_priced,
            "含已定价/未定价" if has_priced else "缺是否已定价（已定价=涨跌已发生；未定价=还没反应）")
    else:
        add("重大新闻核对条数", False, "章节缺失：必须列近期能影响走势的新闻并逐条标注")

    # 7.66) 指数纳入/被动买盘事件：必须同时写「短期」与「长期」（2026-12-21 新增）
    # 起因：ANT 入纳指触发 187 亿被动买盘——短期是「已定价的一次性买盘」（容易卖事实），
    # 长期只是中性偏多的所有权结构变化；只写「利多」不讲时间维度会误导。
    _mk = next((k for k in secs if "重大新闻" in k), None)
    if _mk:
        _mb = secs[_mk]
        if re.search(r"纳指|纳斯达克|指数纳入|纳入.{0,6}指数|被动买盘|被动资金|被动流入|指数基金|指数调整", _mb):
            ok_tl = ("短期" in _mb) and ("长期" in _mb)
            add("指数事件区分短期/长期", ok_tl,
                "短期/长期都有" if ok_tl else "提到指数事件，但缺「短期 vs 长期」的区分")
            # 事件驱动的执行规则（分层 / 15m 确认 / 预期形态）—— 2026-12-23 新增
            # 起因：ANT 12-21 盘中 1 小时砸 −11.9% 后 V 型收回，日线确认等不到、主计划没触发
            if re.search(r"纳指|纳斯达克|指数纳入|纳入.{0,6}指数|被动买盘|解禁|指数调整", _mb):
                add("事件驱动：分层触发", "分层" in text,
                    "有" if "分层" in text else "缺「分层」（L1 结构位/L2 1×ATR/L3 前低）")
                add("事件驱动：盘中确认(15m/30m)", bool(re.search(r"15m|30m", text)),
                    "有" if re.search(r"15m|30m", text) else "缺 15m/30m 确认（事件日不能只靠日线收盘）")
                add("事件驱动：预期形态", bool(re.search(r"V\s*型|跳空|均值回归|单边", text)),
                    "有" if re.search(r"V\s*型|跳空|均值回归|单边", text) else "缺「预期形态」（V 型/跳空/单边/均值回归）")

    # 7.67) 预期与筹码（2026-12-29 新增）
    # 素材：quant-signals/scripts/expectation.py（Finnhub：分析师评级迁移 / 内部人 P·S 交易 / 财报 surprise）。
    # 校验器不判断利多利空，只要求：要么引用事实数据（含数字），要么明确写「数据不可得」及原因；
    # 写到内部人时必须区分买入/卖出（不能只说「内部人有动作」）。
    key = next((k for k in secs if "预期与筹码" in k), None)
    if key:
        body = secs[key]
        unavailable = "数据不可得" in body or "不可得" in body
        has_fact = _has_number(body) and bool(re.search(
            r"分析师|评级|卖方|buy|hold|sell|内部人|MSPR|surprise|超预期|actual|estimate", body))
        add("预期与筹码有事实数据", has_fact or unavailable,
            "引用了卖方预期/内部人/财报数据" if has_fact else
            ("已注明数据不可得" if unavailable else
             "缺数据：应写分析师评级分布、内部人 P/S 笔数、财报 surprise，或注明数据不可得及原因"))
        if re.search(r"内部人", body) and not unavailable:
            has_split = bool(re.search(r"买入|卖出|增持|减持|净", body))
            add("内部人交易区分买卖方向", has_split,
                "有买卖/净额说明" if has_split else "只说内部人有动作，未区分公开市场买入(P)/卖出(S)")
    else:
        add("预期与筹码有事实数据", False,
            "章节缺失：写卖方预期迁移 / 内部人交易 / 财报 surprise，或注明数据不可得及原因")

    # 7.6) 禁用短语（无依据信号）
    hits = [w for w in FORBIDDEN_PHRASES if w in text]
    add("无依据表述", len(hits) == 0,
        "无" if not hits else f"出现禁用短语：{'、'.join(hits[:4])}")

    # 8) 明确的单方向结论（防止"综合来看需关注"式骑墙）
    key = next((k for k in secs if "结论" in k), None)
    if key:
        body = _first_line(secs[key])
        vague = any(w in body for w in ("需关注", "谨慎", "视情况", "综合来看", "有待观察"))
        decisive = bool(re.search(r'(能|不能|该|不该|买|卖|持有|空仓|禁止|可以)', body))
        add("结论明确（非骑墙）", decisive and not vague,
            f"「{body[:40]}」" if body else "结论为空")
    else:
        add("结论明确（非骑墙）", False, "章节缺失")

    total_w = sum(c["weight"] for c in checks)
    passed_w = sum(c["weight"] for c in checks if c["passed"])
    score = round(passed_w / total_w * 100) if total_w else 0
    failed = [c for c in checks if not c["passed"]]

    return {
        "passed": len(failed) == 0,
        "score": score,
        "total": len(checks),
        "failed": len(failed),
        "checks": checks,
        "suggestions": [f"补：{c['item']}（{c['detail']}）" for c in failed],
    }


def format_report(r: dict) -> str:
    lines = []
    status = "✅ 通过" if r["passed"] else "❌ 不合格"
    lines.append(f"{status}  得分 {r['score']}/100  （{r['total'] - r['failed']}/{r['total']} 项）")
    lines.append("")
    for c in r["checks"]:
        mark = "✅" if c["passed"] else "❌"
        lines.append(f"  {mark} {c['item']:<18} {c['detail']}")
    if r["suggestions"]:
        lines.append("")
        lines.append("需要补充：")
        for s in r["suggestions"]:
            lines.append(f"  · {s}")
    return "\n".join(lines)


CARD_FIELDS = {
    "方向": r"(long|short|不做|多|空)",
    "setup": r"(pullback|breakout|无|超跌|突破)",
    "入场": r"入场",
    "止损": r"(?<!时间)止损",
    "目标": r"目标",
    "时间止损": r"时间止损",
    "仓位": r"仓位",
    "作废条件": r"作废条件|证伪条件",
    "数据边界": r"数据边界",
}
CARD_VAGUE = ("感觉", "看情况", "视情况", "可能吧", "差不多")


def validate_card(text: str) -> dict:
    """短线决策卡最小校验：字段齐全 + 含数字 + 无含糊词。"""
    checks = []

    def add(name, ok, detail):
        checks.append({"item": name, "passed": bool(ok), "detail": detail, "weight": 1})

    for name, pat in CARD_FIELDS.items():
        add(f"字段「{name}」", bool(re.search(pat, text, re.I)), "存在" if re.search(pat, text, re.I) else "缺失")
    add("含具体数字", _has_number(text), "含数字" if _has_number(text) else "没有任何数字")
    vague = [w for w in CARD_VAGUE if w in text]
    add("无含糊表述", not vague, "无" if not vague else f"出现：{'、'.join(vague)}")
    failed = [c for c in checks if not c["passed"]]
    total = len(checks)
    return {
        "passed": not failed,
        "score": round((total - len(failed)) / total * 100) if total else 0,
        "total": total,
        "failed": len(failed),
        "checks": checks,
        "suggestions": [f"补：{c['item']}（{c['detail']}）" for c in failed],
    }


THESIS_SECTIONS = {
    "一句话观点": "明确方向（做多/做空/观望等待），不骑墙",
    "分歧点": "市场共识是什么 / 我的不同是什么",
    "最强反方": "如果我看错，最可能错在哪（必须含数字）",
    "催化剂与时间窗": "能验证观点的事件 + 日期或时间跨度",
    "赔率与仓位": "入场 / 止损 / 目标 / 盈亏比 / 主观胜率 / 仓位（观点仓 ≤1%）",
    "方向判断": "这段只写方向：做多 / 做空 / 区间 / 不明（不写目标价）",
    "尺度判断": "这段只写幅度：目标 / 止损 / 盈亏比 / 1σ / ATR（不写方向词）",
    "期权隐含与估值锚": "ATM IV → 1σ 区间 vs 止损/目标；forward P/E（现价 ÷ 一致预期 EPS）",
    "证伪条件": "可量测的失效阈值（必须含数字）",
    "跟踪点": "之后每天/每周要盯什么",
}


def validate_thesis(text: str) -> dict:
    """观点卡校验（--profile thesis，2026-12-29 新增）

    观点卡 = 对外给「实质意见」时的第一屏：有立场、有分歧点、有最强反方、有赔率（含期权隐含与估值锚）、有证伪、有有效期。
    和完整报告的差别：报告是「体检」，观点卡是「下注理由」；
    单票观点不是统计证据（n=1），所以它走 ⚠️ 观点轨道：仓位 ≤1% + 必须落 journal 对账。
    """
    secs = _split_sections(text)
    checks = []

    def add(name, passed, detail):
        checks.append({"item": name, "passed": bool(passed), "detail": detail, "weight": 1})

    add("带置信度标记", bool(re.search(r"置信度.{0,6}(⚠️|❓|✅|初步|假设|稳健)", text)),
        "有 ⚠️/❓/✅ 标记" if re.search(r"置信度.{0,6}(⚠️|❓|✅|初步|假设|稳健)", text) else "缺「置信度：⚠️ 初步」这类标记")
    add("有有效期", bool(re.search(r"有效期.{0,12}(\d+\s*个?\s*(交易日|日|周|月|天)|财报|到期)", text)),
        "含时间跨度" if re.search(r"有效期", text) else "缺「有效期：N 个交易日」")

    for name, desc in THESIS_SECTIONS.items():
        add(f"章节「{name}」", any(name in k for k in secs), desc if any(name in k for k in secs) else f"缺失：{desc}")
    add("章节「数据边界」", any("数据边界" in k for k in secs), "必填" if any("数据边界" in k for k in secs) else "缺失")

    def body(name):
        key = next((k for k in secs if name in k), None)
        return secs.get(key, "") if key else ""

    # 观点必须给方向，不能骑墙
    view = body("一句话观点")
    vague = [w for w in ("需关注", "谨慎", "视情况", "综合来看", "有待观察") if w in view]
    has_dir = bool(re.search(r"做多|做空|看多|看空|买|卖|持有|空仓|观望|不追|等回踩|做空|加仓|减仓", view))
    add("观点明确（有方向）", len(view.strip()) >= 10 and has_dir and not vague,
        "有方向" if (has_dir and not vague) else ("有骑墙词：" + "、".join(vague) if vague else "无方向词或过短"))

    # 分歧点：必须同时写共识与自己的不同
    dv = body("分歧点")
    add("分歧点写了共识", ("共识" in dv), "含「共识」" if "共识" in dv else "缺市场共识是什么")
    add("分歧点写了我的不同", bool(re.search(r"我的不同|不同|差异|我认为|反共识", dv)),
        "有我的不同" if re.search(r"我的不同|不同|差异|我认为|反共识", dv) else "缺「我的不同」（只有共识=没有观点）")

    add("催化剂带时间", _has_number(body("催化剂")), "含日期/时间数字" if _has_number(body("催化剂")) else "催化剂没有日期或数字")

    # 赔率与仓位：数字 + 四项必填 + 观点仓 ≤1%
    odd = body("赔率与仓位")
    for nm, pat in (("止损", r"止损"), ("目标", r"目标"), ("盈亏比/赔率", r"盈亏比|赔率|\d+\s*R"), ("胜率/概率", r"胜率|概率")):
        add(f"赔率-{nm}", bool(re.search(pat, odd)), "有" if re.search(pat, odd) else f"缺{nm}")
    add("赔率含数字", _has_number(odd), "含数字" if _has_number(odd) else "没有任何数字")

    # 方向 vs 尺度 分两段（2027-01-02 新增）：12-31 教训——方向对、尺度错，或两段混在一起谁也说不清
    seg_dir = body("方向判断")
    seg_sz = body("尺度判断")
    d_dir_ok = bool(re.search(r"做多|做空|看多|看空|偏多|偏空|区间|震荡|不明", seg_dir)) and len(seg_dir.strip()) >= 12
    d_sz_ok = bool(re.search(r"目标|止损|盈亏|1\s*σ|1σ|ATR|波动|幅度|赔率|R\b", seg_sz)) and _has_number(seg_sz)
    add("方向判断（这段只说方向）", d_dir_ok,
        "有方向" if d_dir_ok else "缺「方向判断」段或未写方向/区间/不明")
    add("尺度判断（这段只说幅度）", d_sz_ok,
        "有幅度与数字" if d_sz_ok else "缺「尺度判断」段（要么写目标/止损/盈亏比/1σ，要么写「尺度无法判断」）")
    # 两段互不越界：方向段不许写目标价，尺度段不许写方向词
    no_target_in_dir = not bool(re.search(r"目标[：:]?\s*\d", seg_dir)) if seg_dir else True
    no_dir_in_size = not bool(re.search(r"做多|做空|看多|看空", seg_sz)) if seg_sz else True
    add("方向与尺度不混写", no_target_in_dir and no_dir_in_size,
        "两段各自独立" if (no_target_in_dir and no_dir_in_size) else "方向段写了目标价 或 尺度段写了方向——两段必须分开审")

    # 风险预算反推股数（2027-01-02）：观点仓 = 风险预算 / 止损距离；必须写清每股数与止损距离
    rb = re.search(r"股数[^\n]{0,12}?(\d+)", odd)
    rd = re.search(r"止损距离[^\n]{0,12}?(\d+(?:\.\d+)?)%", odd)
    if rb and rd:
        try:
            sh = float(rb.group(1)); dist = float(rd.group(1)) / 100.0
            implied = sh * dist * 100
            rm = (re.search(r"权益[×x*]\s*(\d+(?:\.\d+)?)%", odd)
                  or re.search(r"风险[^\n]{0,10}?(\d+(?:\.\d+)?)%\s*权益", odd)
                  or re.search(r"风险预算\s*(\d+(?:\.\d+)?)%", odd))
            budget = float(rm.group(1)) if rm else None
            # 口径：股数 = floor(预算 / 止损距离) → implied 可以是 budget 的 0~1 倍（取整向下）
            ok = budget is not None and (0 <= implied <= budget + 0.05) and (implied >= budget * 0.3 or sh == 0)
            if budget is not None and implied > budget + 0.05:
                ok = False
            add("风险预算反推股数自洽", ok,
                f"股数 {int(sh)} × 止损距离 {dist*100:.1f}% = {implied:.2f}% 权益" + (f"（预算 {budget}%）" if budget else "（缺「风险预算 X% 权益」）")
                + ("" if ok else " —— 超过预算或与预算不符：股数必须 ≤ floor(预算/止损距离)"))
        except Exception:
            add("风险预算反推股数自洽", False, "股数/止损距离解析失败")
    else:
        add("风险预算反推股数", False, "赔率与仓位段要写「股数 N（= 风险预算 ÷ 止损距离）」与「止损距离 x%」")
    # 2027-01-02 修：优先取「- 仓位：x%」这一行（行内其它百分比是权益/风险预算，会误当仓位）；
    #   「≤1%」是上限声明本身，按 ≤1% 算通过
    pm = re.search(r"仓位[：:]\s*(?:≤\s*)?(\d+(?:\.\d+)?)\s*%", odd)
    if pm:
        pv = float(pm.group(1))
        ok = pv <= 1.0
        add("观点仓 ≤1%", ok, f"仓位 {pv}%" + ("（符合观点仓上限）" if ok else "（超过 1%：单票观点不是统计证据，最多 1% 试仓）"))
    else:
        add("观点仓 ≤1%", False, "赔率与仓位段未写「仓位：≤1%」")

    inv = body("证伪条件")
    add("证伪可量测", len(inv.strip()) >= 10 and _has_number(inv),
        "含阈值数字" if (len(inv.strip()) >= 10 and _has_number(inv)) else "证伪条件缺数字或过短")

    tr = body("跟踪点")
    add("跟踪点可执行", len(tr.strip()) >= 8 and _has_number(tr),
        "含日期/价位" if (len(tr.strip()) >= 8 and _has_number(tr)) else "缺可跟踪的价位/日期")

    # 最强反方（2026-12-30 新增）：先写清自己最可能怎么错，再写为什么我对
    bear = body("最强反方")
    bear_ok = len(bear.strip()) >= 15 and _has_number(bear)
    add("最强反方有数字", bear_ok,
        "含数字的反方论证" if bear_ok else "缺最强反方或没有数字（反方不能是稻草人）")

    # 期权隐含 & 估值锚（2026-12-30 新增）：赔率不再只看技术位，要跟市场定价和盈利锚对照
    ib = body("期权隐含")
    has_iv = bool(re.search(r"IV|隐含波动", ib)) and _has_number(ib)
    add("期权隐含含 IV", has_iv, "含 ATM IV 数字" if has_iv else "缺 ATM IV（%）数字")
    has_sig = bool(re.search(r"1\s*σ|1σ|1\s*倍?标准差|expected\s*move|期望波动", ib, re.I)) and _has_number(ib)
    add("期权隐含含 1σ 区间", has_sig,
        "含 1σ 区间" if has_sig else "缺 1σ / 期望波动区间（IV×√T×价格）")
    cmp_ok = ("止损" in ib) and ("目标" in ib)
    add("隐含对照止损/目标", cmp_ok, "有对照" if cmp_ok else "要写明止损/目标相对 1σ 的位置")
    fpe = bool(re.search(r"(forward|前瞻|预期|远期)\s*P/?E", ib, re.I)) and _has_number(ib)
    add("forward P/E 锚", fpe, "含 forward P/E 数字" if fpe else "缺 forward P/E（现价 ÷ 一致预期 EPS）")

    db = body("数据边界")
    n_rows = db.count("|")
    has_gap = ("❌" in db) or ("⚠️" in db) or ("无" in db) or ("不可用" in db) or ("不可得" in db)
    add("数据边界展开", n_rows >= 6, f"{n_rows} 个表格分隔符")
    add("承认数据缺失", has_gap, "有缺失标注" if has_gap else "全是 ✅，未承认任何缺失")

    hits = [w for w in FORBIDDEN_PHRASES if w in text]
    add("无依据表述", len(hits) == 0, "无" if not hits else f"出现禁用短语：{'、'.join(hits[:4])}")

    # 2027-01-02 新增：过期闸门不得当其有效 —— 卡里若写「闸门」乘数，必须同时写快照日期/「已过期」声明
    if re.search(r"闸门|gate", text):
        stale_ok = bool(re.search(r"已过期|快照日期|人工周报|stale|过期", text))
        add("引用闸门需带快照日期/过期声明", stale_ok,
            "有快照日期/过期声明" if stale_ok else "卡里写了闸门乘数，但没写快照日期或「已过期」——过期数据不得当有效")

    failed = [c for c in checks if not c["passed"]]
    total = len(checks)
    return {
        "passed": not failed,
        "score": round((total - len(failed)) / total * 100) if total else 0,
        "total": total,
        "failed": len(failed),
        "checks": checks,
        "suggestions": [f"补：{c['item']}（{c['detail']}）" for c in failed],
    }


def main():
    ap = argparse.ArgumentParser(description="分析报告结构与质量校验")
    ap.add_argument("report", help="报告文件路径（Markdown）")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    ap.add_argument("--profile", default="full", choices=["full", "card", "thesis"],
                    help="full=完整报告（默认）；card=短线决策卡；thesis=观点卡（实质意见第一屏）")
    a = ap.parse_args()

    p = Path(a.report)
    if not p.exists():
        print(f"文件不存在：{p}", file=sys.stderr)
        return 2

    text = p.read_text(encoding="utf-8")
    r = (validate_card(text) if a.profile == "card"
         else validate_thesis(text) if a.profile == "thesis" else validate(text))
    if a.json:
        print(json.dumps(r, ensure_ascii=False, indent=2))
    else:
        print(format_report(r))
    return 0 if r["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
