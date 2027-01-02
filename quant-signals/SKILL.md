---
name: quant-signals
description: 量化信号层。判断市场状态（趋势/震荡/危机）、生成七大战法信号（海龟/网格/动量/缠论/多周期共振/盘口）、四道闸门（情绪、流动性、事件消息、拥挤度崩溃风险）。当需要判断"现在能不能买"、"用什么战法"、"有没有踩雷风险"时使用。依赖 quant-core。
---

# quant-signals · 信号层

**职责**：判断市况、生成信号、四道闸门。**不决定买多少（那是 portfolio 的事）。**

## 何时使用

| 需求 | 入口 |
|---|---|
| 现在是什么市况 | `regime.py` |
| 有没有买卖信号 | `strategies/*` |
| 市场情绪过不过热 | `gates.py` |
| 有没有财报/新闻地雷 | `events.py` |
| 今天有没有爆炸新闻（要看正文） | `news_audit.py` |
| 事件日的分层触发价位（结构位/ATR/σ） | `event_levels.py` |
| 动量会不会崩溃 | `crowding.py` |
| 有没有安全边际 / 不买清单红旗 | `safety_margin.py` |

## 四道闸门（按否决权排序）

| 闸门 | 模块 | 否决权 |
|---|---|---|
| **事件** | `events.py` | **一票否决**（财报 2 日内 / 红旗新闻） |
| **结构** | `regime.py` | CRISIS 时禁止做多 |
| **拥挤度** | `crowding.py` | 风险高 → 降仓 |
| **情绪+流动性** | `gates.py` | 给乘数 0.16–1.21 |

**优先级：结构 > 事件否决 > 闸门乘数**

## 核心用法

```python
from _bootstrap import ensure_paths
ensure_paths("signals", Path(__file__).parent.parent)

import regime, events, crowding
from strategies import trend

r = regime.detect(df, vix=21.7)      # → TREND_UP / RANGE / CRISIS
sig = trend.turtle_signals(df, symbol="600519.SH")   # A股自动排除涨停
ev = events.check(["NVDA.US"])        # 红旗新闻 + 财报日历
cr = crowding.assess("NVDA.US")       # 崩溃风险 高/中/低
```

## 新闻可信度分级

| 等级 | 来源 | 规则 |
|---|---|---|
| 1 | Reuters/Bloomberg/WSJ/CNBC | 可直接采信 |
| 2 | Benzinga/MarketWatch/SeekingAlpha | 建议找一级确认 |
| 3 | Motley Fool/InvestorPlace | **需 ≥2 家印证** |
| 4 | Twitter/Reddit | **需 ≥2 家印证** |

**现行规则（2026-12-20 校准）：severe 单条即罚 2 级；moderate 需 ≥2 条才罚 1 级。**

**词表之外的兜底**：`news_audit.py` 抓 40 条列表、算密度（近 48h vs 日均基线）、
取最新几篇**正文**并输出「标题全览 + 必读摘录」。起因：ANT 的 9009 亿承诺支出
与 MITNC 代码级封锁都不在标题词表里，只看标题永远漏。

**金十快讯补充（2026-12-28 新增）**：`news_audit.py --jin10` 会额外按标的搜金十 7x24 快讯
（中文、覆盖个股，需本机配置 jin10 MCP token），在摘要末尾输出「📡 金十快讯补充」段。
`quant-core/scripts/jin10_client.py` 也可单独查本周财经日历（`calendar --star 3`）与文章。
快讯只有一段话，只作线索；判断仍由模型做。

**指数事件**：`news_flags.json` 的 `index_event` 词档（纳指/标普/纳入/再平衡/被动买盘）在
`events.check` 里只提示不降级；`news_audit.py` 会输出 `index_events` 线索并抽取
`$X billion` 被动买盘金额 —— 用来判断「短期是否已定价（卖事实）vs 长期是否中性偏多」。

## 拥挤度四指标

- 换手率分位 > 95% 拥挤 / > 99% 危险
- 成交额集中度 > 40%
- 市场平均相关性 > 0.8
- **波动率突变 > 1.5 拥挤 / > 2.0 危险** ← 最能提前发现趋势破裂

## 详细文档

`references/strategies.md` · `references/macro-sentiment-gates.md`

## 依赖

`quant-core`（数据、指标、市场规则）
