# {{title}}

> 生成时间：{{generated}}（北京时间）｜数据源：{{source}}｜数据截止：{{as_of}}

## 一、市场状态

**{{regime}}**（置信度 {{confidence}}）

- ADX={{adx}}　+DI={{pdi}}　-DI={{mdi}}　Hurst={{hurst}}　ER={{er}}　VIX={{vix}}
- 基准 {{benchmark}} 收盘 {{close}}　MA20 {{ma20}}　MA50 {{ma50}}
- 判定依据：{{reason}}

**策略路由**：{{route_note}}
- 主用：{{route_primary}}
- 禁用：{{route_avoid}}

**利率与美联储定调**（2027-01-01 新增）：

{{macro_rates}}

{{#gate_line}}**宏观/情绪闸门**：{{gate_line}}
{{/gate_line}}{{#gate_warn}}> ⚠️ 闸门未更新，按中性 1.0 处理。建议定期运行情绪与流动性评估后写入。
{{/gate_warn}}
{{#gate_detail}}
- 情绪依据：{{gate_sentiment}}
- 流动性依据：{{gate_liquidity}}
{{#gate_auto}}
- {{gate_auto}}
{{/gate_auto}}{{#gate_stale}}
- {{gate_stale}}
{{/gate_stale}}
- 更新于：{{gate_updated}}
{{/gate_detail}}

## 二、核心标的信号（决策字段：grade / action / reason / stop）

{{signal_table}}{{^signal_table}}（无数据）{{/signal_table}}

> 以下为**参考字段（不参与决策）**，只用于观察，不能当作买入/卖出理由：RSI14、pressure、volume_ratio、liquidity。
> 决策只由 ① 市况路由（regime → grade/base_grade）② 事件降级（grade_reasons）③ 闸门乘数（gates）三层决定。

## 三、数据可信度

{{trust_issues}}{{^trust_issues}}✅ 核心标的数据体检通过{{/trust_issues}}

> 口径：仅覆盖本轮成功取数的标的（取数失败的标的一律计「不可信」）；估值分位未纳入日报，按需 `scan.py --valuation`。

## 四、拥挤度与动量崩溃风险

{{crowding}}{{^crowding}}（无明显拥挤信号）{{/crowding}}

## 五、事件与消息面

{{events}}{{^events}}（无异常事件）{{/events}}

## 六、主题热度（20 日）

{{themes}}{{^themes}}（未启用）{{/themes}}

## 七、板块动量排名（20 日）

{{momentum}}{{^momentum}}（未启用）{{/momentum}}

## 八、今日重要变化（指标异动 + 新闻 + 影响标的）

{{daily_brief}}

## 九、今日动作清单

{{actions}}{{^actions}}（无）{{/actions}}

> 以上内容基于公开数据和量化分析，仅供参考，不构成投资建议。市场有风险，投资需谨慎。
> 任何投资决策应结合个人风险承受能力、资金状况和投资目标独立判断，必要时咨询持牌专业机构。
> 过往表现不预示未来收益。
