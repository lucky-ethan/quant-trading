<img src="docs/banner.svg" alt="quant" width="100%">

> **一个诚实的量化研究框架：先判断市况，再决定仓位，并且告诉你策略什么时候会失效。**

不是"AI 选股神器"。这个项目最想做的事，是帮你**避免犯大错**，而不是承诺收益。

[![Tests](https://img.shields.io/badge/tests-169%20passed-brightgreen)]()
[![Python](https://img.shields.io/badge/python-3.10%2B-blue)]()
[![License](https://img.shields.io/badge/license-MIT-green)]()

---

## 目录

- [它解决什么问题](#它解决什么问题)
- [设计哲学：脚本取数，模型判断](#设计哲学脚本取数模型判断)
- [整体架构](#整体架构)
- [数据分析：六维信号](#数据分析六维信号)
- [方法论：三层递进](#方法论三层递进)
- [快速开始](#快速开始)
- [怎么用：五个场景](#怎么用五个场景)
- [接入你的 AI 工具](#接入你的-ai-工具)
- [核心亮点](#核心亮点)
- [诚实的地方](#诚实的地方)
- [自定义](#自定义)
- [免责声明](#免责声明)

---

## 它解决什么问题

大多数散户亏钱，不是因为选错股票，而是因为：

| 问题 | 这个项目的解法 |
|---|---|
| 不知道自己处在什么市况 | `regime.py` 用 ADX/Hurst/ER/VIX 判断趋势/震荡/危机 |
| 一有好消息就满仓 | `kelly.py` 算凯利仓位，默认打五折 |
| 买了之后不知道什么时候卖 | 2ATR 止损 + 回撤熔断 |
| 数据是假的还当真 | 截断检测、覆盖率门槛、`verify.py` 校验 |
| 不知道策略什么时候失效 | `walkforward.py` 滚动验证，防过拟合 |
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

## 整体架构

### 五层结构

```mermaid
flowchart BT
    C["<b>quant-core</b><br/>数据 · 指标 · 市场规则 · 校验<br/><i>零依赖</i>"]
    S["<b>quant-signals</b><br/>市况 · 战法 · 闸门"]
    P["<b>quant-portfolio</b><br/>凯利仓位 · 组合管理"]
    R["<b>quant-research</b><br/>回测 · 选股 · 滚动验证"]
    W["<b>quant-workflow</b><br/>日报 · 扫描 · 个股诊断"]

    C --> S
    C --> P
    S --> R
    P --> R
    S -.-> W
    P -.-> W
    R --> W

    classDef core fill:#1c3454,stroke:#4f9cf9,stroke-width:2px,color:#dbe9ff
    classDef sig  fill:#17334a,stroke:#38d39f,stroke-width:1.5px,color:#c3ecdd
    classDef wf   fill:#1b2b47,stroke:#8ef0c8,stroke-width:1.5px,color:#e8f8f2
    class C core
    class S,P sig
    class R,W wf
```

| Skill | 一句话 | 单独可用 |
|---|---|---|
| **core** | 拿数据、算指标、判断数据真假 | ✅ 完全独立 |
| **signals** | 判断能不能买 | ✅ 需 core |
| **portfolio** | 决定买多少 | ✅ 需 core |
| **research** | 验证策略、选股 | ✅ 需 core + signals |
| **workflow** | 一条命令出完整结论 | ✅ 需全部 |

**关键设计：`portfolio` 不依赖 `signals`。**
只想要仓位管理的人，拿走 `core + portfolio` 两个目录即可。

### 数据流

```mermaid
flowchart LR
    LB[("Longbridge CLI<br/>K线 · 报价 · 资金流 · 新闻 · 期权")]
    DA["data_adapter<br/>统一 provider · 降级"]
    IND["indicators<br/>ADX / Hurst / ATR / 均线"]
    REG["regime<br/>市况判定 + 交叉验证"]
    OPT["options<br/>PCR · 行权价密度"]
    SM["smart_money<br/>净流入 · 情绪温度"]
    SCAN["scan.py<br/>六维交叉 → A/B/C/D"]
    LLM{{"模型判断<br/>矛盾分析 · 信号解读 · 输出收敛"}}

    LB --> DA
    DA --> IND
    DA --> REG
    DA --> OPT
    DA --> SM
    IND --> SCAN
    REG --> SCAN
    SM --> SCAN
    OPT -. 可选 .-> SCAN
    SCAN --> LLM

    classDef src fill:#152238,stroke:#5f7593,color:#c3d3e8
    classDef calc fill:#17334a,stroke:#38d39f,color:#c3ecdd
    classDef hub fill:#1c3454,stroke:#4f9cf9,stroke-width:2px,color:#dbe9ff
    classDef brain fill:#2a1f4a,stroke:#a78bfa,stroke-width:2px,color:#e6dcff
    class LB src
    class IND,REG,OPT,SM calc
    class DA,SCAN hub
    class LLM brain
```

---

## 数据分析：六维信号

个股判断不只看 K 线，六个维度交叉验证。**任一维度缺失都不阻断主链。**

| # | 维度 | 数据源 | 脚本算 | 模型判 |
|---|---|---|---|---|
| 1 | **大盘环境** | SPY + QQQ 双指数 | 判 regime + 交叉验证 | 两指数分歧时看哪个 |
| 2 | 技术面 | 日线 K 线 | ADX/Hurst/ER/均线/ATR | 趋势处于什么阶段 |
| 3 | **期权**（可选） | `option volume` | PCR、行权价密度 | PCR 高低的含义 |
| 4 | **资金流** | `capital --flow` | 净流入、分时段聚合 | 背离与持续性 |
| 5 | **事件时效** | `news` | 衰减权重 | 剩余效力如何影响定价 |
| 6 | 估值分位 | 同业 PE/PB | 算分位 | 便宜是否有理由 |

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
| 期权 IV / OI / MaxPain / Wall | ❌ 需 OPRA 权限，模块已预留 `_has_opra()` |
| K 线指定日期范围 | ❌ 报 `301607`，改用 `--count` |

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

---

## 方法论：三层递进

```mermaid
flowchart LR
    A["<b>① 矛盾分析</b><br/>定方向"]
    B["<b>② 信号解读</b><br/>验方向"]
    C["<b>③ 工作流 SOP</b><br/>定执行"]

    A --> B --> C

    A -.- A1["主要矛盾<br/>主要方面<br/>转化信号"]
    B -.- B1["背离<br/>极端值<br/>时效衰减"]
    C -.- C1["组合层五段<br/>技术层六步"]

    classDef step fill:#1c3454,stroke:#4f9cf9,stroke-width:2px,color:#dbe9ff
    classDef note fill:#101b30,stroke:#2b3f60,color:#9db2cd
    class A,B,C step
    class A1,B1,C1 note
```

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
| OPRA 期权权限 | — | ❌ 可选 | 用于 IV / OI / MaxPain |

**不需要**：TA-Lib、数据库、Jinja2、Node.js。全部用标准库 + pandas/numpy 实现。

### 安装

```bash
# 1. 克隆
git clone https://gitee.com/ZhiYaoXiGuanJiuHao/quant-trading.git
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

`doctor.py` 会检查 8 类：Python 版本、pandas/numpy、Longbridge 安装、登录状态、数据连通、五个 skill 完整性、跨 skill 依赖、配置文件就绪度。

**每一项失败都会给出可直接执行的修复命令。**

### 首次运行

```bash
# 测试
cd quant-workflow/tests && python3 test_all.py     # 169 条断言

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
```

然后对 AI 说「分析一下 NVDA」即可。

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
凯利理论仓位    20.13%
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
git clone https://gitee.com/ZhiYaoXiGuanJiuHao/quant-trading.git ~/quant-trading
cd ~/quant-trading

# WorkBuddy
for s in core signals portfolio research workflow; do
  ln -sfn ~/quant-trading/quant-$s ~/.workbuddy/skills/quant-$s
done

# Claude Code
for s in core signals portfolio research workflow; do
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
ADX≥25 且 +DI>−DI     → TREND_UP    海龟/动量
ADX≥25 且 −DI>+DI     → TREND_DOWN  只做空或空仓
ADX<20 且 Hurst<0.5   → RANGE       网格/布林带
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

五个 skill 职责单一，`portfolio` 不依赖 `signals`。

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
| 期权 IV / OI 缺失 | 需 OPRA 权限 | 无法算 MaxPain / Wall / IV Skew |
| K 线指定日期范围 | 报 `301607` | 只能用 `--count` 取最近 N 根 |
| 无基本面深度 | 只有同业 PE/PB 分位 | 不适合长期价值投资 |
| 港股逐笔/经纪商 | 需更高权限 | 盘口分析受限 |
| 单标的回测 | 样本易不足 | 短期回测结论不可靠（建议 ≥5 年） |

### 数据源的诚实

- Longbridge 是唯一数据源，**没有多源 fallback**
- 免费数据源（yfinance 等）的 provider 是占位实现，未做稳定性验证
- 期权数据在无 OPRA 权限时**信息量有限**，默认不取

---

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
