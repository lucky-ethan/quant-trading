---
name: quant-core
description: 量化底层数据层。提供 Longbridge 数据适配、技术指标（ADX/ATR/Hurst/MACD/布林/唐奇安）、市场交易规则（美股/港股/A股的涨跌停、手数、成本）、数据校验防投毒。当需要取行情数据、算指标、判断涨跌停或校验数据真伪时使用。这是 quant 系列的基础层，其他四个 skill 都依赖它。
---

# quant-core · 量化底层

**职责**：数据 + 指标 + 市场规则 + 数据校验。**不做任何交易判断。**

## 何时使用

| 需求 | 入口 |
|---|---|
| 取 K 线 / 报价 / 新闻 | `data_adapter.py` |
| 算 ADX / ATR / RSI / Hurst / 布林 | `indicators.py` |
| A股涨停价 / 港股每手 / 交易成本 | `markets.py` |
| 校验数据真假（防脏数据） | `verify.py` |
| 财经日历 / 7x24 快讯 / 资讯（金十 MCP） | `jin10_client.py` |

## 核心 API

```python
from _bootstrap import ensure_paths
ensure_paths("core", Path(__file__).parent.parent)

from data_adapter import get_provider, completed_bars
from markets import limit_pct, is_limit_up, round_lot, total_cost_bp

p = get_provider()
df = completed_bars(p.kline("NVDA.US", "day", 300))   # 自动剔除未收盘 K 线

is_limit_up("600519.SH", 110.0, 100.0)               # → True（主板 10% 涨停）
round_lot(250, "600519.SH")                          # → 200（100 股一手）
total_cost_bp("700.HK")                              # → 20.78（港股含双向印花税）
```

## 数据校验（防投毒）

```bash
python3 verify.py --symbol NVDA.US
```

| 检查 | 阈值 |
|---|---|
| OHLC 关系非法 | high < max(open,close) → **高危** |
| 单日跳变 | > 40% |
| 疑似插针 | 振幅 > 6 倍 ATR |
| 零成交量 | 可能停牌 |
| 涨跌停越界 | A股超限制 → **高危** |
| 日期断档 | > 5 天 |
| 数据过期 | > 5 天（仅实时取数时检查） |

跨源校验：kline 收盘 vs quote 现价（容差 2%）。

## 三条约束

1. **单一数据源只能作为提示，不能作为交易依据**
2. **可疑数据标记而非静默修正**——宁可少用一个点，不用假数据点
3. **取不到就报错**，不编造

## 详细文档

`references/multi-market.md`（多市场数据与规则） · `references/us-market-rules.md`（美股交易规则） · `references/input-guardrails.md`（输入校验）

## 依赖

无。这是最底层，不依赖其他 quant skill。
