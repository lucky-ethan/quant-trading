# quant

> **一个诚实的量化研究框架：先判断市况，再决定仓位，并且告诉你策略什么时候会失效。**

不是"AI 选股神器"。这个项目最想做的事，是帮你**避免犯大错**，而不是承诺收益。

[![Tests](https://img.shields.io/badge/tests-169%20passed-brightgreen)]()
[![Python](https://img.shields.io/badge/python-3.10%2B-blue)]()
[![License](https://img.shields.io/badge/license-MIT-green)]()

---

## 它解决什么问题

大多数散户亏钱，不是因为选错股票，而是因为：

| 问题 | 这个项目的解法 |
|---|---|
| 不知道自己处在什么市况 | `regime.py` 用 ADX/Hurst/ER/VIX 判断趋势/震荡/危机 |
| 一有好消息就满仓 | `kelly.py` 算凯利仓位，默认打五折 |
| 买了之后不知道什么时候卖 | 2ATR 止损 + 回撤熔断 |
| 数据是假的还当真 | `verify.py` 校验 OHLC、插针、假新闻、虚高目标价 |
| 不知道策略什么时候失效 | `walkforward.py` 滚动验证，防过拟合 |

---

## 五层架构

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

| Skill | 一句话 | 单独可用 |
|---|---|---|
| **core** | 拿数据、算指标、判断数据真假 | ✅ 完全独立 |
| **signals** | 判断能不能买 | ✅ 需 core |
| **portfolio** | 决定买多少 | ✅ 需 core + portfolio |
| **research** | 验证策略、选股 | ✅ 需 core + signals |
| **workflow** | 一条命令出完整结论 | ✅ 需全部 |

**关键设计：`portfolio` 不依赖 `signals`。**
只想要仓位管理的人，拿走 `core + portfolio` 两个目录即可。

---

## 快速开始

### 克隆

```bash
git clone https://gitee.com/ZhiYaoXiGuanJiuHao/quant-trading.git
cd quant-trading
```

### 装完先跑自检

```bash
cd quant-workflow/scripts && python3 doctor.py
```

它会逐项检查 Python 版本、依赖、Longbridge 安装与登录、目录完整性、配置就绪度，
**每一项失败都直接给出修复命令**。

### 前置依赖

| 依赖 | 必需 | 说明 |
|---|---|---|
| **Python 3.10+** | ✅ | 用到 `X \| None` 语法与 `zoneinfo` |
| **pandas / numpy** | ✅ | 仅此两个第三方包 |
| **Longbridge CLI** | ✅ | 唯一的行情数据源 |

不需要 jinja2（模板自己实现）、不需要 TA-Lib、不需要数据库。

### 安装

```bash
# 1. Python 依赖
pip install -r quant-workflow/requirements.txt

# 2. Longbridge CLI
brew install longbridge/tap/longbridge    # macOS / Linux
# Windows 见 https://open.longbridge.cn/docs/cli

# 3. 登录（关键一步）
longbridge auth
longbridge check

# 4. 自检 + 测试
cd quant-workflow/scripts && python3 doctor.py
cd ../tests && python3 test_all.py        # 应为 161 通过
```

### 跑起来

```bash
cd quant-workflow/scripts

python3 run_daily.py --universe core      # 完整日报
python3 scan.py --symbols NVDA.US --valuation   # 个股评级 + 同业估值
```

**五个目录必须平级放在任意位置**（不绑定任何平台目录）：

```
<任意目录>/
├── quant-core/
├── quant-signals/
├── quant-portfolio/
├── quant-research/
└── quant-workflow/
```

路径按 `QUANT_SKILLS_ROOT` 环境变量 → 同级目录 → 向上探测自动查找，**不需要 PYTHONPATH**。

---

## 核心能力

### 市况判断

四指标联合判断，输出 `TREND_UP` / `RANGE` / `CRISIS`，决定用哪个战法。

### 凯利仓位

```
凯利 f*  →  ×0.85 胜率打折  →  ×0.5 半凯利  →  ×波动率系数  →  ×闸门乘数  =  实际仓位
```

**即使 60% 胜率、1:1 赔率，凯利最优仓位也只有 20%。它从来没让你满仓。**

```bash
python3 quant-portfolio/scripts/kelly.py \
  --win-rate 0.55 --payoff 2.0 --equity 10000 --price 100 --vix 21.7
```

### 四道闸门

| 闸门 | 否决权 |
|---|---|
| 事件（财报/红旗新闻） | **一票否决** |
| 结构（市况） | CRISIS 禁止做多 |
| 拥挤度（换手/波动突变） | 降仓 |
| 情绪+流动性 | 乘数 0.16–1.21 |

### 数据校验（防投毒）

```bash
python3 quant-core/scripts/verify.py --symbol NVDA.US
```

检查：OHLC 合法性、单日跳变 >40%、插针 >6 倍 ATR、零成交量、涨跌停越界、日期断档。
跨源校验：kline 收盘 vs quote 现价（容差 2%）。
新闻按来源分 4 级，低可信来源的风险信号需 ≥2 家印证。

### 同业对比

```bash
python3 quant-signals/scripts/peers.py --symbol NVDA.US
```

输出同业 PE/PB/ROE 对比 + 在同行业中的估值分位，并自动检测 **PE/PB 分位背离**。

### 多市场

美股 / 港股 / A股 各自适配涨跌停、T+1、手数、印花税。
**A股涨停当日不产生买入信号**（涨停买不到），网格在 A股自动禁用（T+1 无法日内）。

---

## 这个项目诚实的地方

### 回测结论：QQQ 海龟（4 年）

| 指标 | 数值 |
|---|---|
| 策略累计收益 | +31.2% |
| 买入持有 | +110.0% |
| **超额** | **−78.9%** |
| 最大回撤 | −12.4%（基准 −22.8%） |

**结论：它在牛市跑输买入持有近 79 个点，但把最大回撤砍掉一半。**
这是**降低波动的工具，不是提高收益的工具**。

### Walk-forward：没有过拟合，但也没超能力

4 折滚动：外样本 +18.5% vs 基准 +44.8%（超额 −26.3%），
Walk-Forward 效率 **93.2%**——**说明参数是稳的，但稳定地跑输大盘**。

### 估值分位策略：5 个标的全跑输

| 标的 | 策略 | 买入持有 | 超额 |
|---|---|---|---|
| NVDA | +135.9% | +448.1% | −312% |
| AVGO | +38.3% | +466.3% | −428% |
| AAPL | +53.2% | +105.8% | −52.5% |

**所以估值分位只做"贵不贵"的展示，不进买入信号。**

### 多市场对照（海龟满仓，约 2.4 年）

| 标的 | 策略 | 买入持有 | 超额 |
|---|---|---|---|
| NVDA.US | +28.0% | +14.8% | **+13.1%** |
| 700.HK | +12.7% | −6.7% | **+19.5%** |
| 000001.SZ | +5.2% | **+40.7%** | **−35.5%** |

**规律：趋势策略的价值在下跌市，在 A股单边牛市里大幅跑输。**

---

## 不做什么

| 不做 | 原因 |
|---|---|
| ❌ AI 自动打概念标签 | 无可靠数据源，硬做就是编 |
| ❌ 产业链上下游传导 | 有行业分类树，但没有"谁给谁供货" |
| ❌ 期权 / 期货 / 加密 | 未适配 |
| ❌ 自动下单 | 只做研究与风控 |
| ❌ 保证收益 | 市场不存在确定性 |
| ⚠️ 生存者偏差 | universe 是现存标的，回测天然高估 |
| ⚠️ 港股每手股数 | 默认 100，实盘需替换 |

---

## 三条硬规则

1. **单一来源只能作为提示，不能作为交易依据。**
2. **宁可说"不知道"，也不要编造精确数字。**
3. **任何结论都要说明"什么情况下它是错的"。**

---

## 自定义

| 改什么 | 位置 |
|---|---|
| 报告格式 | `quant-workflow/templates/*.md`（改 md 即可，不用动代码） |
| 红旗词典 | `quant-signals/config/news_flags.json` |
| 选股阈值 | `quant-research/config/screener.json` |
| 交易制度 | `quant-core/config/markets/{us,cn,hk}.json` |
| 标的池 | `quant-workflow/config/universe.json` |

---

## 在各类 AI 工具里使用

脚本是纯标准库 + pandas/numpy，任何能执行 shell 的环境都能用：

| 工具 | 方式 |
|---|---|
| Claude Code | 放进 `~/.claude/skills/`（五目录同级） |
| Cursor / Windsurf / Cline | 项目内 `python3 quant-workflow/scripts/run_daily.py` |
| Codex / Gemini CLI / Aider | 让它执行上述命令 |
| 纯终端 / cron | 直接跑，无需插件 |
| Jupyter / Colab | `sys.path.insert()` 后正常 import |

作为库调用：

```python
import sys
sys.path.insert(0, "/path/to/root/quant-core/scripts")
import _bootstrap
_bootstrap.require("core")

from data_adapter import get_provider, completed_bars
```

---

## 贡献

见 [CONTRIBUTING.md](CONTRIBUTING.md)。

**最欢迎的贡献**：指出这个项目哪里说谎了——某个回测不可复现、某个结论样本不足、某处代码实际没生效。

---

## 免责声明

**本项目是量化研究与风险管理工具，用于学习和技术研究。**

- 不提供投资建议，不构成任何买卖邀约，不承诺任何收益
- 使用者需自行承担全部风险
- 市场有风险，投资需谨慎
- 过往表现不预示未来收益

---

## License

[MIT](LICENSE)
