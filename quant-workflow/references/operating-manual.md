# 操作手册（Operating Manual，2026-12-30 新增）

> **这套系统的用法：每天 3 张表、一周 1 次复盘、每月 1 次归因。**
> 分析框架见 `analysis-framework.md`，验证状态见 `evidence-registry.md`，**能不能做**见 `playbook.md`，观点卡格式见 `thesis-card.md`。
> 这一页只回答：**今天几点做什么、看什么、什么条件否决。**

## 时间轴（北京时间）

| 时间 | 做什么 | 命令 / 看什么 | 通过条件 |
|---|---|---|---|
| **06:00**（美股收盘后，自动） | 日报 + 扫观察池 + 跟踪 open 卡 | `run_daily.py --universe core` · `scan.py --watchlist all` · `journal.py track` · 候选→`expectation.py` + `yf_options.py` → 起草观点卡 | 无候选就不出卡（不硬凑） |
| **开盘前**（夏令时 21:30 / 冬令时 22:30） | 看今天要动手的卡：是否进入入场区间 / 距止损多远 | `journal.py track` | 进入区间才考虑 `fill`；没进区间不动 |
| **盘中**（仅事件日） | 15m 确认：9:30–10:30 ET，15m 收盘破 L1 + 量比 ≥1.5；不追跳空 | `event_levels.py` 的 L1–L3 | 不确认不动；分数批 1/3 |
| **收盘后** | 记 `fill` / `cancel`；到期 `review` | `journal.py fill <id> --entry <价>` / `cancel <id> --reason` | 有成交必记；没成交写原因 |
| **每周五** | 30 分钟：归因 + 台账 + 教训 | `journal.py report` · `snapshot.py --note "周复盘"` · `lesson.py add` | 有没有"我错在哪"的发现 |
| **每月初** | 对账全量 + 证据台账状态复核 + 重新评级 setup | `journal.py stats` · `journal.py grade`（待上线） | n≥30 才谈晋级仓位 |

## 每天只看 3 张表

1. **日报** `quant-workflow/output/daily_YYYY-MM-DD.md`：regime / 路由 / 动作清单 / 数据可信度（数据不可信当天不做）
2. **观点卡** `~/work/AI量化/个股分析/<sym>-thesis-<YYYYMMDD>.md`：一屏看清 观点 / 最强反方 / 赔率 / 期权隐含 / 证伪
3. **track** `journal.py track`：每张 open 卡 现价、是否进入区间、距止损、距目标、已过 N/M 交易日

## 一票否决（任一成立就不做）

- 数据不可信（`data_trust` = 存疑/不可信）或"数据不可得"没写清
- 新闻密集但**没读正文**（`news_audit` 未跑 → 不得出卡）
- 事件闸门 `🚫 拦截`（财报/重大事件前）
- 用了 `playbook.md` 里 **禁用（❌）** 的战法
- 单票观点仓 **>1%**（没有 ✅ 证据不允许）
- 组合总止损风险超 **6%**、或已触发回撤熔断（−10% 降 50% / −15% 降 30%，见 `quant-portfolio/references/risk-and-sizing.md`）
- 亏了想补仓摊平、或没写止损

## 开卡 → 执行 → 对账（执行三态）

```bash
# 1) 校验并落库观点卡（你确认后）
python3 quant-workflow/scripts/validate_report.py ~/work/AI量化/个股分析/nvda-thesis-20261230.md --profile thesis
python3 quant-history/scripts/journal.py add --from-card ~/work/AI量化/个股分析/nvda-thesis-20261230.md

# 2) 每天：跟踪（自动化会跑；手动也能跑）
python3 quant-history/scripts/journal.py track

# 3) 价格进入入场区间、决定做 → 记录实际入场（持有期从入场日起算）
python3 quant-history/scripts/journal.py fill J20261230-000534 --entry 134.5 --shares 10

# 4) 一直没回踩 / 过期不候 → 放弃（不进统计）
python3 quant-history/scripts/journal.py cancel J20261230-000534 --reason "未回踩"

# 5) 到期由 automation 跑 review → stats / report
python3 quant-history/scripts/journal.py review && python3 quant-history/scripts/journal.py report
```

## 复利节奏（第 2 批上线前，先按这条保守规则）

- 现在：**只有观点仓 ≤1%**；n<30 之前 **不扩仓**（样本门槛）
- 计划：`journal.py grade` 按 setup 出晋级建议（n≥30 且平均超额>0 且 Brier≤0.22 → 上限 2%；n<10 永远 1%）
- 复利的钱是"用记录换来的仓位"，不是"加杠杆"
