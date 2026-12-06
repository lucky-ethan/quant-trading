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
python3 scan.py --symbols NVDA.US --deep    # 附多周期共振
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
