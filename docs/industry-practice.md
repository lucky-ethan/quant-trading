# 业界 AI 股票分析是怎么设计的，我们借了什么

> 2026-12 调研（TradingAgents / AI Hedge Fund / FinMem / FinAgent / ContestTrade /
> RD-Agent + Qlib / FactorMiner / AlphaChain 产品化报告）与本框架的取舍记录。
>
> 原则不变：**脚本取数 + 确定性计算，模型做判断**。下面的「采纳」只在这一条约束内发生。

## 一、业界主流做法一览

| 做法 | 代表 | 核心 |
|---|---|---|
| 多角色流水线 + 多空辩论 | TradingAgents | 分析师（基本面/情绪/新闻/技术）→ 多空辩论 → 研究主管裁决 → 交易员 → 风控三方辩论 → 终审；辩论是状态图里的循环边 |
| 「大师风格」Agent 投票 | AI Hedge Fund | 12–19 个风格化 Agent 共享一个 state，由 Risk / Portfolio Manager 汇总；明确只是教育用途 |
| 记忆 + 反思闭环 | TradingAgents `trading_memory.md`、FinMem 分层记忆、FinAgent 双层反思 | 每次判断记下来，下次分析同一标的时把「事后真实涨跌 + 相对 SPY 超额」注入 prompt，让模型写反思 |
| 事件驱动选股 | ContestTrade | 以新闻/公告/资金流/政策等催化事件为触发，两轮内部竞赛（数据因子竞赛 → 交易提案竞赛） |
| 因子工厂 | RD-Agent + Qlib、FactorMiner | LLM 生成因子假设与表达式 → 沙箱里跑 → 用 IC / ICIR / 超额 / 回撤做增量评判 → 进 SOTA 库，IC 去重 |
| 表达式沙箱 | Qlib RD-Agent | LLM 生成的公式绝不 `eval`，AST 解析 + 算子白名单 + 独立进程 |
| 分层输出 | AlphaChain | 决策卡（方向/信心/入场/止损/目标）→ 委员会投票与少数意见 → 完整报告 |
| 数据可信度披露 | AgentPit | 每条数据带来源和时间；取不到就熔断报错，不返回空数组冒充「没有」 |
| 绝对化表述合规改写 | AgentPit / 券商研报规范 | 结论前改写绝对化措辞、补风险提示，而不是拒答 |

## 二、我们采纳了什么（都已落地）

| 业界做法 | 我们的落地 | 位置 |
|---|---|---|
| 决策日志 + 事后对账（TradingAgents memory / AlphaChain 决策跟踪） | `journal.py`：`add` 记一笔判断 → 到期 `review` 自动拉真实收益 + 相对 SPY 超额 + 是否触止损 → `stats` 按 setup 汇总胜率 | `quant-history/scripts/journal.py` |
| 分层记忆（FinMem：快讯/财报/年报不同衰减） | `events.py` 已有的半衰期衰减（快讯 3h / 新闻 6h / 财报 24h / 指引 36h / 政策 48h） × 跨夜 0.6 × 跨周末 0.7，权重 <0.3 视为已消化 | `quant-signals/scripts/events.py` |
| 分层输出（决策卡 → 完整报告） | 新增「短线决策卡」模板 + `validate_report.py --profile card` 最小校验 | `references/output-template.md` |
| 多空对抗（防止墙头草） | 报告模板强制「看多 ≥3 条带数字 / 看空 ≥3 条带数字 / 裁决」 | `references/output-template.md` |
| 事件驱动 + 规则先行（公告事件 Agent） | 关键词 + 词边界匹配 + 严重度分级（severe 单条罚 2 级，moderate 需 ≥2 条） | `events.py` + `config/news_flags.json` |
| 技术指标作为结构化输入（TradingAgents 技术面分析师） | `indicators.py` 从 12 个扩展到 23 个指标（RSI2 / ATR% / %B / StochRSI / MFI / CMF / OBV / VWAP 偏离 / Keltner / Supertrend / VR / 缺口统计…） | `quant-core/scripts/indicators.py` |
| 短线/价量因子（Alpha101 平均持仓 0.6–6.4 天） | `short_term.py`：pullback（RSI2<10 + 趋势未破）/ breakout（20 日高 + 放量 + ADX≥18 + 站上 MA20）+ 历史命中统计 | `quant-signals/scripts/strategies/short_term.py` |
| 因子增量评判（IC / 胜率 / 回撤，不看好坏看增量） | `short_term.evaluate()`：信号日收盘命中 → 次日开盘入场 → 5 日持有 → 扣 2×10bp 成本，给 n/胜率/平均/中位/最差/止损率 | 同上 |
| 不适用数据不硬塞（AgentPit） | 所有报告强制「数据边界」章节；无 OPRA 就写「IV/OI 不可用」，不给替代估算 | `references/no-data-no-analysis.md` |
| 快慢模型分离 | 框架本身不绑定模型；由宿主 AI 决定，报告模板已按「决策卡（便宜）→ 完整报告（贵）」分层，可分别调用 | — |

## 三、我们没采纳的，以及为什么

| 业界做法 | 为什么不采纳 |
|---|---|
| LangGraph 状态图 + 多 Agent 角色编排 | 本框架是「脚本 + 单一模型」的 skill 形态，没有常驻服务；多 Agent 的价值（分工、辩论）已由「强制多空论证 + 校验器」用更低成本拿到 |
| 向量库/数据库存记忆 | 一个 Markdown/JSONL 文件 + 标的级检索就够；样本量（一个用户几百笔决策）远没到需要向量的程度 |
| 深度学习 / LightGBM 预测模型 | 样本量少（观察池 14 只 × 4 年），回测过拟合风险 > 收益；本框架的定位是「避免犯大错」而不是预测收益 |
| 实盘下单 / 密钥托管 | 直接调 Longbridge CLI 下单、账户状态本地可读；框架只做研究，不承担交易责任 |
| 事件打分模型（FastText/TextCNN） | 没有标注数据；词边界 + 严重度分级 + 模型复核标题原文（写进「数据边界」）够用 |
| 盘口/逐笔/高频 | 数据权限与成本都高，且与「日线收盘裁定」的定位冲突；需要时单独接 |

## 四、本轮跟着业界一起改的两处「过于严苛」

1. **事件新闻闸门**：原 `_match` 是纯子串匹配（"congress" 命中 "Congresswoman"、"downgrade" 命中「看多某公司同时下调另一家」），
   且 `severe` 因 tier 永远=3 而永不触发（轻证据重罚、重证据不罚）。
   现在：英文词加词边界；severe 单条即罚 2 级，moderate 需 ≥2 条才罚 1 级；清理歧义词表。
2. **市况闸门**：原 ADX≥25 只占 26% 交易日，Hurst 的 R/S 估计在 250 点上系统上偏（H≤0.45 出现率 0% → 恒定投趋势票）。
   现在：去掉 Hurst 投票、ADX 阈值 ≤25 给 3 票 / ≥20 给 2 票 / <18 震荡 2 票、ER 0.30/0.20；趋势市况约 31–48%。

> 这两条改动的实证记录在 `quant-workflow/references/event-driven-playbook.md（附录：短线操作手册）` 与 `analysis-framework.md` 第六部分。
