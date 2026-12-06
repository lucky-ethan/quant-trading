# 组合体检 · {{as_of}}

## 总览

| 项目 | 数值 |
|---|---|
| 组合净值 | {{equity}} |
| 现金 | {{cash}}（{{cash_pct}}%） |
| 持仓市值 | {{positions_value}} |
| 浮动盈亏 | {{unrealized_pnl}}（{{unrealized_pnl_pct}}%） |
| 组合 beta | {{portfolio_beta}} |
| 当前回撤 | {{drawdown_pct}}% |
| **全部止损风险** | **{{total_risk_pct}}%** |

## 持仓明细

| 代码 | 股数 | 成本 | 现价 | 市值 | 浮盈亏 | 盈亏% | 权重% | beta | 2ATR止损 | 止损风险% | 行业 |
|---|---|---|---|---|---|---|---|---|---|---|---|
{{#rows}}| {{symbol}} | {{shares}} | {{cost}} | {{last}} | {{mv}} | {{pnl}} | {{pnl_pct}} | {{weight}} | {{beta}} | {{stop_2atr}} | {{risk_pct}} | {{sector}} |
{{/rows}}
## 行业敞口

{{sector_pct}}

{{#correlation}}## 相关性

{{correlation}}
{{/correlation}}
---

## 健康检查

| 指标 | 当前 | 健康值 | 判定 |
|---|---|---|---|
| 全部止损风险 | {{total_risk_pct}}% | ≤ 6% | {{risk_verdict}} |
| 组合 beta | {{portfolio_beta}} | < 1.2 | {{beta_verdict}} |
| 最大单标权重 | {{max_weight}}% | < 20% | {{weight_verdict}} |

> **全部止损风险**：所有持仓同时打到 2ATR 止损会亏掉总资产的百分之几。
> 这是最容易被忽略、但最能决定生死的指标。
