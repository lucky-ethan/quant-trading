---
name: quant-research
description: 量化研究层。回测战法（含买入持有基准对比、alpha/beta/超额）、多战法同口径对比、参数敏感性、walk-forward 滚动验证防过拟合、多因子选股（动量/行业/低波/流动性/估值）。当需要验证策略是否有效、对比战法、参数调优、或从全市场筛出候选股时使用。依赖 quant-core 和 quant-signals。
---

# quant-research · 研究层

**职责**：验证策略、筛选候选。**研究结论不等于交易指令。**

## 何时使用

| 需求 | 入口 |
|---|---|
| 回测单个战法 | `backtest.py` |
| 多个战法同口径对比 | `backtest_multi.py` |
| 参数敏感性 | `backtest_multi.py --sweep` |
| 防过拟合验证 | `walkforward.py`（滚动 train/test） |
| 回测健壮性（DSR / 双成本 / 多种子 / MAE-MFE） | `backtest_robust.py` |
| 前视（lookahead）门禁 | `lookahead_check.py` |
| 执行偏差率 + MAE/MFE（读 journal） | `execution_bias.py` |
| 持有纪律：买入持有基准 / 错过最好 N 天 | `holding_discipline.py` |
| 从全市场选股 | `screener.py` |

## 回测必须带基准

**没有基准对照的回测没有意义——你不知道赚的是策略还是 beta。**

```bash
python3 backtest.py --symbol QQQ.US --years 4 --sizing full
```

输出：超额收益、年化 alpha、beta、跟踪误差、信息比。

| 仓位口径 | 用途 |
|---|---|
| `--sizing risk` | ATR 风险仓位（单笔亏 1%） |
| `--sizing full` | **满仓口径，才适合与买入持有比较** |

## Walk-forward（防自欺）

```bash
python3 walkforward.py --symbol QQQ.US
```

滚动 train/test，训练段选参、测试段不许再调。输出 **WFE = OOS/IS**：
**低于 50% 说明参数是拟合出来的，别用。**

## 选股器

```bash
python3 screener.py --market US --source signals --days 7
python3 screener.py --market CN --source both
```

**五因子权重**：动量 40% · 行业 25% · 低波 20% · 流动性 10% · 估值 5%

**三条硬规则：**
1. **评分高 ≠ 该买**——评分排强弱，凯利排值不值得下注
2. 涨停股票剔除（买不到）
3. 目标价与机构一致预期偏差 >50% 则不用于算盈亏比

**实测**：14 只候选里评分第一的 TSLA(81分) 凯利仓位为 0（盈亏比 0.35）。

### 选股的三条路径

| 路径 | 命令 | 适合 | 候选规模 |
|---|---|---|---|
| 信号驱动 | `--source signals` | 全市场找机会 | 10–20 只（推荐默认） |
| 行业领头 | `--source industry` | 看强势行业龙头 | 10–15 只 |
| **行业树下钻** | `--source industry-tree` | **定向看某个行业里谁最强** | **2–9 只** |

**行业树路径的固有限制**：`industry-valuation` 每次只返回 **3 家同业**，
所以候选池天然很小，且会过滤掉流动性差的小票。
它适合「我已经看好医疗设备行业，帮我看看里面谁最强」，**不适合全市场大海捞针**。

另：行业涨幅排名第一的常是「微小行业」（如轮胎橡胶只有 4 只股票），
涨幅高但流动性极差，已加 `MIN_INDUSTRY_STOCKS = 8` 过滤。

### 估值分位回测（`valuation_backtest.py`）

用 `industry-valuation` 的 60 个月度 PE 序列自算分位，验证「低分位买入」是否有效。

```bash
python3 valuation_backtest.py --symbol NVDA.US --window 12 --low 30 --high 80
```

**实测结论（重要）：5 个标的全部跑输买入持有**

| 标的 | 策略 | 买入持有 | 超额 |
|---|---|---|---|
| NVDA | +135.9% | +448.1% | **−312%** |
| TSM | +104.3% | +367.6% | −263% |
| AVGO | +38.3% | +466.3% | −428% |
| AAPL | +53.2% | +105.8% | −52.5% |
| MSFT | +16.1% | +57.3% | −41.2% |

**原因**：成长股长期处于高分位（估值持续抬升），分红/价值类策略会一直空仓或过早卖出。
**故估值分位只用于「判断贵不贵」的展示，不进入买入信号。**

数据限制：`valuation-rank` 只返回最近 25 天，无法回测；
回测用的是 `industry-valuation.history` 的 60 条月度数据（2022-01 起）。
kline 单次上限约 900 根（≈3.5 年），超出报 301607。

## 已知数据限制

| 限制 | 影响 |
|---|---|
| Longbridge 单次 kline 上限 ~1000 根（≈4 年） | 更长期需分段 |
| 生存者偏差未处理 | universe 是现存标的，回测天然高估 |
| 概念标签无数据源 | 不做自动打标 |

## 详细文档

回测方法论见 `quant-workflow/references/workflow-sop.md` 的「技术层六步 SOP」与
`quant-history/references/analogy-method.md` 的五个统计陷阱

## 依赖

`quant-core`（数据、指标、市场规则）· `quant-signals`（战法、市况）
