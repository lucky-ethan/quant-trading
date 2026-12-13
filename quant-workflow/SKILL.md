---
name: quant-workflow
description: 量化工作流编排层。把 core/signals/portfolio/research 串成完整流程，生成每日决策报告（市场状态→标的信号→数据可信度→拥挤度→事件→动量→动作清单）和个股扫描。当需要"今天该做什么"的完整结论、或跑一次全流程时使用。依赖其他四个 quant skill。
---

# quant-workflow · 编排层

**职责**：把四个下层 skill 串成一条完整决策链，产出可读报告。**不含独立算法，只做编排。**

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
五个 skill 完整性、跨 skill 依赖加载、配置文件就绪度。

**每一项失败都会给出可直接执行的修复命令**，结尾汇总去重后的问题清单。

前置依赖：**Python 3.10+ / pandas / numpy / Longbridge CLI + 已订阅行情**。
其余全部用标准库，不需要 jinja2、TA-Lib 或数据库。

## 六维信号（v2 新增）

个股判断不再只看 K 线，而是六个维度交叉验证。**任一维度数据缺失都不阻断主链，只降级提示。**

| # | 维度 | 数据源 | 作用 |
|---|---|---|---|
| 1 | **大盘环境** | SPY + QQQ 双指数（`regime.detect`） | 先定方向；两指数背离时标注"结构分化" |
| 2 | 技术面 | K 线 + ADX/Hurst/ER | 定策略（趋势/网格/空仓） |
| 3 | **期权情绪** | `option volume` → PCR | 极端值作反向指标；PCR低+价跌=散户抄底 |
| 4 | **聪明钱** | `capital --flow` + `market-temp` | 资金流与价格的背离才是信息 |
| 5 | **事件时效** | `news` + `decay` | 隔夜后消息权重自动衰减，旧消息不再降级 |
| 6 | 估值分位 | 同业 PE/PB | 只做展示，不直接改评级 |

### 期权维度（`quant-core/scripts/options.py`）

```bash
python3 -c "import options;print(options.analyze('NVDA.US',spot=127.5,price_change_5d=-8.1))"
```

- **PCR（Put/Call 成交量比）**：可用，无需额外权限
- **Max Pain / IV / OI**：需订阅 OPRA 权限，未订阅时模块自动降级并提示
- 读数：PCR ≥1.3 极度悲观（反向看多）；≤0.5 极度乐观（警惕过热）
- **组合解读**：PCR 低 + 价格跌 = 散户抄底（危险信号）；PCR 高 + 价格跌 = 恐慌抛售（接近极值）

### 聪明钱维度（`quant-core/scripts/smart_money.py`）

```bash
python3 -c "import smart_money;print(smart_money.analyze('NVDA.US',price_change_5d=-8.1))"
```

- **资金流**：当日主力净流入（亿元）+ 开盘/尾盘分时段 + 日内趋势
- **情绪温度**：0–100 的市场温度、估值分、情绪分及其 10 日变化
- **核心逻辑**：价跌钱进=吸筹（看多）；价涨钱出=派发（看空）；同向只是确认

### 事件时效（`quant-core/scripts/decay.py`）

```bash
python3 decay.py --demo              # 看衰减曲线
python3 decay.py 2026-12-11T21:00:00Z --kind earnings
```

- 半衰期分档：财报 24h / 指引 36h / 政策 48h / 新闻 6h / 快讯 3h
- **跨夜额外 ×0.6**（夜盘已消化）、跨周末额外 ×0.7
- 权重 < 0.30 视为"已消化"，**不再作为降级依据**
- 效果：昨天盘后的利空，今天开盘权重约 0.05，不会再压评级

### 政策方法论（`references/policy-dialectics.md`）

分析政策/重大事件时先读。用**矛盾分析法**收敛判断：

```
穷举矛盾 → 判定主要矛盾(3条标准) → 找主要方面 → 列转化信号 → 一句可证伪的结论
```

核心：主次矛盾会转化（英伟达治理危机曾因触发 10-Q 延期而短暂成为主要矛盾）。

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

## 个股扫描

```bash
python3 scan.py --market US --symbols NVDA.US AAPL.US
python3 scan.py --market CN --symbols 600519.SH
python3 scan.py --market HK --symbols 700.HK
python3 scan.py --symbols NVDA.US --deep         # 附多周期共振
python3 scan.py --symbols NVDA.US --no-options   # 跳过期权（更快）
python3 scan.py --symbols NVDA.US --no-smart-money  # 跳过资金流/情绪
```

输出结构：

```
[市况] 大盘 regime + 置信度
[大盘] SPY/QQQ 交叉验证（一致 ✅ / 分歧 ⚠️）
[情绪] 市场温度 + 10日变化
────── 主表：价格/技术/策略/grade + 期权PCR/聪明钱分数 ──────
[期权情绪] 每个标的的 PCR 明细与解读
[聪明钱]   资金流明细与背离判断
[共振提示] 期权与资金流同向时给出提示
```

## 输出与留痕

| 内容 | 路径 |
|---|---|
| 日报 | `output/daily_YYYY-MM-DD.md` |
| 信号留痕 | `output/signals.jsonl`（append-only） |
| 扫描快照 | `output/scan_latest.json` |

**没有日志就没有学习**——`signals.jsonl` 是日后算信号胜率的唯一依据。

## 三条铁律

1. **不确定就不做**——真实流程里，大部分时候答案是"不交易"
2. **仓位先于标的**——再好的股票，超 20% 单票也是错的
3. **止损不看理由**——到了就走

## 测试

```bash
python3 tests/test_all.py     # 120 条断言，覆盖全部 5 个 skill
```

## 依赖

`quant-core` · `quant-signals` · `quant-portfolio` · `quant-research`
