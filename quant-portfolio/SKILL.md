---
name: quant-portfolio
description: 量化仓位层。用凯利公式计算单笔应下注多少（含半凯利折扣、波动率调整、闸门乘数），并管理真实持仓的组合风险（市值、浮盈亏、beta、集中度、相关性、回撤、全部止损风险）。当需要回答"这笔该买多少"、"我的仓位合理吗"、"要不要减仓"时使用。依赖 quant-core。
---

# quant-portfolio · 仓位层

**职责**：决定"买多少"和"该不该减"。**这是最决定生死的一层。**

## 何时使用

| 需求 | 入口 |
|---|---|
| 这笔该买多少股 | `kelly.py` |
| 我的持仓风险多大 | `portfolio.py` |
| 该减多少股 | `kelly.py --current-shares` |

## 凯利公式

$$f^* = \frac{bp - q}{b}$$

**关键结论：即使 60% 胜率、1:1 赔率，最优仓位也只有 20%。凯利从来没让你满仓。**

```bash
python3 kelly.py --win-rate 0.55 --payoff 2.0 --equity 5000 \
  --price 133.6 --vix 21.7 --gate 0.68 --max-pct 0.2
```

### 完整乘数链

```
凯利 f*  →  ×0.85 胜率打折  →  ×0.5 半凯利  →  ×波动率系数  →  ×闸门乘数  =  实际仓位
```

| 层 | 作用 |
|---|---|
| 胜率打折 | 你不知道真实胜率，回测值必须打折 |
| **半凯利** | 凯利曲线右侧是悬崖，左侧只是少赚 |
| 波动率系数 | VIX<15→1.0 / 20-25→0.75 / >30→0.3 |
| 单标的上限 | 默认建议 20%，防止集中 |

| 凯利仓位 | 含义 |
|---|---|
| 0% | 无优势，不做 |
| 5–15% | 标准仓位 |
| > 25% | **已接近悬崖，几乎必然过拟合** |

## 组合体检

```bash
python3 portfolio.py
python3 portfolio.py --add NVDA.US:100:156 --sector 半导体
python3 portfolio.py --set-cash 5000
```

输出关键指标：

| 指标 | 含义 | 健康值 |
|---|---|---|
| **全部止损风险%** | 所有持仓同时打到 2ATR 止损会亏掉总资产多少 | **≤ 6%** |
| 组合 beta | 相对 SPY 的敏感度 | < 1.2 |
| 集中度 | 单一标占比 | < 20% |
| 相关性 | 多标的间平均相关 | ≥0.8 时提示叠加风险 |

## 超配检测

```python
from kelly import suggest, compare_with_current
s = suggest(0.55, 2.0, equity=5000, price=133.6, vix=21.7, gate_mult=0.68)
compare_with_current(s, current_shares=102, price=133.6, equity=5000)
# → 当前 271.7%，目标 5.13%，超出 13,370，需减 100 股
```

## 详细文档

`references/risk-and-sizing.md`

## 依赖

`quant-core`（取价、算 ATR）
