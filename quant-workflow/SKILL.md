---
name: quant-workflow
description: 量化工作流编排层。把 core/signals/portfolio/research 串成完整流程，生成每日决策报告（市场状态→标的信号→数据可信度→拥挤度→事件→动量→动作清单）和个股扫描。当需要"今天该做什么"的完整结论、或跑一次全流程时使用。依赖其他四个 quant skill。
---

# quant-workflow · 编排层

**职责**：把四个下层 skill 串成一条完整决策链，产出可读报告。**不含独立算法，只做编排。**

---

## ⛔ 第一原则：无数据不分析

> **没有数据支撑的判断不写。数据不足的标注局限后写。完全缺失的明确说"无法判断"。**

这是本 skill 的最高约束，**优先级高于以下所有规则**：

| 禁止 | 正确做法 |
|---|---|
| "主力在吸筹"（无持仓数据） | "无 13F，无法判断机构行为" |
| "根据经验，这种情况通常会反弹" | "历史 16 次类似信号，20 日胜率 56%" |
| "有望突破" / "或将回补" | 给价位 + 概率 + 证伪条件 |
| 只报结论，不说哪些数据没有 | 必须列「数据边界」章节 |

**报告强制包含「数据边界」表格**，列出每类数据的 ✅/⚠️/❌ 状态，
以及因此不能回答哪些问题。

全文见 `references/no-data-no-analysis.md`。

## 何时使用

| 需求 | 入口 |
|---|---|
| **装完之后先自检** | **`python3 doctor.py`** |
| 今天该做什么 | `run_daily.py` |
| 查几只股票的评级 | `scan.py` |

## 环境自检（首次使用必跑）

```bash
python3 doctor.py            # 完整检查
python3 doctor.py --quick    # 跳过网络请求
python3 doctor.py --json     # 机器可读
```

检查 8 类：Python 版本、pandas/numpy、Longbridge 安装、登录状态、数据连通、
六个 skill 完整性、跨 skill 依赖加载、配置文件就绪度。

**每一项失败都会给出可直接执行的修复命令**，结尾汇总去重后的问题清单。

前置依赖：**Python 3.10+ / pandas / numpy / Longbridge CLI + 已订阅行情**。
其余全部用标准库，不需要 jinja2、TA-Lib 或数据库。

## 设计原则：脚本取数，模型判断

这是本工作流最重要的一条约定。

### 脚本只做两件事

| 职责 | 例子 |
|---|---|
| **取数** | 调 CLI、解析 JSON、处理分页与格式 |
| **确定性计算** | PCR、ADX、ATR、净流入聚合、时间衰减系数、分位数 |

### 脚本不做的事：判断方向

**不写这样的代码：**

```python
if pcr < 0.5:
    signal = "看空"        # ❌ 把分析固化成阈值
```

**理由**：阈值是死的，场景是活的。同样是 `PCR = 0.64`：

- 高位横盘时 → Call 疯狂涌入，散户 FOMO，警惕见顶
- 暴跌 30% 后 → 抄底盘涌入，但抄底往往过早

**含义完全相反。**写死规则会让模型失去判断力。

### 判断交给模型

```python
d = options.fetch("NVDA.US")     # ✅ 只返回事实 + 参照系
# {"pcr": 0.641, "put_share": 0.391,
#  "reference": "1.0 为均衡，>1.3 恐慌，<0.5 贪婪"}
```

模型拿到事实后，按 `references/analysis-framework.md` 的框架结合上下文推理。

**这样做的收益**：模型能力升级时，判断力自动提升，不用改代码。

## 六维信号

个股判断不再只看 K 线，六个维度交叉验证。**任一维度数据缺失都不阻断主链。**

| # | 维度 | 数据源 | 脚本职责 | 模型职责 |
|---|---|---|---|---|
| 1 | **大盘环境** | SPY + QQQ 双指数 | 判 regime + 交叉验证 | 两指数分歧时判断该看哪个 |
| 2 | 技术面 | K 线 | ADX/Hurst/ER/均线 | 结合形态判断趋势阶段 |
| 3 | **期权** | `option volume` | PCR、行权价密度 | PCR 高低的含义 |
| 4 | **资金面** | `capital --flow` + 盘口 | 净流入、分时段、买卖压力 | 背离与持续性 |
| 5 | **事件时效** | `news` + 衰减系数 | 计算衰减权重 | 剩余效力如何影响定价 |
| 6 | 估值分位 | 同业 PE/PB | 算分位 | 便宜是否有理由 |

**修正层：Gamma 环境**（不是第七维，是修正前六维的可靠性）

正 gamma 下突破多为假、支撑较硬；负 gamma 下跌破会加速、反弹易失败。
同一根 K 线在两种环境下结论相反。

判断方法与修正规则见 `references/analysis-framework.md` 第四部分。
**数据边界**：无 OPRA 算不了 GEX，只能从 PCR + 到期日 + 行权价密度定性推断。

### 各模块用法

```bash
# 期权事实数据（可选，scan 需 --options）
python3 -c "import options;print(options.fetch('NVDA.US',spot=127.5))"

# 资金面（资金流 + 情绪温度 + 盘口压力）
python3 -c "import money_flow;print(money_flow.fetch('NVDA.US'))"

# 消息衰减系数（已并入 events）
python3 -c "import events;print(events.effective_weight('2026-12-11T21:00:00Z'))"
```

### 数据能力边界

| 数据 | 状态 |
|---|---|
| 期权 PCR、行权价列表 | ✅ 可用（默认不取，`--options` 开启） |
| 期权 IV / OI / MaxPain / Wall | ❌ 需 OPRA 权限，模块预留 `_has_opra()` |
| 资金流（分钟级累计→日净额） | ✅ 可用 |
| 市场情绪温度（含估值/情绪分） | ✅ 可用 |

### 方法论 references

| 场景 | 文档 |
|---|---|
| **第一原则（无数据不分析）** | **`references/no-data-no-analysis.md`** |
| 分析框架（矛盾分析 + 信号解读 + 输出模板） | `references/analysis-framework.md` |
| 工作流 SOP（组合层 + 技术层六步） | `references/workflow-sop.md` |
| 输出模板（结构 + 反例 + 校验） | `references/output-template.md` |
| **退出策略**（止损/止盈/时间止损） | `references/exit-strategy.md` |
| **趋势判断**（分层/波动率/相关性/周期；2027-01-02 由 trend-forecast.md 合并为附录） | `references/operating-manual.md` 附录 |
| **Gamma 挤压**（机制 + 边界；2027-01-02 由 gamma-squeeze.md 合并为附录 A） | `references/analysis-framework.md` 附录 A |
| **短线操作手册**（已否定存档；2027-01-02 由 short-term-playbook.md 合并为附录） | `references/event-driven-playbook.md` 附录 |
| **事件驱动手册**（指数纳入/解禁/舆论炸弹：分层触发 + 15m 确认 + T+2） | `references/event-driven-playbook.md` |
| **证据台账**（每条规则的状态/样本/结果/复现命令；写计划前先查） | `references/evidence-registry.md` |
| **观点卡**（实质意见第一屏：一句话观点/分歧点/最强反方/催化剂/赔率/期权隐含与估值锚/证伪/跟踪；单票 ⚠️ 轨道 ≤1%） | `references/thesis-card.md` |
| **操作手册**（每天几点做什么 · 3 张表 · 一票否决 · 执行三态） | `references/operating-manual.md` |
| **战法授权清单**（今天允许用哪些战法 / 禁用清单 / 0 仓观察） | `references/playbook.md` |

## 输出规范（强制）

**所有面向用户的个股分析，必须按 `references/output-template.md` 的结构输出，并通过校验。**

```bash
python3 scripts/validate_report.py report.md                       # 完整报告（32+ 项）
python3 scripts/validate_report.py card.md --profile thesis        # 观点卡（2026-12-29：给实质意见时先出这张）
python3 ../quant-history/scripts/journal.py add --from-card card.md  # 观点卡落库（JSONL + cards/ 副本）
python3 ../quant-history/scripts/journal.py grade                    # 复利评级 → 仓位上限（L0/L1=1% L2=2% L3=3% SUSPEND=0）
python3 ../quant-history/scripts/journal.py kelly --setup thesis     # 实测战绩喂半凯利（n<30 先验 45% + 1% 上限 + 熔断）
```

**给「实质意见」时第一屏用观点卡**（`references/thesis-card.md`）：一句话观点 → 分歧点（共识 vs 我的不同）→
催化剂与时间窗 → 赔率与仓位（**观点仓 ≤1%**）→ 证伪条件 → 跟踪点 → 数据边界；完整报告是体检与附件。

### 文件命名（强制）

```
<symbol>-report-<YYYYMMDD>.md        →  ~/work/AI量化/个股分析/     # 完整报告（体检）
<symbol>-thesis-<YYYYMMDD>.md        →  ~/work/AI量化/个股分析/     # 观点卡（下注理由，第一屏）
```

例：`nvda-report-20261213.md`、`nvda-thesis-20261229.md`。日期用**分析当天**，数据日期写在报告头部。
同一标的新分析**覆盖旧文件**，避免看错版本。

### 六个必填章节

| 章节 | 要求 |
|---|---|
| 结论 | 一句话，明确方向，禁止"需关注""视情况" |
| 看多 | ≥3 条，每条含数据 |
| 看空 | ≥3 条，每条含数据（**不是稻草人**） |
| 裁决 | 哪方占优，为什么 |
| 交易计划 | 入场 + 止损 + 移动止损 + 分批退出 + 时间止损 |
| 风险点 | ≥1 条，**每条含具体数字** |
| 证伪条件 | 可量测的阈值与时间窗口 |
| 数据边界 | 逐项列 ✅/⚠️/❌ + 因此不能下什么结论 |
| **重大新闻核对** | **≥3 条，每条标 利多/利空/中性 + 已定价/未定价**（2026-12-20 新增，防「爆炸新闻没分析出来」） |

### 为什么强制多空对辩

LLM 有顺从偏误——问"能买吗"给看多理由，问"要跌吗"给看空理由。**同一份数据，两个相反结论。**

强制同时为两边辩护，偏误被对冲。这也是识破"这个判断根本不成立"的方法：
如果某一方凑不出 3 条有数据的论据，说明**结论不该下**。

### 不合格的表现

```
❌ 结论：综合来看需要关注，谨慎为主          → 骑墙
❌ 风险点：主力资金流出，需警惕抛压          → 形容词
❌ 证伪条件：若市场环境恶化则判断失效        → 不可量测
❌ 只有看多没有看空                          → 单向偏误
```

校验器会逐项指出缺什么。**不通过就重写。**

## 五段式流程

```
① 选股 → ② 评估 → ③ 定仓位 → ④ 风控 → ⑤ 复盘
 research   signals   portfolio   portfolio   signals.jsonl
```

## 日报

```bash
python3 run_daily.py                        # 完整
python3 run_daily.py --universe core        # 只跑核心池
python3 run_daily.py --no-momentum          # 跳过板块动量
python3 run_daily.py --no-events            # 跳过事件（更快）
```

报告章节（**数据可信度排在所有结论之前**）：

```
一、市场状态
二、核心标的信号
三、数据可信度        ← 先验证数据再下结论
四、拥挤度与动量崩溃风险
五、事件与消息面
六、板块动量排名
七、今日动作清单
```

## 短线扫描（1–5 个交易日）

```bash
python3 scripts/short_scan.py --watchlist ai_semis        # 表：RSI2/ATR%/形态命中/止损/1R/2R
python3 scripts/short_scan.py --symbols NVDA.US AMD.US --backtest   # 附 4 年命中统计
```

- 止损 1.5×ATR，时间止损 3–5 个交易日；`short_route` 只在 CRISIS（VIX>30）否决
- 输出是「条件命中 + 参考价位」，结论按 `references/event-driven-playbook.md（附录：短线操作手册）` 写成**短线决策卡**
  （`validate_report.py card.md --profile card` 校验）
- 做完记进 `quant-history/scripts/journal.py`，到期自动对账（真实收益 + 相对 SPY 超额）

## 个股扫描

```bash
python3 scan.py --market US --symbols NVDA.US AAPL.US
python3 scan.py --market CN --symbols 600519.SH
python3 scan.py --market HK --symbols 700.HK
python3 scan.py --symbols NVDA.US --deep         # 附多周期共振
python3 scan.py --symbols NVDA.US --options      # 附加期权 PCR（默认关闭）
python3 scan.py --symbols NVDA.US --no-smart-money  # 跳过资金流/情绪

# 新闻审计（2026-12-20 新增）：抓正文 + 密度 + 标题全览 + 必读清单
#   单标的 scan.py 会自动附带；多标的加 --news-audit
python3 ../quant-signals/scripts/news_audit.py --symbol NVDA.US --top 5

# 金十 MCP（2026-12-28 新增）：本周财经日历 / 7x24 快讯（中文）
python3 ../quant-core/scripts/jin10_client.py calendar --star 3
python3 ../quant-signals/scripts/news_audit.py --symbol NVDA.US --jin10   # 官网新闻 + 金十快讯

# 补充数据源（2026-12-29，免费档）
python3 ../quant-core/scripts/yf_options.py --symbol NVDA.US --expiry 2027-01-15  # ATM IV / OI 墙 / MaxPain / GEX 估算
python3 ../quant-core/scripts/macro_client.py all                                  # VIX 历史 + 国债收益率
python3 ../quant-core/scripts/sec_client.py --symbol NVDA.US --facts               # 8-K 日历 + 财报 XBRL 原值（需 SEC_USER_AGENT 或 ~/.workbuddy/sec_user_agent）

# 预期与筹码（2026-12-29 新增）：分析师预期迁移 + 内部人 P/S 交易 + 财报 surprise（Finnhub 免费档，仅美股）
python3 ../quant-signals/scripts/expectation.py --symbol NVDA.US
#   scan.py 单标的美股默认附带该段；多标的加 --expectation
python3 ../quant-core/scripts/finnhub_client.py rec NVDA --limit 6       # 分析师评级按月
python3 ../quant-core/scripts/finnhub_client.py insider NVDA --days 90   # 内部人逐笔 + MSPR
python3 ../quant-core/scripts/finnhub_client.py earnings NVDA            # 财报 surprise（4 季）
#   对话中也可直接用 finnhub MCP 工具：finnhub_get_recommendations / get_insider_activity / get_earnings / get_company
#   报价/K 线仍以 Longbridge 为准；装法与 Node ≥24 坑见 docs/tools-setup.md

# 事件日价位表（2026-12-23 新增）：结构位/ATR/σ → L1-L3 分层触发 + 证伪位
python3 ../quant-signals/scripts/event_levels.py --symbol ANT.US --event-date 2026-12-21 --iv 0.839
```

### 观察池（可扩展）

```bash
python3 scan.py --watchlist all              # 全部 11 只
python3 scan.py --watchlist ai_semis         # AI 半导体
python3 scan.py --watchlist mega_tech        # 科技巨头
```

池子配置在 `config/watchlist.json`，改这里即可增减，无需改代码。
不可分析的标的（未上市/非支持市场）记在 `unavailable` 字段，附替代观察方案。

```bash
python3 watchlist_stats.py                   # 历史特征体检
python3 watchlist_stats.py --group ai_semis  # 只跑一组
```

**并发**：默认 4 个标的并行。单标的约 40 秒（其中 38 秒在等 CLI 返回），
3 标的从串行 57s 降到 30s，8 标的从 276s 降到 63s。

```bash
python3 scan.py --symbols A B C --workers 6   # 提高并发（实测 6 未触发限流）
python3 scan.py --symbols A B C --serial      # 串行，调试用
```

脚本输出只给**事实**，不给结论：

输出结构：

```
[市况] 大盘 regime + 置信度
[大盘] SPY/QQQ 交叉验证（一致 ✅ / 分歧 ⚠️）
[情绪] 市场温度 + 10日变化
────── 主表：价格/技术/策略/grade + 期权PCR/资金净流入 ──────
[期权]   PCR、Call/Put 成交量、行权价密度、近月到期日
[资金流] 当日净流入、开盘/尾盘分时段、日内形态
```

**这些全是事实，没有"看多/看空"。**判断由你（模型）做。

## 输出与留痕

| 内容 | 路径 |
|---|---|
| 日报 | `output/daily_YYYY-MM-DD.md` |
| 信号留痕 | `output/signals.jsonl`（append-only） |
| 扫描快照 | `output/scan_latest.json` |

**没有日志就没有学习**——`signals.jsonl` 是日后算信号胜率的唯一依据。

更完整的历史沉淀（快照对比 + 经验库）用 `quant-history`：

```bash
python3 ../quant-history/scripts/snapshot.py --note "判断说明"
python3 ../quant-history/scripts/compare.py
```

## 三条铁律

1. **不确定就不做**——真实流程里，大部分时候答案是"不交易"
2. **仓位先于标的**——再好的股票，超 20% 单票也是错的
3. **止损不看理由**——到了就走

## 测试

```bash
python3 tests/test_all.py     # 全部断言（约 200 条），覆盖全部 5 个 skill
```

## 依赖

`quant-core` · `quant-signals` · `quant-portfolio` · `quant-research`

**协作**：`quant-history` 负责历史快照与经验沉淀，与本 skill 配合形成「分析 → 存档 → 复盘」闭环。
