# quant

> 一个诚实的量化研究框架：**先判断市况，再决定仓位，并且告诉你策略什么时候会失效。**

不是"AI 选股神器"。这个项目最想做的事，是帮你**避免犯大错**，而不是承诺收益。

---

## 它做什么

```
① 选股 → ② 评估 → ③ 定仓位 → ④ 风控 → ⑤ 复盘
  谁在涨    能不能买    该买多少    什么时候走    学到了什么
```

| 能力 | 说明 |
|---|---|
| **市况判断** | ADX / Hurst / ER / VIX 四指标，输出 TREND_UP / RANGE / CRISIS |
| **七大战法** | 海龟、网格、动量、缠论、多周期共振、盘口、板块轮动 |
| **四道闸门** | 事件（可一票否决）、结构、拥挤度、情绪+流动性 |
| **凯利仓位** | 凯利公式 + 半凯利折扣 + 波动率调整 + 闸门乘数 |
| **数据校验** | OHLC 合法性、插针、涨跌停越界、新闻来源分级、目标价偏差 |
| **回测验证** | 必带基准对比、多战法同口径、参数敏感性、walk-forward |
| **多市场** | 美股 / 港股 / A股（涨跌停、T+1、手数、成本各自适配） |

---

## 五个 skill 的分层

```
quant-workflow    编排：日报、扫描          依赖全部
        ↑
quant-research    研究：回测、选股          依赖 core + signals
        ↑
   ┌────┴────┐
signals      portfolio
信号·闸门     凯利·组合
   └────┬────┘
        ↑
quant-core        数据·指标·市场规则·校验   零依赖
```

**关键设计：`portfolio` 不依赖 `signals`。**
只想要仓位管理的人，拿走 `core + portfolio` 两个目录即可，不需要战法、回测、闸门。

---

## 快速开始

### 一句话：装完先跑自检

```bash
cd <项目根>/quant-workflow/scripts && python3 doctor.py
```

它会逐项检查 Python 版本、依赖、Longbridge 安装与登录、目录完整性、配置就绪度，
**每一项失败都直接给出修复命令**。全部 ✅ 再往下走。

---

### 前置依赖清单

| 依赖 | 必需？ | 说明 |
|---|---|---|
| **Python 3.10+** | ✅ 必需 | 用到 `X \| None` 语法与 `zoneinfo` |
| **pandas** | ✅ 必需 | 数据处理 |
| **numpy** | ✅ 必需 | 指标计算 |
| **Longbridge CLI** | ✅ 必需 | 唯一的行情数据源 |
| **Longbridge 账户** | ✅ 必需 | 需登录并订阅对应市场行情 |

**只有这两个 Python 包是必需的。** 不需要 jinja2（模板自己实现）、不需要 TA-Lib、不需要数据库。

### 安装步骤

#### 1. 安装 Python 3.10+

```bash
# macOS
brew install python@3.12

# 或用 pyenv（推荐，可多版本共存）
brew install pyenv
pyenv install 3.12.0
pyenv global 3.12.0

# 检查
python3 --version      # 需 ≥ 3.10
```

#### 2. 安装 Python 依赖

```bash
pip install -r requirements.txt
# 或直接
pip install pandas numpy
```

#### 3. 安装 Longbridge CLI

```bash
# macOS / Linux
brew install longbridge/tap/longbridge

# Windows
# 见官方文档：https://open.longbridge.cn/docs/cli

# 检查
longbridge --version
```

#### 4. 登录 Longbridge（关键一步）

```bash
longbridge auth          # 会打开浏览器完成 OAuth
longbridge check         # 验证 token 有效
```

**这一步最容易卡住**。如果 `check` 通过但取不到数据，通常是**没有订阅对应市场的行情**——
需要在长桥 App 内开通：美股 LV1、港股 LV1（A股一般无需额外订阅）。

#### 5. 放置五个目录（任意位置，五个同级即可）

**本项目不依赖任何特定 AI 工具或目录约定。** 五个目录平级放在一起就能跑：

```
<任意目录>/
├── quant-core/
├── quant-signals/
├── quant-portfolio/
├── quant-research/
└── quant-workflow/
```

```bash
git clone <this-repo> ~/quant

# 直接在里面用（最简）
cd ~/quant/quant-workflow/scripts && python3 doctor.py

# 想放到别处也行，只要五个目录同级
mkdir -p ~/projects/quant && cp -r ~/quant/quant-* ~/projects/quant/
export QUANT_SKILLS_ROOT=~/projects/quant      # 只在需要跨目录调用时设置
```

> **目录名不能改。** `_bootstrap.py` 靠 `quant-` 前缀识别兄弟目录。

**路径怎么被找到**（无需配置）：

1. 先看环境变量 `QUANT_SKILLS_ROOT`
2. 再看脚本所在 skill 的同级目录
3. 再向上逐级探测（最多 5 层）
4. 最后从当前工作目录向上探测

所以**直接 `python3 scripts/xxx.py` 或 `python3 -m` 都能跑**，不需要 `PYTHONPATH`。

---

### 在各类 AI 工具里使用

脚本是**纯标准库 + pandas/numpy**，任何能执行 shell 的环境都能用：

| 工具 | 怎么用 |
|---|---|
| **Claude Code** | 放进 `~/.claude/skills/`（五个目录同级），或用 `QUANT_SKILLS_ROOT` 指到项目里 |
| **Cursor / Windsurf / Cline** | 项目内运行：`python3 quant-workflow/scripts/run_daily.py` |
| **Codex / Gemini CLI / Aider** | 让它执行 `python3 <项目根>/quant-workflow/scripts/run_daily.py` |
| **Zed / VS Code 终端** | 直接跑命令，无需插件 |
| **纯终端 / cron** | `*/30 9-16 * * 1-5 cd <root>/quant-workflow/scripts && python3 scan.py` |
| **Jupyter / Colab** | `sys.path.insert(0, "<root>/quant-core/scripts")` 后正常 import |

**作为库调用**（不用命令行）：

```python
import sys
sys.path.insert(0, "/path/to/root/quant-core/scripts")
import _bootstrap
_bootstrap.require("core")          # 自动找到根目录；找不到会给出修复提示

from data_adapter import get_provider, completed_bars
from markets import is_limit_up

df = completed_bars(get_provider().kline("NVDA.US", "day", 300))
```

**关键：不锁定任何平台。** 没有 `.workbuddy`、`.claude` 之类的硬编码路径，
也没有平台专属的配置文件或环境依赖。

#### 6. 验证

```bash
cd <项目根>/quant-workflow/scripts
python3 doctor.py                    # 环境自检（缺什么直接给修复命令）

cd ../tests && python3 test_all.py   # 应为 141 通过 / 0 失败
```

---

### 跑起来

```bash
cd <项目根>/quant-workflow/scripts

python3 run_daily.py --universe core      # 日报（约 1-2 分钟）
python3 scan.py --symbols NVDA.US         # 个股评级
```

---

### 故障排查

| 症状 | 原因 | 解法 |
|---|---|---|
| `ModuleNotFoundError: pandas` | 依赖没装 | `pip install pandas numpy` |
| `ModuleNotFoundError: data_adapter` | 五个目录不齐 / 改过名 | 确认同级且都以 `quant-` 开头；或设 `QUANT_SKILLS_ROOT` |
| `找不到 quant 项目根目录` | 目录分散在别处 | `export QUANT_SKILLS_ROOT=/path/to/parent` |
| `command not found: longbridge` | CLI 没装 | `brew install longbridge/tap/longbridge` |
| 取数返回空 / 权限错误 | 未登录或未订阅行情 | `longbridge auth`，并在 App 内订阅对应市场 |
| 中文乱码 | 终端编码 | `export LANG=zh_CN.UTF-8` |
| `rate limit` | 请求过频 | 加 `--no-events`，或减少扫描标的 |
| 模板渲染失败 | 语法写错 | 会**自动回退**内置格式，看 stderr 提示 |

**任何问题先跑 `doctor.py`**，90% 的安装问题它能直接指出。

---

## 常用命令

### 选股

```bash
cd quant-research/scripts
python3 screener.py --market US --source signals --days 7
python3 screener.py --market CN --source both
```

**五因子**：动量 40% · 行业 25% · 低波 20% · 流动性 10% · 估值 5%

> ⚠️ **评分高 ≠ 该买。** 评分排的是强弱，凯利仓位排的是值不值得下注。

### 仓位

```bash
cd quant-portfolio/scripts
python3 kelly.py --win-rate 0.55 --payoff 2.0 --equity 10000 --price 100 \
  --vix 21.7 --gate 0.68 --max-pct 0.2
```

完整乘数链：

```
凯利 f*  →  ×0.85 胜率打折  →  ×0.5 半凯利  →  ×波动率系数  →  ×闸门乘数  =  实际仓位
```

**即使 60% 胜率、1:1 赔率，凯利最优仓位也只有 20%。它从来没让你满仓。**

### 组合体检

```bash
python3 portfolio.py
python3 portfolio.py --add AAPL.US:10:180 --sector 科技
```

输出关键指标：**全部止损风险**（所有持仓同时止损会亏掉总资产几%）、组合 beta、集中度、相关性。

### 数据校验

```bash
cd quant-core/scripts
python3 verify.py --symbol NVDA.US
```

### 回测

```bash
cd quant-research/scripts
python3 backtest.py --symbol QQQ.US --years 4 --sizing full
python3 walkforward.py --symbol QQQ.US
```

**任何回测都必须带买入持有基准对比。**

---

## 这个项目诚实的地方

### 回测结论（QQQ 海龟策略，4 年）

| 指标 | 数值 |
|---|---|
| 策略累计收益 | +31.2% |
| 买入持有 | +110.0% |
| **超额** | **−78.9%** |
| 最大回撤 | −12.4%（基准 −22.8%） |

**结论：这个策略在牛市里跑输买入持有近 79 个点，但它把最大回撤砍掉了一半。**
它是**降低波动的工具，不是提高收益的工具**。

### Walk-forward 验证

4 折滚动验证结果：外样本累计 +18.5% vs 基准 +44.8%，**超额 −26.3%**。
Walk-Forward 效率 **93.2%**——说明**没有过度拟合**，但也说明**它的一致表现就是跑输大盘**。

### 多市场回测（海龟满仓，约 2.4 年）

| 标的 | 策略 | 买入持有 | 超额 |
|---|---|---|---|
| NVDA.US | +28.0% | +14.8% | **+13.1%** |
| 700.HK | +12.7% | −6.7% | **+19.5%** |
| 600519.SH | −0.6% | +8.3% | −8.9% |
| 000001.SZ | +5.2% | **+40.7%** | **−35.5%** |

**规律：趋势策略的价值在下跌市（港股/美股），在 A股单边牛市里大幅跑输。**

---

## 不做什么

明确列出边界，比列功能更能减少误解：

| 不做 | 原因 |
|---|---|
| ❌ AI 自动打概念标签 | 无可靠数据源，硬做就是编 |
| ❌ 产业链传导推演 | 需要供应链知识图谱，本项目没有 |
| ❌ 期权 / 期货 / 加密 | 未适配 |
| ❌ 自动下单 | 只做研究与风控，下单请自行操作 |
| ❌ 保证收益 | 市场不存在确定性 |
| ⚠️ 生存者偏差 | universe 是现存标的，回测天然高估 |
| ⚠️ 港股每手股数 | 默认 100，实盘需替换为真实值 |
| ⚠️ A股情绪数据 | 两融/北向未接入，闸门按中性处理 |

---

## 三条硬规则

写在代码里，也写在这里：

1. **单一来源只能作为提示，不能作为交易依据。**
2. **宁可说"不知道"，也不要编造精确数字。**
3. **任何结论都要说明"什么情况下它是错的"。**

运行 `verify.py` 会检查数据真假；新闻按来源分 4 级，低可信来源的风险信号需要 ≥2 家印证。

---

## 项目结构

```
quant-core/        数据·指标·市场规则·数据校验·模板渲染
  scripts/  data_adapter.py  indicators.py  markets.py  verify.py  template.py
  config/   _deps.json  markets/{us,cn,hk}.json

quant-signals/     市况·战法·闸门
  scripts/  regime.py  gates.py  events.py  crowding.py  strategies/

quant-portfolio/   凯利·组合
  scripts/  kelly.py  portfolio.py

quant-research/    回测·选股
  scripts/  backtest.py  backtest_multi.py  walkforward.py  screener.py

quant-workflow/    编排·模板
  scripts/  run_daily.py  scan.py  report.py
  templates/ daily-report.md  candidates.md  portfolio-report.md
  tests/    test_all.py
```

---

## 自定义

### 改报告格式

模板在 `quant-workflow/templates/`，支持：

- `{{variable}}` 变量替换
- `{{#list}}...{{/list}}` 循环
- `{{^list}}...{{/list}}` 列表为空时显示

改模板不需要动 Python。

### 改红旗词

`quant-signals/config/news_flags.json`，中英双语，自行增删。

### 改选股阈值

`quant-research/config/screener.json`，含因子权重、流动性门槛、价格下限。

### 新增技能

见 `quant-workflow/references/split-architecture.md`。

---

## 免责声明

**本项目是量化研究与风险管理工具，用于学习和技术研究。**

- 不提供投资建议
- 不构成任何买卖邀约
- 不承诺任何收益
- 使用者需自行承担全部风险

市场有风险，投资需谨慎。任何投资决策应结合个人风险承受能力、资金状况和投资目标独立判断，必要时咨询持牌专业机构。过往表现不预示未来收益。

---

## License

MIT
