# 使用手册

> 这份文档回答三个问题：**什么时候用、怎么用、用完放哪。**

## 一、三分钟上手

```bash
# 1. 检查当前数据有没有噪音（最先做）
python3 scripts/noise_check.py --group ai_semis

# 2. 查历史上类似信号的概率
python3 scripts/analogy.py --group ai_semis --signal breakout_with_volume

# 3. 查已有经验
python3 scripts/lesson.py search 半导体

# 4. 分析完，存快照
python3 scripts/snapshot.py --note "NVDA 判断不能买，等 MA20"
```

四个命令构成一个完整分析的前置与收尾。

---

## 二、四个使用场景

### 场景 1：每日分析（每次必做）

**目的**：给这次分析留下可回溯的痕迹。

```bash
# 分析前
python3 scripts/noise_check.py --symbol NVDA.US      # 数据可信吗
python3 scripts/lesson.py search 关键词               # 有相关经验吗

# 分析后
python3 scripts/snapshot.py --note "判断：不能买，等 MA20 145.56；理由：TREND_DOWN+资金噪音"
```

**note 写法**（关键，决定了以后能不能验证）：

```
✅ "NVDA 不能买，等站上 MA20 145.56，证伪=3日净流入20亿"
❌ "日常快照"
```

**产出**：`snapshots/YYYY-MM-DD_HHMM_<group>.json/.md`

### 场景 2：每周复盘

**目的**：检查上次判断对不对。

```bash
python3 scripts/compare.py --save
```

**看三件事**：

| 看什么 | 决策 |
|---|---|
| regime 有没有切换 | 切换了 → 原判断的适用条件失效，必须重评 |
| 60日涨跌变化 >10% | 判断可能已被证伪或加速验证 |
| 波动率突变 >5% | 风险预算要调整 |

**然后把发现写进经验**：

```bash
python3 scripts/lesson.py add "标题" --claim "..." --evidence "..." --invalid "..."
```

### 场景 3：每月维护

**目的**：防止经验库变成垃圾场。

```bash
python3 scripts/lesson.py list                    # 看有多少条
python3 scripts/lesson.py list --status pending   # 有多少没验证
```

**维护规则**：

| 情况 | 动作 |
|---|---|
| 同类经验 >5 条 | 合并成一条通用规则 |
| `miss` 超过 2 次 | 删除或改写（规律不成立） |
| `hit` 超过 5 次 | 升级为硬规则（写进代码/校验器） |
| pending 超过 1 个月 | 主动找机会验证，或删除 |

### 场景 4：改策略前后

**目的**：用数据判断改动是改进还是退步。

```bash
# 改之前
python3 scripts/snapshot.py --note "v1 基线"

# 改之后（跑一段时间）
python3 scripts/snapshot.py --note "v2 上线"
python3 scripts/compare.py --from v1基线 --to v2上线
```

**判断标准**：

| 指标 | 改进 | 退步 |
|---|---|---|
| regime 判定与后续走势的一致性 | 提高 | 降低 |
| 信号胜率（用 analogy 复核） | 提高 | 降低 |
| 假信号比例（噪音检测的 warning 数） | 减少 | 增加 |

**如果退步，回滚并记录原因**——否则半年后会再试一次同样的改动。

---

## 三、与主流程联动

### 3.1 联动的四个卡点

`quant-history` 不是独立工具，它嵌在主流程的四个位置：

```
┌─────────────────────────────────────────────────────────┐
│  主流程（quant-workflow）                                │
│                                                          │
│  ① 取数 ──→ ② 判市况 ──→ ③ 出信号 ──→ ④ 写报告          │
│      ↑                      ↑              ↓             │
│      │                      │              │             │
│  [noise_check]         [lesson search]  [snapshot]       │
│   数据可信吗            有相关经验吗      留痕可回溯      │
│      │                      │              │             │
│      └──────────────────────┴──────────────┘             │
│                          ↓                               │
│                    [compare] 定期复盘                     │
│                          ↓                               │
│                    [lesson add] 提炼经验                   │
└─────────────────────────────────────────────────────────┘
```

### 3.2 具体对应表

| 主流程环节 | 调什么 | 命令 | 不看会怎样 |
|---|---|---|---|
| ① 取数后 | `noise_check.py` | `--symbol NVDA.US` | 用脏数据算指标，结论全错 |
| ② 判市况前 | `lesson.py search` | `search 半导体` | 重复踩已知的坑 |
| ② 出信号前 | `analogy.py` | `--signal <key>` | 不知道这个信号历史上靠不靠谱 |
| ③ 定仓位 | 参考 `analogy` 的胜率 | — | 仓位与概率不匹配 |
| ④ 写报告后 | `snapshot.py` | `--note "判断..."` | 下次无法验证对错 |
| 定期 | `compare.py` | — | 从不复盘，永远原地 |
| 复盘后 | `lesson.py add` | — | 发现无法沉淀 |

### 3.3 一次完整分析的时序

```bash
# ─── 开始分析 NVDA ───

# 1. 数据可信吗
python3 ../quant-history/scripts/noise_check.py --symbol NVDA.US
#   → 有"异常跳空 2026-11-23"警告 → 记下，这笔跳空的影响要打折扣

# 2. 历史类似情况概率
python3 ../quant-history/scripts/analogy.py --symbol NVDA.US --signal all
#   → 强趋势超卖仅 1 次事件，不构成结论

# 3. 有相关经验吗
python3 ../quant-history/scripts/lesson.py search 半导体
#   → L001 存储周期见顶（pending，证据不足）

# 4. 跑主流程取数（quant-workflow）
python3 ../quant-workflow/scripts/scan.py --symbols NVDA.US --options

# 5. 按 analysis-framework.md 分析
#    - 矛盾分析定方向
#    - 信号解读验方向（含 gamma 环境修正）
#    - 多空对辩 + 裁决
#    - 按 output-template.md 出报告
#    - validate_report.py 校验

# 6. 存档
python3 ../quant-history/scripts/snapshot.py --note "NVDA 不能买，等 MA20 145.56"

# ─── 一周后 ───
python3 ../quant-history/scripts/compare.py --save
#   → 看 NVDA 有没有站上 145.56
#   → 若没站上，原判断成立 → 无需动作
#   → 若站上并放量，原判断被证伪 → 记录教训
```

### 3.4 与其他 skill 的边界

| Skill | 负责 | 不负责 |
|---|---|---|
| `quant-core` | 数据、指标 | 判断 |
| `quant-signals` | 市况、战法、闸门 | 存档 |
| `quant-portfolio` | 仓位、组合 | 历史对比 |
| `quant-research` | 回测、选股 | 日常留痕 |
| `quant-workflow` | 编排、出报告 | 长期积累 |
| **`quant-history`** | **存档、对比、经验、概率** | **取数与判断** |

**`quant-history` 不重复任何统计逻辑**——它调 `watchlist_stats.py` 拿数据，
调 `quant-core` 的指标函数算特征。

---

## 四、FAQ

**Q：快照要存多频繁？**

每次做出可验证的判断时存一次。不是每天必存——没有判断就不需要存。

**Q：经验写多少条合适？**

20–30 条是健康区间。超过 50 条检索效率下降，需要合并。

**Q：analogy 说"样本不足"怎么办？**

三条路：① 用 `--group` 合并多标的 ② 放宽信号阈值 ③ 接受"不知道"。
**不要因为样本不足就放弃统计，也不要因为样本不足就硬下结论。**

**Q：compare 发现没有变化，是不是白做了？**

不是。"没有变化"本身是信息——说明原判断的适用条件仍然成立。

**Q：历史库会不会过时？**

会。所以每条经验都有 `invalid`（失效条件），validate 时要检查它是否已触发。

**Q：能不能自动跑？**

能。建议每周日自动跑 `snapshot` + `compare`，把报告发给自己。

---

## 五、三条纪律

1. **快照必带 note**——不写判断的快照，三个月后毫无价值
2. **经验必可证伪**——"注意风险"这类永远正确的话，等于没写
3. **复盘必看证伪条件**——判断错了不是问题，不知道为什么错才是问题
