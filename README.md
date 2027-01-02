<img src="docs/banner.svg" alt="quant" width="100%">

> **一个诚实的量化研究框架：先判断市况，再决定仓位，并且告诉你策略什么时候会失效。**

不是"AI 选股神器"。这个项目最想做的事，是帮你**避免犯大错**，而不是承诺收益。

[![CI](https://github.com/lucky-ethan/quant-trading/actions/workflows/ci.yml/badge.svg)](https://github.com/lucky-ethan/quant-trading/actions/workflows/ci.yml)
[![Tests](https://img.shields.io/badge/tests-passing-brightgreen)]()
[![Python](https://img.shields.io/badge/python-3.10%2B-blue)]()
[![License](https://img.shields.io/badge/license-MIT-green)]()

---

## 目录

- [它解决什么问题](#它解决什么问题)
- [设计哲学：脚本取数，模型判断](#设计哲学脚本取数模型判断)
- [第一原则：无数据不分析](#第一原则无数据不分析)
- [整体架构](#整体架构)
- [数据分析：六维信号](#数据分析六维信号)
- [指标体系](#指标体系)
- [短线操作（1–5 日）](#短线操作15-日)
- [业界 AI 股票分析怎么做的](#业界-ai-股票分析怎么做的)
- [方法论：四步递进](#方法论四步递进)
- [快速开始](#快速开始)
- [噪音识别](#噪音识别)
- [历史借鉴与自我进化](#历史借鉴与自我进化)
- [退出策略](#退出策略)
- [示例报告](#示例报告)
- [怎么用：五个场景](#怎么用五个场景)
- [接入你的 AI 工具](#接入你的-ai-工具)
- [核心亮点](#核心亮点)
- [诚实的地方](#诚实的地方)
- [图的编辑](#图的编辑)
- [三条硬规则](#三条硬规则)
- [自定义](#自定义)
- [免责声明](#免责声明)

---

## 它解决什么问题

大多数散户亏钱，不是因为选错股票，而是因为：

| 问题 | 这个项目的解法 |
|---|---|
| 不知道自己处在什么市况 | `regime.py` 用 ADX/ER/均线排列/VIX 判断趋势/震荡/危机 |
| 一有好消息就满仓 | `kelly.py` 算凯利仓位，默认打五折 |
| 买了之后不知道什么时候卖 | 2ATR 止损 + 回撤熔断 |
| 数据是假的还当真 | 截断检测、覆盖率门槛、`verify.py` 校验 |
| 不知道策略什么时候失效 | `walkforward.py` 滚动验证 + `backtest_robust.py`（DSR 扣多次尝试 / 双成本 / 多种子）+ `lookahead_check.py` 前视门禁 |
| 分析没落到动作 | 强制收敛：结论 / 价位 / 风险点 / 检查清单 |

---

## 设计哲学：脚本取数，模型判断

这是本项目最重要的一条约定，决定了所有代码的组织方式。

### 分工边界

```
脚本 = 感官    取数（CLI/JSON）+ 确定性计算（PCR/ADX/ATR/净流入/衰减系数）
模型 = 大脑    结合上下文判断方向、强弱、真伪
```

### 脚本不做判断

**不写这样的代码**：

```python
if pcr < 0.5:
    signal = "看空"        # ❌ 把分析固化成阈值
```

**理由**：阈值是死的，场景是活的。同样是 `PCR = 0.64`：

| 情境 | 含义 |
|---|---|
| 高位横盘 | Call 疯狂涌入，散户 FOMO，警惕见顶 |
| 暴跌 30% 后 | 抄底盘涌入，但抄底往往过早 |
| 财报前 | 可能赌财报，或做跨式策略 |

**含义完全相反。** 写死规则会让模型失去判断力。

### 判断的唯一标准

| 类型 | 处理 | 例子 |
|---|---|---|
| 有学界/行业标准定义 | ✅ 可写死 | ADX>25 判趋势（Wilder 原始定义）、PCR=Put/Call（算术）、衰减=0.5^(t/hl)（数学） |
| 依赖情境分析 | ✅ 交模型 | PCR 0.64 意味着什么、资金流出 7 亿是恐慌还是洗盘 |

**收益**：模型能力升级时判断力自动提升，不用改代码。

---

## 第一原则：无数据不分析

> **没有数据支撑的判断不写。数据不足的标注局限后写。完全缺失的明确说「无法判断」。**

这条优先级高于所有其他规则。原因：LLM 有个结构性缺陷——**它能把没依据的内容写得和有理有据的内容一样流畅。**

```
❌ "机构可能正在低位吸筹，从资金面背离可以看出。"
```

读起来专业，但：有 13F 吗？没有。背离多少？没说。**这是虚构的。**

### 三条硬规则

| 规则 | 反例 | 正确做法 |
|---|---|---|
| 每条论据能指到具体数字 | "主力在吸筹" | "无 13F，无法判断机构行为" |
| 禁用无依据短语 | "根据经验"、"一般来说"、"有望"、"或将" | 给数字 + 概率 + 证伪条件 |
| 必须声明数据边界 | 只报结论不说缺什么 | 列出每类数据 ✅/⚠️/❌ |

### 报告强制包含「数据边界」

```markdown
## 数据边界

| 数据 | 状态 | 影响 |
|---|---|---|
| K 线 / 技术指标 | ✅ 300 根完整 | 可用于趋势判断 |
| 资金流 | ⚠️ 仅单日 | 无法判断持续性 |
| 机构持仓（13F） | ❌ 无 | 不能判断机构是否在吸筹 |
| 期权 OI / IV | ⚠️ 仅 yfinance 延迟估算 | GEX/MaxPain 可估算，非实时报价 |

因此本报告不能回答：机构在做什么、下跌是恐慌还是有序派发。
```

**全 ✅ 的报告不可信**——任何实盘分析都有数据盲区。

### 已做成可执行校验

`validate_report.py` 会自动检测：
- 缺「数据边界」章节 → 不合格
- 数据边界全是 ✅ 没承认缺失 → 不合格
- 出现「根据经验」「一般来说」「主力吸筹」等 18 个禁用短语 → 不合格

详见 `quant-workflow/references/no-data-no-analysis.md`。

---

## 整体架构

### 五层结构

<img src="docs/arch-layers.png" alt="五层架构" width="100%">

> 矢量版：[`docs/arch-layers.svg`](docs/arch-layers.svg)　可编辑源：[`docs/arch-layers.drawio`](docs/arch-layers.drawio) — 用 draw.io 打开可改结构、配色、文字
>
> 2026-12 更新：加入 **`quant-history`**（历史借鉴，与 workflow 平级、消费其产物）和**数据源层**
> （Longbridge 主源 + 5 个免费补充源：金十 / Finnhub / yfinance / CBOE · 财政部 / SEC）。

| Skill | 一句话 | 单独可用 |
|---|---|---|
| **core** | 拿数据、算指标、判断数据真假 | ✅ 完全独立 |
| **signals** | 判断能不能买 | ✅ 需 core |
| **portfolio** | 决定买多少 | ✅ 需 core |
| **research** | 验证策略、选股 | ✅ 需 core + signals |
| **workflow** | 一条命令出完整结论 | ✅ 需全部 |
| **history** | 历史快照 · 对比 · 经验库 | ✅ 需 workflow |

**关键设计：`portfolio` 不依赖 `signals`。**
只想要仓位管理的人，拿走 `core + portfolio` 两个目录即可。

### 数据流

<img src="docs/data-flow.png" alt="数据流" width="100%">

> 矢量版：[`docs/data-flow.svg`](docs/data-flow.svg)　可编辑源：[`docs/data-flow.drawio`](docs/data-flow.drawio)
>
> 2026-12 更新：补充源（金十 MCP / Finnhub MCP / yfinance 期权 / CBOE · 财政部 / SEC EDGAR）经各自 client 或 MCP 接入
> → `news_audit` / `yf_options` / `macro` · `sec` → `scan.py` → 模型判断 → `validate_report` → 证据台账。
> 数据源边界见 [`docs/data-sources.md`](docs/data-sources.md)，装法见 [`docs/tools-setup.md`](docs/tools-setup.md)。

---

## 数据分析：六维信号

个股判断不只看 K 线，六个维度交叉验证。**任一维度缺失都不阻断主链。**

| # | 维度 | 数据源 | 脚本算 | 模型判 |
|---|---|---|---|---|
| 1 | **大盘环境** | SPY + QQQ 双指数 | 判 regime + 交叉验证 | 两指数分歧时看哪个 |
| 2 | 技术面 | 日线 K 线 | ADX/ER/均线排列/ATR/RSI2/缺口 | 趋势处于什么阶段 |
| 3 | **期权**（可选） | `option volume` | PCR、行权价密度 | PCR 高低的含义 |
| 4 | **资金流** | `capital --flow` | 净流入、分时段聚合 | 背离与持续性 |
| 5 | **事件时效** | `news` + `news detail` | 衰减权重 / 新闻密度 | 读正文判 利多/利空、已定价/未定价 |
| 6 | 估值分位 | 同业 PE/PB | 算分位 | 便宜是否有理由 |

另有两个**补充维度**（不改变六维主链，缺失不阻断）：**重大新闻核对**（`news_audit.py`，见下）与
**预期与筹码**（`expectation.py` ← Finnhub：卖方预期迁移 / 内部人 P·S 交易 / 财报 surprise，2026-12-29 新增）。

### 数据口径

| 数据 | 口径 | 说明 |
|---|---|---|
| 资金流 | 分钟级**累计**净流入 | 取末值 = 当日净额；首尾差 = 全天累计 |
| 情绪温度 | 0–100（市场整体，非个股） | 含 temperature / valuation / sentiment 三维 |
| PCR | Put 成交量 / Call 成交量 | 1.0 为均衡，>1.3 恐慌，<0.5 贪婪 |
| 衰减权重 | 0.5^(t/half_life) × 跨夜0.6 × 跨周末0.7 | <0.3 视为已消化 |

### 数据能力边界

| 数据 | 状态 |
|---|---|
| 日线/周线 K 线 | ✅ Longbridge 已订阅 |
| 实时报价 | ✅ 美股 LV1 / 港股 LV1 |
| 资金流（分钟级） | ✅ 可用 |
| 市场情绪温度 | ✅ 可用（含历史序列） |
| 期权 PCR、行权价列表 | ✅ 可用（默认不取，`--options` 开启） |
| 期权 IV / OI / MaxPain / Wall | ❌ 需 OPRA 权限，模块已预留 `_has_opra()` → **替代**：`yf_options.py`（yfinance，延迟 15 分钟） |
| 期权链结构估算（ATM IV / OI 墙 / MaxPain / GEX） | ✅ `yf_options.py`（Yahoo，非官方、非实盘报价） |
| 预期修正（EPS 一致预期趋势 / 目标价 / 评级变动） | ✅ `yf_estimates.py`（Yahoo 非官方） |
| 宏观（VIX 历史 / 国债收益率曲线） | ✅ `macro_client.py`（CBOE / 财政部 CSV，无 key） |
| SEC EDGAR（8-K 日历 / 财报 XBRL 原值） | ✅ `sec_client.py`（免费，无 key） |
| K 线指定日期范围 | ❌ 报 `301607`，改用 `--count` |
| 金十 MCP：财经日历 / 7x24 快讯 / 资讯 / 宏观品种 | ✅ 已接入（token 在本机 `~/.workbuddy/mcp.json`，**不进仓库**） |
| Finnhub（MCP + `finnhub_client.py`）：分析师预期 / 内部人交易 / 财报 surprise / 估值与同业 | ✅ 已接入（免费 key 在本机 `~/.workbuddy/mcp.json`；仅美股、60 次/分钟；**不作行情主源**） |

### 数据质量校验

**截断检测**（防静默错误）：

```
API 返回 200 但数据可能被截断。
检查：实际根数 == 请求根数？且首根日期 == 期望起始日？
任一不符 → 标记不可信，不用于指标计算
```

**失败分级**：

```
核心链（价格/技术）→ fail-close，失败即停
增强链（基本面/新闻/期权）→ fail-open，标注 not_supported
```

### 新闻审计：从标题到正文（2026-12 新增）

**起因**：ANT 报告拿到 100 分，却漏了当天两条能影响走势的新闻——
「招股书承诺支出 9009 亿美元」（在正文第 2 段）和「预训练禁令 → MITNC 代码级封锁」
（标题不含任何红旗词）。根因是事件闸门**只看标题 + 只匹配静态词表**。

**修法**（`quant-signals/scripts/news_audit.py`，单标的 `scan.py` 自动附带）：

```bash
python3 quant-signals/scripts/news_audit.py --symbol NVDA.US --top 5
```

| 步骤 | 做什么 | 确定性 |
|---|---|---|
| 密度 | 近 24h / 48h 条数 vs 之前日均基线（`news_burst`） | 脚本算 |
| 标题全览 | 近 5 天 30 条标题倒序全列 | 脚本取 |
| 正文摘录 | 最新 5 篇（+关键词命中的）抓 `news detail`，缓存复用 | 脚本取 |
| 价格异动 | 1 日 / 5 日涨跌、ATR%、量比 | 脚本算 |
| 指数事件 | `index_event` 词档（纳入/再平衡/被动买盘）→ 抽 `$X billion` 被动买盘线索 | 脚本标线索 |
| 判断 | 利多 / 利空 / 中性 + **已定价 / 未定价**；指数事件另写「**短期 vs 长期**」 | **模型判** |

报告强制新增章节 `## 重大新闻核对`（≥3 条，逐条标方向与定价状态），
`validate_report.py` 缺章节 / 缺方向 / 缺定价状态都判不合格；
`news_flags.json` 新增 `narrative` 词档（抵制 / 许可封锁 / 解禁供给 / 承诺支出等，只排序不降级）。

### 金十数据 MCP：财经日历 + 7x24 快讯（2026-12-28 新增）

**接入**：WorkBuddy 自定义 MCP `jin10`（`https://mcp.jin10.com/mcp`，`Authorization: Bearer <token>`）。
token 只放本机 `~/.workbuddy/mcp.json`（权限 600），**不写进仓库、文档、日志**；也可用环境变量 `JIN10_TOKEN` 覆盖。

| 能力 | 工具 | 说明 |
|---|---|---|
| 本周财经日历 | `list_calendar` | 字段：`star`（1–5 星）/ `actual` / `consensus` / `previous` / `affect_txt`（利多/利空） |
| 7x24 快讯 | `list_flash` / `search_flash` | 中文、覆盖个股；搜索最多 150 条、不可翻页 |
| 深度资讯 | `list_news` / `search_news` / `get_news` | 文章列表 / 搜索 / 正文 |
| 行情（97 品种） | `get_quote` / `get_kline` | 黄金、原油、外汇、各国指数；**不含美股个股** |

```bash
python3 quant-core/scripts/jin10_client.py calendar --star 3      # 本周 3 星及以上事件
python3 quant-core/scripts/jin10_client.py flash NVDA             # 按标的搜快讯（自动用中文别名）
python3 quant-signals/scripts/news_audit.py --symbol NVDA.US --jin10   # 审计尾部附金十快讯
```

**边界**：① 行情不含美股个股（个股行情/K 线仍用 Longbridge）；② 快讯只有一段话，只作线索，
原文在返回的 `url`；③ 日历只有当前自然周；④ token 未配置/失效时 `--jin10` 静默跳过，不阻断主审计。

### Finnhub：分析师预期 · 内部人交易 · 财报 surprise（MCP + 脚本，2026-12-29 新增）

补 Longbridge 弱/没有的四块：**卖方评级趋势、内部人交易、财报 actual vs estimate、估值与同业**。

**接入**：WorkBuddy 自定义 MCP `finnhub`（本地 stdio，`@cyanheads/finnhub-mcp-server`，免费 API key 在
[`finnhub.io`](https://finnhub.io/register) 注册）。key 只放本机 `~/.workbuddy/mcp.json`（权限 600），**不进仓库**。
⚠️ 该包要求 **Node ≥24**，WorkBuddy 自带 npx 是 Node 22 会起不来 —— 改法（绝对路径 node + 固定目录安装）见
[`docs/tools-setup.md`](docs/tools-setup.md) §五。

**脚本链路**：`quant-core/scripts/finnhub_client.py` 直连 Finnhub REST（读同一把 key）→
`quant-signals/scripts/expectation.py` 生成「**预期与筹码**」摘要；`scan.py` 单标的美股默认附带（多标的加 `--expectation`）；
个股报告新增必填章节 `## 预期与筹码`（`validate_report.py` 会卡「缺章节 / 无数字 / 内部人不分买卖」）。

```bash
python3 quant-core/scripts/finnhub_client.py check                 # key / 连通性（不打印 key）
python3 quant-signals/scripts/expectation.py --symbol NVDA.US      # 卖方预期迁移 + 内部人 P/S + 财报 surprise
python3 quant-core/scripts/finnhub_client.py rec NVDA --limit 6    # 分析师评级按月
python3 quant-core/scripts/finnhub_client.py insider NVDA --days 90
python3 quant-core/scripts/finnhub_client.py earnings NVDA
```

实测 NVDA（2026-12-29）：分析师 71 家，12 月 buy 侧 58（环比 **−8**）、hold 2→11（+9）、加权 4.30→4.07（**评级迁移偏下修**）；
近 90 天内部人 33 笔：公开市场买入 **P 0 笔** / 卖出 **S 19 笔**（净 −6.8 万股，约 $9.5M），机械交易（授予/缴税）14 笔；
近 4 季财报 actual 全部超预期（+6.13% / +3.82% / +4.34% / +3.62%，均值 +4.48%）。

| 工具 | 补什么 | 免费档边界 |
|---|---|---|
| `finnhub_get_recommendations` | 每月 strong-buy / buy / hold / sell / strong-sell 家数（看评级**迁移方向**，不只看均值） | — |
| `finnhub_get_insider_activity` | `transactions`：Form 4/5 逐笔（默认 90 天）；`sentiment`：月度内部人情绪 MSPR | 单次约 100 行，不保证完整 |
| `finnhub_get_earnings` | `history`：过去季度 actual/estimate EPS + surprise；`calendar`：日期窗口内财报 | history 免费 **4 个季度**；calendar 约 1 个月历史 |
| `finnhub_get_company` | profile、P/E / P/B / EPS / 52 周区间 / beta / 股息率 / 利润率 / 增速、同业 | 仅美股 |
| `finnhub_get_news` | `company`：单标的新闻（标题/来源/时间/摘要/URL）；`market`：general / forex / crypto / merger | 聚合新闻，非官方公告 |
| `finnhub_get_quote` | 现价 / 涨跌 / OHLC / 前收 + 是否盘中实时（与 Longbridge 交叉校验用） | 仅美股 |
| `finnhub_search_symbols` | 公司名 / 代码片段 → 代码 | — |

**边界**：① **只美股**，国际代码报 `not_us_or_paid`；② 免费档 60 次/分钟，财报历史只有 4 个季度，**不能用来回测**；
③ 报价/K 线/资金流仍以 Longbridge 为准，冲突时信 Longbridge；④ 分析师评级是**按月快照（滞后确认）**，内部人含机械交易且 Form 4 有申报滞后，财报会计口径 Finnhub 未声明（通常非 GAAP）；
⑤ 脚本链路只接了 rec / insider / earnings / company（新闻仍走 Longbridge + `news_audit`，未接 Finnhub news）。

### 观点卡：从「体检」到「下注理由」（2026-12-29 新增）

之前的输出契约有一个死结：证据台账只有 ✅ 才能开仓，而 ✅ 是 0 条 → 每只票的答案都是「观望 / 数据不足」。
观点卡把「**单票观点**（n=1，⚠️ 轨道，≤1% 观点仓）」和「**统计证据**（✅ 台账，正常仓位）」分成两条轨道：

```markdown
# 观点卡 · NVDA.US · 2026-12-29
> 观点类型：单票叙事（thesis）｜置信度：⚠️ 初步｜仓位权限：≤1%（观点仓）｜有效期：10 个交易日

## 一句话观点        ← 有方向：做多 / 做空 / 观望等某个条件（禁止「需关注」「视情况」）
## 分歧点            ← 共识是什么 vs 我的不同是什么
## 最强反方          ← 如果我看错最可能错在哪（必须带数字）
## 催化剂与时间窗    ← 带日期的事件
## 赔率与仓位        ← 入场 / 止损 / 目标 / 盈亏比 / 主观胜率 / 仓位（≤1%）
## 期权隐含与估值锚  ← ATM IV → 1σ 区间 vs 止损/目标；forward P/E（现价 ÷ 一致预期 EPS）
## 证伪条件          ← 含数字阈值
## 跟踪点            ← 每天/每周盯什么
## 数据边界          ← 表格 + 承认缺失
```

```bash
python3 quant-workflow/scripts/validate_report.py card.md --profile thesis        # 校验（31 项）
python3 quant-history/scripts/journal.py add --from-card card.md                   # 落库（纯文本）
python3 quant-history/scripts/journal.py review                                    # 到期拉真实行情对账
python3 quant-history/scripts/journal.py stats                                     # 胜率 / 平均 / 超额 / Brier
python3 quant-history/scripts/journal.py report                                    # 归因报告 → journal/reports/attribution-YYYYMMDD.md
```

- **不需要数据库**：记录追加到 `~/work/AI量化/历史借鉴/journal/decisions.jsonl`，观点卡原文副本存 `journal/cards/<id>_<SYMBOL>.md`；能 grep、能 git、能手改
- 对账时用**主观胜率**算 **Brier**（`mean((p − 实际)^2)`，0.25 ≈ 无信息，越低越准）——你的「概率感觉」准不准，第一次有了数
- 规则：单票观点 **≤1% 仓位**；要 >1% 必须走 ✅ 统计证据或完整报告 32 项校验
- 规范：[`quant-workflow/references/thesis-card.md`](quant-workflow/references/thesis-card.md) ｜ 示例：[`examples/nvda-thesis-20261229.md`](examples/nvda-thesis-20261229.md)（校验 100/100）
- **每天照着做**：[`operating-manual.md`](quant-workflow/references/operating-manual.md)（时间轴 / 3 张表 / 一票否决 / fill·cancel·track）
- **今天能用哪把锤子**：[`playbook.md`](quant-workflow/references/playbook.md)（允许 / 禁用 / 0 仓观察）

### 复利规则：用记录换仓位（2026-12-30 第 2 批）

之前 `journal` 只记数，`kelly` 用回测胜率（基本被否），回撤熔断只写在文档里。现在接成闭环：

```bash
python3 quant-history/scripts/journal.py grade                  # 评级 → 仓位上限（写 journal/grade.json）
python3 quant-history/scripts/journal.py kelly --setup thesis   # 实测战绩喂半凯利（n<30 强制先验 45% + 1% 上限）
python3 quant-history/scripts/journal.py equity --record 12650  # 手记净值（portfolio.py 也会自动写）
python3 quant-history/scripts/journal.py equity                 # 总收益 / CAGR / 最大回撤 / 当前回撤 / Sharpe
python3 quant-history/scripts/journal.py guard                  # 当前回撤 → 熔断乘数（×0.5 / ×0.3 / ×0）
```

| 复利等级 | 条件（已对账记录） | 仓位上限 |
|---|---|---|
| L0 试错 | n < 10 | 1% |
| L1 试单 | 10 ≤ n < 30 | 1% |
| **L2 标准** | n ≥ 30 且 胜率 ≥ 50% 且 平均超额 > 0 | **2%** |
| **L3 加强** | L2 且 n ≥ 60、Brier ≤ 0.22、近 20 笔超额 > 0 | **3%** |
| SUSPEND | n ≥ 10 但 胜率 < 50% 或 平均超额 ≤ 0 | **0（暂停）** |

- 降档：Brier > 0.30 → 回 L1；连亏 ≥ 3 笔 → 降一档
- **熔断真正拦截**：回撤 10–15% → ×0.5、15–20% → ×0.3、≥20% → ×0（`blocked`）；乘数作用在 grade 上限之后
- 代码：`quant-portfolio/scripts/guard.py`、`kelly.suggest(guard_mult=...)`、`quant-history/scripts/journal.py`（`grade / kelly / equity / guard`）
- **没到 n≥30 之前，一切扩仓都是自欺**：`kelly` 在 n<30 时无视实测胜率、强制 45% 先验 + 1% 上限

### 安全边际 · 不买清单 · 持有纪律（2027-01-02 新增）

把「便宜」变成「值得」，并给「不动」一个可量化的理由：

```bash
python3 quant-signals/scripts/safety_margin.py --symbol NVDA.US   # FCF 收益率 vs 10y + 红旗
python3 quant-signals/scripts/safety_margin.py --watchlist        # 观察池批量
python3 quant-research/scripts/holding_discipline.py              # 买入持有 vs 错过最好 N 天
```

- **安全边际** = FCF 收益率（最新财年 OCF − Capex ÷ 市值）− 10y 美债；≥ +3pp 才算有，< 0 就是没有。
  NVDA 实测：FCF 96.7B / 市值 $3236B = **2.99%** vs 10y **5.21%** → 差 **−2.22pp，无安全边际**（命中红旗 `yield_below_bond`）
- **不买清单（红旗）**：FCF 为负 · 跑不过 10y · 近 5 年 ≥2 年 FCF 为负 · 抛物线破裂 · 高杠杆 · 内部人 90 天净卖 ≥$10M → 命中即标红
- **持有纪律**（SPY 2023-01→2026-12，999 日）：买入持有 **+96.1% / 年化 18.41%**；错过最好 10 天 → **+36.6% / 8.15%**；
  反过来躲过最差 10 天 → +187.2%。**任何择时/轮动的及格线 = 同池买入持有**（我们实测的动量轮动/海龟/短线全部跑输）
- 日报动作清单第 0 行固定输出「⛔ 今日禁止（不买清单）」（regime + 美联储/利率状态推出来）
- 产出：`~/work/AI量化/策略研究/持有纪律-20270102.md` ｜ 读法见 `analysis-framework.md` §八

### 四个无 key 补充数据源（2026-12-29 新增）

补上「无 OPRA」「没有宏观序列」「没有申报原文」「看不到市场预期修正」四个长期缺口，全部免费、不需要 API key：

| 脚本 | 来源 | 输出 | 边界 |
|---|---|---|---|
| `quant-core/scripts/yf_options.py` | yfinance（Yahoo Finance） | ATM IV / IV skew / Put-Call OI / OI 墙 / Max Pain / 净 GEX 估算 / Gamma 翻转价 | 延迟 ~15 分钟、非官方接口（可能 429）；IV 对低流动性合约不可靠；GEX 按「做市商 long call / short put」假设估算，非交易所公布值 |
| `quant-core/scripts/macro_client.py` | CBOE VIX CSV + 美国财政部收益率 CSV | VIX 最新/20 日均/一年分位；1M–30Y 全曲线 + 10y−2y / 10y−3m 利差 | 只有 VIX 与国债收益率；不含 CPI/非农（用金十 `list_calendar`） |
| `quant-core/scripts/sec_client.py` | SEC EDGAR（submissions / companyfacts） | 近 N 天 8-K（item 编号+含义+原文 URL）；营收/净利/EPS/经营利润/毛利/资产/现金 的 as-filed 时序 | 仅 SEC 注册主体；`recent` 约最近 1000 条申报；XBRL 不做归一化；需 `SEC_USER_AGENT` |
| `quant-core/scripts/yf_estimates.py` | yfinance（Yahoo Finance） | **预期修正**：EPS 一致预期 30/90 天变化、30 天上调/下调家数、目标价均值/中位/区间 vs 现价、近 120 天目标价/评级变动 | Yahoo 非官方、可能缺字段/滞后；仅美股；Finnhub 免费档这 4 个接口实测 403，由它代偿 |

```bash
python3 quant-core/scripts/yf_options.py --symbol NVDA.US --expiry 2027-01-15
python3 quant-core/scripts/macro_client.py all
python3 quant-core/scripts/sec_client.py --symbol NVDA.US --facts
python3 quant-core/scripts/yf_estimates.py NVDA.US          # 预期修正（EPS 趋势/目标价/评级变动）
```

> ⚠️ `yf_options` 是 **OPRA 的替代（非等价）**：能算 GEX / MaxPain 结构估计，但不是实时报价；
> 真要做期权定价/下单，仍需 OPRA（Longbridge 订阅）或 ThetaData / Massive。

`sec_client.py` 的 User-Agent（SEC 要求带联系方式；优先级：环境变量 → 本机文件 → 默认占位值）：

```bash
export SEC_USER_AGENT="quant-research you@example.com"        # 推荐写进 ~/.zshenv
echo 'quant-research you@example.com' > ~/.workbuddy/sec_user_agent   # 或本机文件（不进仓库）
```

数据源全表与边界见 **[`docs/data-sources.md`](docs/data-sources.md)**。

---

## 指标体系

项目共用到 **30+ 个指标**（2026-12 新增 10 个短线指标，见第九类）。下表的「决策」列很关键——**只有标记 ✅ 的才真正影响评级，
其余仅作展示或参考**。

### 一、趋势类

| 指标 | 含义 | 作用 | 本项目怎么用 | 决策 |
|---|---|---|---|---|
| **ADX(14)** | 趋势强度，不看方向。0–100，越高趋势越强 | 判断该用趋势战法还是震荡战法 | `regime.py`：**≥25 给 3 票、≥20 给 2 票、<18 震荡 2 票**（2026-12 校准：原 25/20 只占 26% 交易日） | ✅ |
| **+DI / −DI** | 上升/下降方向指标（Wilder 体系） | 与 ADX 配合定方向 | `+DI > −DI` → TREND_UP；反之 TREND_DOWN。当前 NVDA：+14.0 / −37.1，空头完全主导 | ✅ |
| **MA20 / MA50** | 20 / 50 日均线 | 判断价格位置与均线排列 | 用于「价格 vs 均线」的相对位置；空头排列（价 < MA20 < MA50）视为弱势确认 | ✅ |
| **Donchian(10/20)** | 唐奇安通道：过去 N 日的最高/最低价 | 海龟战法的突破信号 | `trend.py`：**收盘价 > 20 日高点**才触发买入；10 日通道用于短周期 | ✅ |
| **ER(10)** | Kaufman 效率比：净位移 / 总路程。0–1 | 衡量趋势的「直线程度」，避免锯齿假趋势 | `regime.py` 三票之一：ER 高说明单边流畅，ER 低说明反复震荡 | ✅ |
| Hurst | 长记忆性。>0.5 有持续性，<0.5 均值回归 | 判断该做趋势还是做反转 | **只展示不投票**：R/S 在 250 点样本系统上偏（实测 H≤0.45 出现率 0%），等价于恒定投趋势票 | ❌ |
| MACD | 快慢均线差值（DIF/DEA/柱） | 动量与背离 | **已计算但未参与决策**，仅在 enrich 中输出备用 | ❌ |

### 二、波动类

| 指标 | 含义 | 作用 | 本项目怎么用 | 决策 |
|---|---|---|---|---|
| **ATR(14)** | 平均真实波幅，单位与价格相同 | 衡量日常波动，用于止损距离与仓位缩放 | ① 止损：**收盘价 − 2×ATR**（`portfolio.py`、`trend.py`）<br>② 仓位：ATR 越大，同样风险预算下买得越少 | ✅ |
| **布林带** | MA20 ± 2σ 的上下轨 | 界定震荡区间边界 | `grid.py`：RANGE 市况下，**下轨买入、上轨卖出**；带宽收窄视为变盘前兆 | ✅ |
| 波动率分位 | 当前波动率在过去 N 日的百分位 | 识别「异常放大」 | `crowding.py`：**>99 分位**视为拥挤，仓位减半 | ✅ |

### 三、动量类

| 指标 | 含义 | 作用 | 本项目怎么用 | 决策 |
|---|---|---|---|---|
| RSI(14) | 相对强弱，0–100。<70 超买，<30 超卖 | 超买超卖提示 | **仅展示在表格中，不参与评级**。原因：强趋势中 RSI 可长期钝化，用它做反转常被打脸 | ❌ |
| **涨跌幅** | 当日 / 5 日 / 20 日涨跌 | 动量与位置判断 | 5 日跌幅用于资金面/期权的情境解读（如「PCR 低 + 5 日跌 8%」） | ✅ |

### 四、市况类

| 指标 | 含义 | 作用 | 本项目怎么用 | 决策 |
|---|---|---|---|---|
| **regime** | 市场状态：TREND_UP / TREND_DOWN / RANGE / CRISIS / NEUTRAL | **决定用哪把锤子**，是整个体系的第一道门 | 由 ADX + ER + 均线排列 + VIX 投票得出；TREND_DOWN 时**个股一律禁做多**，评级强制 D（短线另走 `short_route`） | ✅ |
| **confidence** | 判定置信度 0–1 | 表示市况判断的可靠程度 | 主基准与辅助指数（SPY+QQQ）同向时 +0.03；分歧时标注「结构分化」 | ✅ |
| **VIX** | 隐含波动率指数 | 系统性风险度量 | **>30 直接判 CRISIS**，停止一切买入；作为 regime 的一票否决项 | ✅ |

### 五、资金面（`money_flow.py`）

| 指标 | 含义 | 作用 | 本项目怎么用 | 决策 |
|---|---|---|---|---|
| **主力净流入** | 当日大单资金净额（亿元） | 判断「大钱」方向 | **必须先做规模校准**（占成交额 <3% 视为噪音）；再做背离判断：价跌钱进=吸筹、价涨钱出=派发 | ✅ |
| **开盘/尾盘分时段** | 开盘 30 分、尾盘 30 分的净流入 | 机构行为的时间特征 | 尾盘流入视为护盘/建仓；开盘就大幅流出视为机构出逃 | ✅ |
| **日内形态** | 前半段 vs 后半段的资金方向 | 判断抛压是否衰竭 | 「前流出后回流」可能是短期底部；「前流入后转出」可能是诱多 | ✅ |
| **情绪温度** | 市场整体温度 0–100（含估值分、情绪分） | 市场级背景变量 | `>80` 过热降仓、`<20` 极冷关注反向机会；**只看变化方向，不看绝对值** | ✅ |
| 买卖压力 | 收盘价在当日区间位置的均值（0–1） | 无 L2 时的买盘强度代理 | `>0.6` 偏多、`<0.4` 偏空。当前仅展示在扫描表中 | ❌ |
| 流动性 | 20 日均成交额 | 过滤「买不到/卖不掉」 | **<2000 万美元直接剔除**，不进入扫描 | ✅ |

### 六、期权类（可选，`--options`）

| 指标 | 含义 | 作用 | 本项目怎么用 | 决策 |
|---|---|---|---|---|
| **PCR** | Put 成交量 / Call 成交量 | 期权市场的多空投票 | **极端值反向用**：>1.3 恐慌（看多）、<0.5 贪婪（看空）；中间值中性。结合 5 日涨跌判情境 | ✅ |
| put_share | Put 占总成交比例 | PCR 的另一种表达 | 辅助判断，`>0.5` 偏空 | ❌ |
| 行权价密度 | 现价 ±10% 内的行权价档数 | 市场布防密集度 | 档数密集区容易形成支撑/阻力；稀疏区价格易穿过 | ✅ |

### 七、仓位类（`kelly.py`）

| 指标 | 含义 | 作用 | 本项目怎么用 | 决策 |
|---|---|---|---|---|
| **凯利 f\*** | (bp−q)/b，数学最优下注比例 | 理论仓位上限 | 计算的起点，但**从不直接使用** | ✅ |
| **半凯利** | f\* × 0.5 | 因真实胜率不可知而打折 | 宁可少赚绝不爆仓。再叠加 0.85 的胜率折扣 | ✅ |
| **波动率系数** | 按 VIX 缩放的 0.3–1.0 系数 | 环境不稳时进一步压缩 | VIX 越高系数越小，因为「胜率估计更不可信」 | ✅ |
| **闸门乘数** | 情绪（0–5 档）× 流动性（4 档） | 宏观环境调节 | 范围 0.16–1.21，与战法仓位相乘得最终仓位 | ✅ |
| **单票上限** | 单只不超过总资金 20% | 防集中度 | 硬约束，凯利算出超 20% 也压回 20% | ✅ |

### 八、事件与估值类

| 指标 | 含义 | 作用 | 本项目怎么用 | 决策 |
|---|---|---|---|---|
| **消息衰减权重** | 0.5^(t/半衰期) × 跨夜0.6 × 跨周末0.7 | 量化「消息还剩多少效力」 | 财报 24h / 政策 48h / 新闻 6h。**权重 <0.3 视为已消化，不再降级评级** | ✅ |
| **红旗分级** | severe / moderate 两级 | 防假新闻误伤 | **severe 单条罚 2 级；moderate 需 ≥2 条才罚 1 级**（2026-12 修正：原逻辑轻证据重罚、重证据不罚）。英文匹配带词边界 | ✅ |
| PE / PB 分位 | 同业估值分位（0–100） | 判断贵贱 | **仅展示，不改评级**。原因：估值低不等于会涨 | ❌ |
| 拥挤度 | 换手率分位 + 波动突变 | 识别「人多的地方」 | 换手 >99 分位或波动突变 >2 倍 → 仓位减半 | ✅ |

---

### 九、短线类（2026-12 新增）

| 指标 | 含义 | 作用 | 本项目怎么用 | 决策 |
|---|---|---|---|---|
| **RSI(2)** | 2 日 RSI（Connors） | 超短周期超卖/超买 | `short_term.py` pullback setup：**<10 且收盘 > MA200 且当日跌幅 <8%** | ✅ |
| **ATR%** | ATR ÷ 收盘价 | 短线止损与「能不能做」 | >5% 高波动；>8% 减半仓或不做 | ✅ |
| **%B** | (价−布林下轨)/(上轨−下轨) | 相对布林位置 | <0 跌破下轨（pullback 第二触发条件） | ✅ |
| **VWAP 20 偏离** | 收盘相对 20 日成交额加权均价的偏离% | 短线过热/超跌 | 仅展示；>+8% 过热，<−8% 超跌 | ❌ |
| **跳空回补率** | 隔夜跳空后 3 日内回补前收的比例 | 追不追跳空 | `gap_stats()` 输出；如 0.95 → 追跳空吃亏概率大 | ✅ |
| StochRSI / MFI / CMF | 短线动能 / 量价资金流 | 辅助确认 | enrich 输出，仅展示 | ❌ |
| Supertrend / Keltner / OBV | ATR 跟踪线 / 通道 / 能量潮 | 备用 | `indicators.py` 提供函数，未进 setup | ❌ |
| 方差比 VR(5) | 5 日收益方差 / (5 × 1 日方差) | 趋势 vs 均值回归 | 只展示，不投票（日线均值 ~0.85，阈值需按标的校准） | ❌ |

---

### 一个诚实的说明

**指标不是越多越好**——2026-12 新增 10 个短线指标，但真正进入短线 setup 判定的只有
RSI(2)、ATR%、%B、VWAP 偏离、跳空回补率这 5 个，其余只作背景展示。

其余（MACD、RSI、put_share、买卖压力、PE/PB 分位）标了 ❌，原因各不相同：

| 指标 | 为什么不用 |
|---|---|
| RSI | 强趋势中会长期钝化，用它抄底/逃顶常被打脸 |
| MACD | 与 ADX+ER 信息重叠，加了只是冗余 |
| PE/PB 分位 | 便宜可以更便宜，估值不是择时工具 |
| put_share | 与 PCR 同源，重复 |
| 买卖压力 | 只是 K 线位置的变形，信息量低于资金流 |

**指标不是越多越好。每个加进来的指标都会增加噪声，也会稀释真正有效的信号。**

### 事件驱动日：换一套尺子（2026-12-23 新增）

**起因**：ANT 12-21 入纳指当天 9:30–10:30（ET）砸 −11.9%、收盘拉回 −4.2%（V 型）；
旧规则「收盘 <145 才入场」完全没触发。事件是「一次性重定价」，日线确认必然滞后。

| 项 | 普通行情 | 事件驱动 |
|---|---|---|
| 阈值 | 绝对价 | **结构位 / ±1×ATR / ±1σ**（`event_levels.py` 生成） |
| 三阈值 | — | **证伪 > 入场 ≥ 确认**（做空方向） |
| 入场 | 一次性 | **分层**：L1 进 1/3 → L2 加 1/3 → L3 加 1/3 |
| 确认 | 日线收盘 | **事件日 15m**（9:30–10:30 ET + 量比 ≥1.5） |
| 有效期 | T+3 | **T+2**；彩票仓 T+1 收盘前处理 |

```bash
python3 quant-signals/scripts/event_levels.py --symbol ANT.US --event-date 2026-12-21 --iv 0.839
# → L1 146.28 / L2 142.84 / L3 136.09 ｜ 证伪 155.99 ｜ 不追 142.84
```

> ⚠️ **验证状态（2026-12-23，同类事件四类样本）**：指数纳入「卖事实」**只在 NDX 成立**（n=37，T-1→T+5 超额 −2.97%），**S&P 500 不成立**（n=65，−0.25%，t=−0.29）→ 不能当普遍规律；财报日 n=170 无漂移（+0.36%）；四类样本事件日收上半 35–48% 均低于基线 51–53% → **V 型不成立**；跨事件稳健的只有「事前抢跑（pre5 +3~4%）」和「事件日盘中有坑（low −2~−3%，82–89% 低于前收）」。
> 所以：规则只修执行，不构成 alpha；仓位不变（事件仓 ≤1%，彩票仓 ≤0.5%）。
> 复现：`python3 quant-research/scripts/index_inclusion_study.py`、`sp500_inclusion_study.py`、`earnings_event_study.py`、`event_base_rate.py --watchlist all`

细则见 [`quant-workflow/references/event-driven-playbook.md`](quant-workflow/references/event-driven-playbook.md)；
报告校验：提到指数纳入/解禁时，必须有「分层」「15m/30m」「预期形态(V 型/跳空/单边/均值回归)」。

---

## 方法论：四步递进

<img src="docs/methodology.png" alt="方法论四步" width="100%">

> 矢量版：[`docs/methodology.svg`](docs/methodology.svg)　可编辑源：[`docs/methodology.drawio`](docs/methodology.drawio)

完整内容见 `quant-workflow/references/analysis-framework.md` 与 `workflow-sop.md`。

### ① 矛盾分析法：定方向

**核心问题**：这么多因素里，哪一个决定方向？

四步框架：

| 步骤 | 做什么 | 判定标准 |
|---|---|---|
| **穷举矛盾** | 8 个维度扫一遍（需求/供给/价格/政策/竞争/财务/治理/估值） | 防遗漏 |
| **判主要矛盾** | 三条同时满足：影响≥12月 + 改变方向 + 能传导其他矛盾 | 否则是次要矛盾 |
| **找主要方面** | 看边际变化，不看绝对水平 | 多方还是空方占优 |
| **列转化信号** | 什么事件让主次易位 | 这是反转的根源 |

**案例：英伟达（2026-12）**

> 主要矛盾是「AI 算力需求的真实性与持续性」。治理危机本是次要矛盾，但它导致 CEO 辞职 + **10-Q 延期 → 触发退市风险**，于是短暂跃升为主要矛盾。
>
> 12-09 零重述后，主次回归。
>
> **启示：次要矛盾可能通过"触发硬约束"实现跃迁。**

### ② 信号解读：验方向

**核心原则：背离才是信息，同向只是确认。**

> 资金面的完整策略（规模校准 → 排除伪聪明钱 → 背离判断 → 持续性 → 日内形态）
> 见 `analysis-framework.md` 的「聪明钱分析框架」。**这些是自然语言策略，不是代码。**

| 价格 | 资金流 | 含义 | 可靠性 |
|---|---|---|---|
| 跌 | 流入 | 吸筹 | 高（底部特征） |
| 涨 | 流出 | 派发 | 高（顶部特征） |
| 跌 | 流出 | 下跌确认 | 中（无 alpha） |

**PCR 的三种解读范式**（不能混用）：

- 极端值（>1.3 / <0.5）→ 反向指标
- 中间值 + 明确趋势 → 顺势
- 0.7–1.0 → 中性，不给方向

**消息时效**：

| 类型 | 半衰期 | 18 小时后权重 |
|---|---|---|
| 财报 | 24h | 0.25 |
| 政策 | 48h | 0.32 |
| 新闻 | 6h | 0.05（基本失效） |

### ③ 工作流 SOP：定执行

**组合层（五段式）**：

```
选股 → 评估 → 定仓位 → 风控 → 复盘
```

**技术层（六步）**：

```
取数 → 判市况 → 选战法 → 出信号 → 风控执行 → 复盘
```

**冲突优先级**：

```
结构 > 事件否决 > 闸门乘数
```

- `regime = CRISIS` → 闸门再宽松也不做多
- 事件标 🚫 → 直接不买
- 拥挤度高 → 仓位减半，但不一定不买

### ④ 证据台账：定边界

规则不是「谁说了算」，而是**有状态**的——每条规则登记在
[`quant-workflow/references/evidence-registry.md`](quant-workflow/references/evidence-registry.md)：

| 状态 | 含义 | 权限 |
|---|---|---|
| ✅ 稳健 | 跨样本、跨年一致，扣成本后仍成立 | 可作开仓依据 |
| ⚠️ 初步 | 单一指数 / 单一 regime / 事后切片 | 只作执行纪律（仓位 ≤1%） |
| ❓ 假设 | 样本 <10 或仅机制推理 | 只观察、不交易 |
| ❌ 否定 | 多类样本均不成立 | 禁止再引用，经验库存档 |

- 写完结论要问：**n 是多少？跨样本 / 跨年还成立吗？** 不成立就降级（否定自己也是产出）
- 新规则上线：先写 `quant-research/scripts/*_study.py` 跑样本 → 登记台账 → 再决定能不能用

---

## 短线操作（1–5 日）

**短线和波段用同一套方法论，但换了尺子**：止损 1.5×ATR、时间止损 3–5 个交易日、
不被「趋势向下」一票否决（只否决 CRISIS），仓位预算更小。

```bash
python3 quant-workflow/scripts/short_scan.py --watchlist ai_semis   # 形态命中 + 止损/1R/2R
python3 quant-workflow/scripts/short_scan.py --symbols NVDA.US --backtest  # 4 年命中统计
```

两个 setup（`quant-signals/scripts/strategies/short_term.py`）：

| Setup | 条件 | 止损 | 时间止损 |
|---|---|---|---|
| **pullback** 超跌反弹 | 收盘>MA200 且 RSI(2)<10 或 破布林下轨 且 当日跌幅<8% | 收盘−1.5ATR，目标 1R/2R | 3 个交易日 |
| **breakout** 突破延续 | 收盘>前 20 日高 且 量比≥1.2 且 ADX≥18 且 >MA20 | 收盘−1.5ATR，目标 1R/2R | 5 个交易日 |

买卖判断仍交给模型，按 `quant-workflow/references/event-driven-playbook.md（附录：短线操作手册）` 写
**短线决策卡**（`validate_report.py card.md --profile card` 校验）。
`short_scan.py --backtest` 是这套短线的「诚实度测试」（近 500 日样本）：NVDA/AVGO/AMD 的
pullback 5 日胜率 59–61%，而它们的 breakout 只有 17–26%；MU/INTC 反而 breakout 更好（55–60%）。
**同一个形态在不同标的上结论不同，别把某一组的统计当定律**（n<20 仅作观察）。

## 业界 AI 股票分析怎么做的

调研了 TradingAgents / AI Hedge Fund / FinMem / FinAgent / ContestTrade / RD-Agent+Qlib /
FactorMiner / AlphaChain 的设计，取舍记录见 [`docs/industry-practice.md`](docs/industry-practice.md)。

一句话总结：**我们借的是「闭环与约束」（决策日志对账、分层输出、事件闸门、指标+因子），
不是「更多 Agent」**——多空辩论由强制模板 + 校验器承担，成本更低。

---

## 快速开始

### 前置工具

| 依赖 | 版本 | 必需 | 说明 |
|---|---|---|---|
| **Python** | 3.10+ | ✅ | 用到 `X \| None` 类型语法 |
| **pandas** | ≥1.5 | ✅ | 所有指标计算 |
| **numpy** | ≥1.23 | ✅ | 数值运算 |
| **Longbridge CLI** | ≥0.32 | ✅ | 唯一数据源 |
| **Longbridge 账户** | 已订阅行情 | ✅ | 美股 LV1 / 港股 LV1 |
| OPRA 期权权限 | — | ❌ 可选 | 用于 IV / OI / MaxPain（没订可用 `yf_options.py` 的延迟估算） |
| **yfinance** | ≥0.2 | ❌ 可选 | `yf_options.py`：期权链 ATM IV / OI / MaxPain / GEX 估算 |
| **pyarrow** | ≥14 | ❌ 可选 | 读 parquet（如 marketparquet 归档） |
| **SEC_USER_AGENT** | 真实邮箱 | ❌ 可选 | `sec_client.py` 的 User-Agent（环境变量或 `~/.workbuddy/sec_user_agent`） |
| **金十 MCP** | token | ❌ 可选 | WorkBuddy 自定义 MCP `jin10`：财经日历 / 7x24 快讯（`jin10_client.py` 读 `~/.workbuddy/mcp.json`） |
| **Finnhub MCP** | 免费 API key + **Node ≥24** | ❌ 可选 | WorkBuddy 自定义 MCP `finnhub`：分析师预期 / 内部人 / 财报 surprise / 估值同业 |
| **Node.js** | ≥24 | ❌ 可选 | **仅** Finnhub MCP 需要（包依赖 `(?-i:...)` 正则，Node 22 起不来） |

**不需要**：TA-Lib、数据库、Jinja2。必需依赖只有标准库 + pandas/numpy + Longbridge CLI；其余（yfinance 期权 / CBOE · 财政部 / SEC / 金十 / Finnhub）都是可选的补充源。**工具装法、MCP 配置模板与排障 → [`docs/tools-setup.md`](docs/tools-setup.md)**。

### 安装

```bash
# 1. 克隆
git clone https://github.com/lucky-ethan/quant-trading.git
cd quant-trading

# 2. Python 依赖
pip install -r quant-workflow/requirements.txt

# 3. Longbridge CLI（macOS）
brew install --cask longbridge/tap/longbridge-terminal
# Windows: https://open.longbridge.cn/docs/cli

# 4. 登录（关键一步）
longbridge auth login

# 5. 自检
python3 quant-workflow/scripts/doctor.py
```

`doctor.py` 会检查 8 类必需项 + 1 类可选项（MCP 补充源：金十 / Finnhub 是否已配置，**只报状态不打印密钥**）。

**每一项失败都会给出可直接执行的修复命令。**

可选补充源（金十 / Finnhub MCP、yfinance、SEC UA）的安装与配置见 **[`docs/tools-setup.md`](docs/tools-setup.md)**。

### 首次运行

```bash
# 测试（无需 Longbridge / 网络：只装 pandas + numpy 就能跑）
bash scripts/ci.sh                                  # 编译 + 两套测试 + 校验示例报告
cd quant-workflow/tests && python3 test_all.py      # 只跑主测试（445 条）

# 个股扫描
cd ../scripts && python3 scan.py --symbols NVDA.US --market US

# 完整日报
python3 run_daily.py --universe core
```

### 安装到 AI 工具

```bash
# 技能目录（Claude Code / WorkBuddy / Cursor 等）
ln -s $(pwd)/quant-core      ~/.workbuddy/skills/quant-core
ln -s $(pwd)/quant-signals   ~/.workbuddy/skills/quant-signals
ln -s $(pwd)/quant-portfolio ~/.workbuddy/skills/quant-portfolio
ln -s $(pwd)/quant-research  ~/.workbuddy/skills/quant-research
ln -s $(pwd)/quant-workflow  ~/.workbuddy/skills/quant-workflow
ln -s $(pwd)/quant-history   ~/.workbuddy/skills/quant-history
```

然后对 AI 说「分析一下 NVDA」即可。

---

## 噪音识别

> **看起来像信号的东西，90% 是噪音。**
> 真正的能力不是找到信号，是排除掉那些假的。

噪音出现在三个层面，会叠加：

| 层 | 是什么 | 典型表现 |
|---|---|---|
| **数据层** | 数据本身是错的 | 截断、插针、零成交量、未复权、陈旧 |
| **信号层** | 数据对但信号是假的 | 假突破、一日游、低流动性异动 |
| **统计层** | 统计方法本身有偏 | 样本不足、多重比较、伪相关、状态混合 |

### 三层里最危险的是统计层

**多重比较**：试了 50 个信号，按 5% 显著性，平均会有 2–3 个"显著"但纯属噪音的结果。

> 这不是发现规律，是挑了 50 次里最好的那次。**量化研究最常见的自欺。**

### 检测命令

```bash
python3 quant-history/scripts/noise_check.py --symbol NVDA.US
python3 quant-history/scripts/noise_check.py --group ai_semis
```

检测十项，输出三级：`干净` / `可用（有警告）` / `不可信`。

**实测示例**：

```
⚠️ NVDA.US  可用（有警告）
   ⚠️ 异常跳空 1 次（>3 ATR），最近：2026-11-23
   ⚠️ 单日异常波动 1 次（>5σ）——检查是否为事件驱动
✅ MU.US    干净
```

完整清单与处理原则见 `quant-history/references/noise-detection.md`。

---

## 历史借鉴与自我进化

**单次分析告诉你「现在是什么」，历史库告诉你「上次怎么想的、对没对」。**

### 核心循环

```
分析 → 存快照 → 过一段对比 → 提炼经验 → 改进下次分析
        ↑                                    ↓
        └────────────────────────────────────┘
```

### 决策日志与事后对账（`journal.py`，2026-12 新增）

借鉴 TradingAgents 的 reflection memory 与 AlphaChain 的决策跟踪：**判断时写下方向/周期/入场/止损/证伪，
到期用真实行情对账**（收益、相对 SPY 超额、是否先触止损），`stats` 按 setup 汇总胜率。

```bash
python3 quant-history/scripts/journal.py add --symbol NVDA.US --direction long \
    --setup pullback --horizon 3 --entry 141.22 --stop 127.07 --target 155.37 \
    --thesis "RSI2 超卖" --invalidation "收盘跌破 130.4"
python3 quant-history/scripts/journal.py review    # 到期自动对账
python3 quant-history/scripts/journal.py stats     # 按 setup 胜率
```

### 历史相似性：信号出现后发生了什么

**这是「历史惊人的相似」的可计算版本**——把"相似"定义成可量化条件，
统计历史上出现时后来涨跌多少。

```bash
# 单标的
python3 quant-history/scripts/analogy.py --symbol NVDA.US --signal oversold_in_downtrend

# 多标的合并（单标的样本往往不够）
python3 quant-history/scripts/analogy.py --group ai_semis --signal breakout_with_volume
```

真实输出（半导体 5 只合并，放量突破信号）：

| 窗口 | 样本 | 胜率 | 平均 | 中位 |
|---|---|---|---|---|
| 5日 | 16 | 62% | +0.8% | +2.1% |
| 20日 | 16 | 56% | +4.1% | +1.3% |
| 60日 | 15 | 47% | +10.8% | **−4.4%** |

**怎么读**：60 日平均 +10.8% 但中位 −4.4%，说明分布右偏——
多数小亏、少数大赚。这个信号不适合"每次都买"，适合"小仓位多次试"。

**三个关键处理**（否则结论失真）：
1. 按**事件**统计，不按日计数（连续 12 天命中只是 1 次事件）
2. 跨标的**按日期去重**（全板块同时命中是 1 次宏观事件）
3. 样本 <10 **不给结论**（1 次样本的"胜率 100%"毫无意义）

> ⚠️ 必读 `quant-history/references/analogy-method.md` 的五个陷阱。
> **这是概率统计，不是投资建议。**

### 三个命令

```bash
# 存快照（note 必写，否则三天后不知道为什么存）
python3 quant-history/scripts/snapshot.py --note "NVDA 判断不能买，等 MA20"

# 对比最近两次，找显著变化
python3 quant-history/scripts/compare.py --save

# 沉淀一条可证伪的经验
python3 quant-history/scripts/lesson.py add "存储周期见顶特征" \
  --claim "250日涨幅>150%且60日跌幅>15%，大概率是周期顶" \
  --evidence "MU 2026-12: 250日+214%, 60日-22.6%" \
  --scope "存储/半导体周期股" \
  --invalid "若突破250日高点，则周期继续"
```

### 数据存放

```
~/work/AI量化/历史借鉴/
├── snapshots/       每次特征快照（JSON + MD，可对比）
├── lessons/         经验条目（含验证状态 hit/miss）
├── strategy-runs/   策略版本记录（预留）
└── comparisons/     对比报告存档
```

### 两个用途

**① 策略升级的数据依据**

```
改之前 → snapshot --note "v1 基线"
改之后 → snapshot --note "v2 上线"
       → compare 两份，看判定有没有变好
```

**② Agent 自我进化**

```
分析前 → lesson search 相关关键词 → 读已验证的经验
分析后 → 发现新规律 → lesson add
       → 原经验被证伪 → lesson verify <id> --result miss
```

**关键**：经验必须可证伪。`"注意风险"` 这种永远正确的话没有信息量，
要写成 `"年化波动>70%时单票不超5%"`。

详见 `quant-history/SKILL.md` 与 `references/evolution-guide.md`。

---

## 退出策略

**买入只需要一个理由，卖出要对抗三种情绪。**这是最容易被跳过、也最决定长期结果的部分。

项目提供三种退出机制：

| 机制 | 触发 | 保护什么 |
|---|---|---|
| **止损** | 跌破 2ATR 或结构位 | 本金 |
| **止盈** | 移动止损跟随，不设固定目标 | 利润 |
| **时间止损** | 持有 N 日未达 1R | 机会成本 |

**核心做法是移动止损，而不是固定目标位**：

```
初始    ：止损 = 入场 − 2ATR
涨 1ATR ：止损移至 入场价（保本）
涨 2ATR ：止损移至 入场 + 1ATR（锁定 1ATR）
之后    ：止损 = 最高价 − 2ATR（持续跟随）
```

不预测顶部，让市场决定。配合分批退出（1/3 于 1R、1/3 于 2R、剩余跟随），
不用纠结卖在最高点。

完整方法论见 `quant-workflow/references/exit-strategy.md`。

---

## 示例报告

一份完整的个股分析长这样：

📄 **[`examples/nvda-report-20261213.md`](examples/nvda-report-20261213.md)**

📄 **[`examples/ant-report-20261220.md`](examples/ant-report-20261220.md)** —— 新版示例：含「重大新闻核对」章节、`news_audit.py` 输出与 12-24 145 Put 专项评估（校验 28/28 项）。

它展示了 `output-template.md` 要求的全部八个部分：

| 部分 | 作用 |
|---|---|
| 结论 | 一句话方向，禁止骑墙 |
| 看多 / 看空 | 各 ≥3 条，每条带数据 |
| 裁决 | 哪方占优，权衡依据 |
| 关键数据 | 六维数据汇总（供核对，非主体） |
| 风险点 | 带具体数字，可监控 |
| 操作建议 | 方向 / 入场 / 止损 / 仓位 |
| 证伪条件 | 可量测的失效阈值 |
| 判断有效期 | 3 日 / 1 周 / 到下次财报 |

该报告同时是 `validate_report.py` 的验收基线，得分 **100/100（17/17 项）**。

> ⚠️ **示例仅供方法论参考，不构成投资建议。**所有数据为公开市场信息，
> 结论具有时效性，请勿据此交易。

---

## 怎么用：五个场景

命令列表不等于会用。下面按"你想做什么"组织。

### 场景 1：这只股票现在能不能买

```bash
python3 quant-workflow/scripts/scan.py --symbols NVDA.US --market US
```

**真实输出**：

```
[市况] TREND_DOWN (置信度 0.98) | ADX=29.5，Hurst=0.63，-DI=37.1 → 趋势向下
[大盘] ✅ 主基准与辅助指数同向（TREND_DOWN）
[路由] 趋势向下：空仓或做空，禁止抄底
[情绪] US 温度 37，10日+2 | Neutral & gradually rising

 symbol   close  chg_pct  adx  rsi14   ma20   ma50 strategy action        grade  flow_net_yi
NVDA.US  127.53     1.56 44.3   32.6 145.56 184.58   turtle 空仓/不追多      D        -7.12
```

**怎么读**（按顺序）：

| 顺序 | 看什么 | 本例含义 |
|---|---|---|
| 1 | **市况** | TREND_DOWN 0.98 → 系统性禁令，个股再好也不做多 |
| 2 | **大盘交叉验证** | SPY 与 QQQ 同向 → 不是结构性分化，是真跌 |
| 3 | **评级** | D → 结论已定，后面的数据只是佐证 |
| 4 | 资金流 | −7.12 亿 → 大钱在走 |

**关键**：评级是 D，就不需要再分析细节了。**市况先行，个股服从市况。**

### 场景 2：能买的话，买多少

```bash
python3 quant-portfolio/scripts/kelly.py \
  --win-rate 0.55 --payoff 2.0 --equity 5000 \
  --price 127.53 --vix 21.7 --gate 0.68 --max-pct 0.2
```

**真实输出**：

```
胜率 55.0% → 打折后 46.8% × 赔率 2.00
凯利理论仓位    20.13%　优势强度：强（需 n≥30 且样本外仍有效，否则按中等处理）
50% 折扣后      10.06%
波动率系数       0.75  (VIX=21.7)
闸门乘数         0.68
→ 建议仓位       5.13%　≈ 257 美元
→ 建议股数     2 股 @ 127.53
判断：标准仓位

乘数链：
  1. 凯利理论       20.13%
  2. × 半凯利 0.50    10.06%　(去掉 10.07pp)
  3. × 波动 0.75       7.54%　(去掉 2.52pp)
  4. × 闸门 0.68       5.13%　(去掉 2.42pp)
```

**判定分两把尺子**（2026-12-29 按半凯利口径重定）：**优势强度**看理论 f*（<10% 弱 / 10–20% 中等 / 20–30% 强 / ≥30% 可疑——过拟合只在 edge 上谈）；
**执行仓位**看最终仓位（<2% 试探 / 2–7% 标准 / 7–15% 偏重 / ≥15% 或顶到上限=重仓），`max_pct` 默认 20%。旧阈值 5/15/25 是对全凯利拍的，半凯利后公平优势只剩 ~5%，已废弃。

**怎么读**：

- **从 20% 砍到 5%** 不是因为胆小，是因为四层折扣各自有理由
- 半凯利（×0.5）：你不知道真实胜率，所以打个对折
- 波动率（×0.75）：VIX 21.7 属于偏高，胜率估计更不可信
- 闸门（×0.68）：情绪 + 流动性双紧

**关键**：**凯利给出的是上限，不是目标。** 5.13% 意味着"最多买这么多"，不是"应该买这么多"。

### 场景 3：我已经持有了，要不要继续拿

```bash
python3 quant-portfolio/scripts/portfolio.py
```

**真实输出**：

```
# 组合体检 · 2026-12-13

| 项目 | 数值 |
|---|---|
| 组合净值 | 13,008.06 |
| 浮动盈亏 | -2,903.94（-18.25%） |
| 组合 beta | 2.8 |
| 当前回撤 | -8.13% |
| **全部止损风险** | **15.79%** |

| 代码 | 股数 | 成本 | 现价 | 浮盈亏 | 权重% | beta | 2ATR止损 | 止损风险% |
|---|---|---|---|---|---|---|---|---|
| NVDA.US | 102 | 156.0 | 127.53 | -2,903.94 | 100.0 | 2.8 | 107.39 | 15.79 |
```

**怎么读**（三个致命信号）：

1. **权重 100%** → 单票满仓，违反"单票不超 20%"
2. **beta 2.8** → 大盘跌 1%，这个组合跌 2.8%
3. **全部止损风险 15.79%** → 如果触发 2ATR 止损，一次亏掉总资金的 15.79%

**关键**：**"全部止损风险"是最该看的数字。** 单笔风险原则是 ≤1%，这里是 15.79%，超了 15 倍。

问题不在"NVDA 会不会涨"，在**仓位结构本身已经错了**。

### 场景 4：我这个策略靠谱吗

```bash
python3 quant-research/scripts/backtest.py --symbol QQQ.US --years 5 --capital 10000
```

**真实输出**（节选）：

```json
{
  "trades": 1,
  "win_rate_pct": 100.0,
  "vs_buy_hold": {
    "strategy_return_pct": 14.09,
    "benchmark_return_pct": 137.36,
    "excess_return_pct": -123.27,
    "verdict": "跑输基准"
  }
}
```

**怎么读**（这是反面教材）：

- **`trades: 1`** → 5 年只交易 1 次，**`win_rate: 100%` 毫无统计意义**
- **跑输基准 123 个百分点** → 趋势策略在 5 年单边牛市里反复踏空
- `verdict: "跑输基准"`

**关键**：**先看 trades 数量，再看胜率。** 交易少于 30 笔，胜率、盈亏比、夏普全是噪音。

正确的问法是：「这个策略在什么市况下有效、什么市况下失效」，而不是「它能不能赚钱」。

### 场景 5：让 AI 帮你做

装好 skill 后，直接说：

```
分析一下 NVDA 现在能不能买
```

AI 会：
1. 调 `scan.py` 拿五维数据
2. 按 `analysis-framework.md` 做矛盾分析
3. 给可证伪的结论 + 失效条件

更具体的问法：

| 你的问题 | AI 会怎么做 |
|---|---|
| 「NVDA 该止损吗」 | 跑 portfolio 看止损位与风险敞口 |
| 「帮我验证海龟策略在 SPY 上」 | 跑 backtest + walkforward |
| 「现在适合网格吗」 | 判市况 → RANGE 才允许网格 |
| 「我持仓集中度有问题吗」 | 跑 portfolio 体检，看权重与 beta |

**AI 不会替你决定**——它给数据、给判断、给失效条件，最后一步是你按的。

---

## 接入你的 AI 工具

装好之后，你不是在"用命令行"，而是在"跟一个懂量化的助手对话"。

### 支持哪些工具

| 工具 | 支持 | 读取路径 |
|---|---|---|
| **Claude Code** | ✅ | `~/.claude/skills/` |
| **WorkBuddy** | ✅ | `~/.workbuddy/skills/` |
| **Cursor** | ✅ | 项目 `.cursor/` 或全局 skills |
| **Codex CLI** | ✅ | 遵循 Agent Skills 标准 |
| ChatGPT / 网页版 | ❌ | 无法访问本地文件 |

**原理**：本项目遵循 [Agent Skills 标准](https://docs.claude.com/en/docs/claude-code/skills)——每个 skill 是一个带 `SKILL.md` 的目录，AI 读到 `description` 就知道什么时候该调用它。

### 安装

**方式一：软链接（推荐）**

改代码即时生效，不用重装：

```bash
git clone https://github.com/lucky-ethan/quant-trading.git ~/quant-trading
cd ~/quant-trading

# WorkBuddy
for s in core signals portfolio research workflow history; do
  ln -sfn ~/quant-trading/quant-$s ~/.workbuddy/skills/quant-$s
done

# Claude Code
for s in core signals portfolio research workflow history; do
  ln -sfn ~/quant-trading/quant-$s ~/.claude/skills/quant-$s
done
```

**方式二：只装部分**

只要仓位管理？只链接两个：

```bash
ln -sfn ~/quant-trading/quant-core      ~/.workbuddy/skills/quant-core
ln -sfn ~/quant-trading/quant-portfolio ~/.workbuddy/skills/quant-portfolio
```

**方式三：直接放进项目**

```bash
cp -r quant-core quant-signals ~/your-project/.claude/skills/
```

### 验证是否生效

重启 AI 工具，然后问一句：

```
你能看到 quant 相关的技能吗？
```

或者直接问业务问题：

```
看看 NVDA 现在什么状态
```

**如果回答里出现 `TREND_DOWN`、`ADX`、评级 `A/B/C/D` 这类词，说明 skill 已被加载并调用了。**

没生效？检查三点：

1. `~/.workbuddy/skills/quant-core/SKILL.md` 是否存在
2. Python 依赖是否装了（`pip install -r quant-workflow/requirements.txt`）
3. `longbridge auth login` 是否已登录

### 交互示例

#### 例 1：简单查询（AI 会调用 scan.py）

```
你：看看 NVDA 现在什么状态

AI：（调用 scan.py）
    市况 TREND_DOWN，置信度 0.98——SPY 与 QQQ 同向确认，不是结构性分化。
    NVDA 评级 D：ADX 44.3 显示强下跌趋势，价格 127.53 远低于 MA20（145.56）
    和 MA50（184.58）。
    资金流当日净流出 7.12 亿，全天持续流出，无接盘迹象。

    结论：趋势向下，禁止新开多单。这不是"NVDA 不好"，是市况不允许做多。
```

#### 例 2：需要判断（AI 会做矛盾分析）

```
你：NVDA 跌了这么多，能抄底吗

AI：先说结论：不能。理由分三层。

    ① 市况层面：TREND_DOWN 置信度 0.98，系统层面禁止做多。
    ② 结构层面：价格在所有均线下方，ADX 44.3 说明下跌趋势强劲，
       不是震荡中的回调。
    ③ 资金层面：净流出 7.12 亿，开盘 30 分钟就流出 2.14 亿——
       机构在开盘就砸，不是尾盘调仓。

    "跌了很多"是估值判断，不是结构信号。这两件事经常被混淆。
    反转需要看到：价格站上 MA20、资金流连续 3 日转正。
```

#### 例 3：给持仓（AI 会调用 portfolio.py）

```
你：我 NVDA 成本 156，现在要不要止损

AI：（调用 portfolio.py）
    你的处境：
    - 浮亏 −18.25%（成本 156，现价 127.53）
    - 仓位权重 100%（单票满仓）
    - beta 2.8（大盘跌 1%，你跌 2.8%）
    - 全部止损风险 15.79%（触发 2ATR 止损会亏掉总资金 15.79%）

    问题不在"要不要止损"，在仓位结构本身已经错了：
    单票 100% + beta 2.8，意味着你没有任何缓冲。

    三个选择，按风险排序：
    1. 立即减半 —— 把风险敞口从 15.79% 降到 7.9%
    2. 按 2ATR 止损 107.39 挂条件单 —— 再跌 15.8% 就走
    3. 继续持有并等反转信号 —— 需要接受再跌 15% 的可能

    我的倾向是 1：不是判断 NVDA 会跌，是你的仓位让你没有犯错空间。
```

#### 例 4：验证想法（AI 会调用 backtest）

```
你：海龟策略在 QQQ 上靠不靠谱

AI：（调用 backtest.py --symbol QQQ.US --years 5）
    结论：不可靠，但不是因为亏钱。

    - 5 年只有 1 笔交易，胜率 100% —— 这个数字没有任何统计意义
    - 策略收益 14.09% vs 买入持有 137.36%，跑输 123 个百分点
    - 回撤控制好（−3.67% vs −22.77%），但代价是错过了整轮牛市

    海龟策略的问题不是"不赚钱"，是"在单边牛市里几乎不交易"。
    它的适用场景是震荡转趋势的拐点，不是一路向上。

    样本只有 1 笔，任何结论都不可靠。至少要 30 笔，或换更长周期/更多标的。
```

### 怎么问更好

| ❌ 不好的问法 | ✅ 更好的问法 | 为什么 |
|---|---|---|
| 「分析一下 NVDA」 | 「NVDA 现在能不能买，为什么」 | 前者 AI 会给一大堆数据，后者逼它下判断 |
| 「这个策略好不好」 | 「这个策略在什么市况下有效」 | 没有绝对好的策略，只有适配的策略 |
| 「我该买多少」 | 「我 5000 本金，能承受 20% 回撤，该买多少」 | 仓位需要前提，AI 不会瞎猜 |
| 「帮我看看持仓」 | 「我持仓集中度有问题吗」 | 具体问题才能得到具体答案 |

**三条原则**：

1. **给前提**——资金量、风险承受度、投资期限。没前提的仓位建议都是耍流氓
2. **要结论**——要求"一句话结论 + 可证伪条件"，不接受"综合来看需要关注"
3. **追问失效**——「什么情况下你这个判断会错」，这是检验 AI 是否真的想清楚的方法

---

## 核心亮点

### 1. 市况优先：先决定用哪把锤子

```
VIX > 30              → CRISIS      空仓，停止一切买入
ADX≥25 且 +DI>−DI     → TREND_UP    海龟/动量（ADX≥25 给 3 票；20–25 给 2 票）
ADX≥25 且 −DI>+DI     → TREND_DOWN  只做空或空仓（短线按 short_route 半仓）
ADX<18 且 ER<0.20     → RANGE       网格/布林带
其余                  → NEUTRAL     半仓等确认
```

**并且做双指数交叉验证**：SPY 与 QQQ 同向时上调置信度，分歧时标注"结构分化"。

### 2. 半凯利仓位：宁可少赚，绝不爆仓

```
本金 × 凯利比例 × 半凯利0.5 × 波动率系数 × 闸门乘数 = 实际仓位
```

**真实算例**：

```
胜率55% → 打折46.8%，赔率2.0
凯利20.13% → 半凯利10.06% → 波动7.55% → 闸门5.13%
5000美元 × 5.13% = 257美元 ≈ 1股
```

**结果看着极端，但诚实地反映了：多重利空叠加时，正确仓位接近"不做"。**

### 3. 矛盾分析法：强制收敛成判断

不列"利好 5 条 / 利空 5 条"，而是回答：主要矛盾是什么、哪方占优、什么信号会让主次易位。

**结论必须可证伪**：

> 只要需求不连续两季失速，13.7 倍 PE 就是低估的；一旦租赁价连跌 3 月 + 资本开支下修，判断失效。

### 4. 消息时效衰减：隔夜会消化

昨天的利空，今天开盘权重只有 **0.05**——它已经不在定价里了。

**不用旧消息压今天的评级**，这是很多分析工具的常见错误。

### 5. 脚本不做判断

`options.py` 只返回 `{"pcr": 0.641, "reference": "1.0均衡，>1.3恐慌"}`，不返回"看空"。

**判断留给模型，模型升级时判断力自动提升。**

### 6. 数据质量校验

截断检测、覆盖率门槛、fail-open 分级——**宁可不出结论，不出错误结论**。

### 7. 可独立裁剪

六个 skill 职责单一，`portfolio` 不依赖 `signals`。

只要仓位管理？拿走 `core + portfolio`。只要回测？拿走 `core + signals + research`。

---

## 诚实的地方

### 这个项目不做什么

| 不做 | 为什么 |
|---|---|
| ❌ 自动下单 | AI 决策链太长，任何一环出错都是真金白银损失 |
| ❌ 预测股价 | 只判断"当前状态 + 概率优势"，不预测点位 |
| ❌ 提供"必涨"信号 | 所有信号都有失效条件 |
| ❌ 替代你的判断 | 它是决策辅助，不是决策者 |

### 已知局限

| 局限 | 现状 | 影响 |
|---|---|---|
| 期权 IV / OI 非实时 | 无 OPRA；用 `yf_options.py`（Yahoo 延迟 15 分钟） | GEX / MaxPain / OI 墙只能当结构估算，实盘定价仍缺 |
| K 线指定日期范围 | 报 `301607` | 只能用 `--count` 取最近 N 根 |
| 无基本面深度 | 只有同业 PE/PB 分位 | 不适合长期价值投资 |
| 港股逐笔/经纪商 | 需更高权限 | 盘口分析受限 |
| 单标的回测 | 样本易不足 | 短期回测结论不可靠（建议 ≥5 年） |

> 📒 **规则状态总账**：[`quant-workflow/references/evidence-registry.md`](quant-workflow/references/evidence-registry.md) —— 每条规则带状态（✅稳健 / ⚠️初步 / ❓假设 / ❌否定）与仓位权限；写计划前先查，❌ 不得引用。

### 实测结论：什么真的有用（2026-12-20）

用**同一把尺子**（信号次日开盘、双边 2×10bp + 0.10×ATR 滑点、独立事件去重、分标的/分年看稳定性）
把短线和波段都测了一遍，结论不好看但值得写下来：

| 检验 | 样本 | 结果 | 判定 |
|---|---|---|---|
| 短线 pullback（RSI2<10 + >MA200） | 309 笔 | 胜率 45.3%，均值 −0.08% | ❌ 未过门槛 |
| 短线 breakout（20 日高 + 放量 + ADX） | 199 笔 | 胜率 43.7%，均值 +0.02% | ❌ 未过门槛 |
| 短线 gap（跳空回补/延续） | 6843 次 | 3 日回补率 65–71%，次日均值 +0.2% | ❌ 无稳定优势 |
| PEAD（财报 beat，全局） | 114 次 | 5 日超额 +0.55%，胜率 51.8% | ❌ 未过门槛 |
| 海龟（波段） | 136 笔 | 期望 +4.42%/笔，PF 2.13，但 4 年复利均值 +64% vs 持有 +477.8% | ⚠️ 正期望，跑输持有 |
| 动量轮动（板块 ETF 池） | 49 笔 | 年化 8.79%，Sharpe 0.85，区间 39.9% vs 等权买持 74.7% | ❌ 无 alpha |
| 动量轮动（core 池） | 53 笔 | 年化 15.61%，区间 78.2% vs 等权买持 294.9% | ❌ 无 alpha |
| 动量轮动（defensive 池） | 19 笔 | 年化 11.53%，区间 54.4% vs 等权 39.2%（n<30 只看方向） | ⚠️ 样本不足 |
| 动量轮动（挑过的 watchlist） | 49 笔 | 年化 24.19%，仍跑输等权持有 459.2% | ⚠️ 选择偏差 + beta |

- 唯一活着的候选：**mega_tech 财报 beat 的 5 日超额 +1.61%（n=64，胜率 59%）**——事后分组、未扣成本，只是假设，未接入。
- 动量轮动数字于 2026-12-30 重算（固定日历锚，核对过程见 `~/work/AI量化/策略研究/动量轮动相位核对-20261230.md`）：
  旧版 1.82% / 7.22%（及「参数扫描 18 组最高 5.84%」）是窗口起点滑动导致的**调仓相位漂移**
  （同池同参数下年化 1.9%–10.7%）；修复后窗口稳健性 7.04%–8.84%，结论仍是跑输等权买持 → ❌ 无 alpha。
- 所以：短线的 `pullback/breakout` 已在 `quant-workflow/config/short_edges.json` 里**关闭**（`enabled=false`），
  `short_daily.py` 不再产出可执行计划，只留观察清单。
- 复现命令：

```bash
python3 quant-research/scripts/short_edge_study.py --watchlist all
python3 quant-research/scripts/swing_edge_study.py --universe sector --no-turtle
```

**这个框架能提供的是纪律与风控**（止损、仓位、时间止损、证伪条件、复盘），**不是稳定 alpha**。
要做出 alpha，得换数据底座：去幸存者偏差的宽池（几千只、含退市）、行业中性、因子/基本面、分钟或期权数据——
当前 11 只日线撑不住。

### 数据源的诚实

> 2027-01-02 起主源有自动降级：Longbridge 失联 → 东财 / yfinance / 腾讯报价 / 本地日线缓存，报告头会标「⚠️ 数据源降级」；
> 备用源只有日线且非官方，**结论按日线口径读**（`QUANT_FALLBACK=0` 可关）。

- Longbridge 是**主**数据源（行情/K线/资金流/新闻），**没有多源 fallback**
- 免费补充源（yfinance 期权链 / CBOE / 财政部 / SEC EDGAR / 金十 MCP / Finnhub MCP）都各自有延迟、限流、口径边界（见 [`docs/data-sources.md`](docs/data-sources.md)），**不是实时报价**
- 期权数据在无 OPRA 权限时**只有估算**（`yf_options.py`），下单前仍以券商实际报价为准

---

## 图的编辑

所有架构图同时提供三种格式：

| 文件 | 用途 |
|---|---|
| `docs/*.png` | **README 直接引用**（2x 导出）——有些预览器（WebView / 文档预览）不认 SVG 的滤镜，PNG 最稳 |
| `docs/*.svg` | 矢量无损（浏览器 / GitHub / 幻灯片用这个） |
| `docs/*.drawio` | 用 [draw.io](https://app.diagrams.net) 打开可编辑 |

**样式**：卡片式设计（白底 + 左侧色条 + 线性图标 + 渐变 + 投影 + 层级标签），
连接线走正交路由并绕开节点，不用直穿。

**修改方式**：用 [draw.io](https://app.diagrams.net) 打开 `.drawio`，改完导出 SVG 覆盖同名文件即可。
drawio 版保留了渐变（gradientColor）与投影（shadow），打开即是完整样式。

**重新生成**：布局定义在 `scripts/gen_diagrams.py`，改完跑：

```bash
python3 scripts/gen_diagrams.py              # 全部重新生成（SVG + drawio）
python3 scripts/gen_diagrams.py --only data-flow   # 只改一张
python3 scripts/gen_diagrams.py --png        # 同时重导 docs/*.png（需本机 Chrome，缺了自动跳过）
```

脚本从同一份布局定义同时产出 SVG 与 drawio，保证两版永远一致；`--png` 用 Chrome headless 以 2x 导出 README 用的 PNG。

---

## 工程与 CI（2026-12-30 新增）

```bash
bash scripts/ci.sh        # 本地一条命令：编译 → workflow 测试 → history 测试 → 校验全部示例报告
```

- **离线、无 key**：依赖只有 pandas + numpy（不联网、不需要 Longbridge / MCP key；测试全部用假数据/本地 fixture），
  在全新 venv 里实测通过
- CI 配置：GitHub Actions [`.github/workflows/ci.yml`](.github/workflows/ci.yml)（push / PR 自动跑）；
  Gitee Go [`.workflow/ci.yml`](.workflow/ci.yml)（需在 Gitee 仓库页 DevOps → Gitee Go 手动开通一次）
- 两侧调用同一个 `scripts/ci.sh`，口径一致：
  ① `compileall` 全部脚本 ② `quant-workflow/tests`（445 条）③ `quant-history/tests`（31 条）
  ④ 3 份示例报告校验（ant 34/34、nvda 30/30、nvda 观点卡 31/31 → 全部 100/100）
- **本地 pre-push 钩子**：`git config core.hooksPath scripts/hooks`（一次即可）→ 每次 `git push` 前自动跑
  `scripts/ci.sh`（约 10 秒），红则阻止推送；临时跳过 `git push --no-verify`（不建议，远端 CI 一样会红）
- 规矩：新增功能必须带测试、示例报告必须过校验；**CI 红 = 不合入**

## 自定义

### 改标的池

`quant-workflow/config/universe.json`：

```json
{
  "core": ["SPY.US", "QQQ.US", "IWM.US"],
  "sector": ["XLK.US", "XLF.US"],
  "custom": ["NVDA.US", "AAPL.US"]
}
```

### 改闸门

```bash
python3 quant-signals/scripts/gates.py --set-sentiment 3 --set-liquidity TIGHT --note "NAAIM 94，流动性收紧"
```

情绪 0–5 档 → 仓位乘数 1.10/1.00/0.90/0.75/0.60/0.40
流动性 4 档 → 1.10/1.00/0.75/0.40

### 加战法

在 `quant-signals/strategies/` 下新增模块，实现 `signal(df) -> dict` 接口，注册到 `strategies/__init__.py`。

### 加数据源

实现 `DataProvider` 的 `quote()` / `kline()` / `news()`，注册到 `data_adapter.PROVIDERS`。

---

## 三条硬规则

1. **不确定就不做**——真实流程里，大部分时候答案是"不交易"
2. **仓位先于标的**——再好的股票，超 20% 单票也是错的
3. **止损不看理由**——到了就走

---

## 免责声明

本项目仅供学习研究，不构成任何投资建议。所有信号都可能失效，所有回测都不代表未来。股市有风险，投资需谨慎。

## License

MIT
