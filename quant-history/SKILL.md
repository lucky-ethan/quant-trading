---
name: quant-history
description: 量化历史借鉴与自我进化层。存档观察池快照、对比两次之间变化、用事件研究法算「历史上出现这个信号后来怎样」、检测数据/信号噪音、沉淀经验（lessons）与决策日志（journal）并按真实行情对账。当需要「上次判断对不对」「类似历史情况概率」「复盘」「积累经验」时使用。依赖 quant-workflow（及其上游 core/signals/portfolio/research）。
---

# quant-history · 历史借鉴与自我进化

**把每一次分析变成可累积的知识资产。**不是又跑一遍统计，而是让历史数据反过来改进判断。

## 何时使用

| 需求 | 命令 |
|---|---|
| 记录当前状态，供日后对比 | `snapshot.py` |
| 复盘：上次判断后变了什么 | `compare.py` |
| 沉淀一条规律 | `lesson.py add` |
| 分析前先查已有经验 | `lesson.py search` |
| 历史类似情况下概率是多少 | `analogy.py` |
| 这份数据/信号有没有噪音 | `noise_check.py` |
| 完整工作流怎么串 | `references/usage-guide.md` |

## 核心循环

```
分析 → 存快照 → 过一段时间对比 → 提炼经验 → 改进下次分析
        ↑                                        ↓
        └────────────────────────────────────────┘
```

**没有这个循环，每次分析都是孤立的，不会积累。**

## 六个脚本

### 1. snapshot.py — 存档

```bash
python3 snapshot.py                          # 全池
python3 snapshot.py --group ai_semis         # 单组
python3 snapshot.py --note "策略v2前基线"     # 带说明（重要）
python3 snapshot.py --no-compare             # 不自动对比
```

产出（存到 `~/work/AI量化/历史借鉴/snapshots/`）：

```
2026-12-13_1710_ai_semis.json   # 结构化，供 compare 用
2026-12-13_1710_ai_semis.md     # 可读版
latest.json                     # 最近一次的副本
```

**`--note` 很重要**：标注这次快照的用途（基线/复盘/策略改动前），否则几天后不知道为什么要存。

### 2. compare.py — 对比

```bash
python3 compare.py                  # 最近两次
python3 compare.py --from A --to B  # 指定（文件名即可）
python3 compare.py --save           # 同时存档对比报告
```

输出四块：

| 块 | 内容 |
|---|---|
| **Regime 变化** | 哪些标的从 TREND_DOWN 转到 RANGE，等等 |
| **显著变化** | 60日涨跌 ≥10%、波动 ≥5%、ADX ≥8、相关性 ≥0.15 |
| **标的变动** | 池子里新增/移除了什么 |
| **一句话** | 结构变没变，原判断还能不能用 |

阈值在 `config/paths.json` 的 `compare.significant` 里可调。

### 3. lesson.py — 经验库

```bash
# 新增（必须写失效条件，否则不可证伪）
python3 lesson.py add "存储周期见顶特征" \
  --claim "250日涨幅>150%且60日跌幅>15%，大概率是周期顶" \
  --evidence "MU 2026-12: 250日+214%, 60日-22.6%" \
  --scope "存储/半导体周期股" \
  --invalid "若突破250日高点，则周期继续" \
  --tag 周期,半导体

python3 lesson.py list                # 列出
python3 lesson.py list --tag 周期      # 按标签
python3 lesson.py search 相关性        # 搜索详情
python3 lesson.py verify L001 --result hit --note "已验证：MU继续下跌"
```

**一条好经验的标准**：

| 要素 | 要求 | 反例 |
|---|---|---|
| claim | 一句可检验的判断 | "存储股要注意风险"（不可检验） |
| evidence | 具体数据 | "历史上多次出现"（无数据） |
| scope | 适用条件 | 不写（用到不该用的地方） |
| invalid | 失效条件 | 不写（永远正确 = 没有信息） |

## 两个用途

### 用途一：策略升级的数据依据

```
改策略前 → snapshot --note "v1 基线"
改策略后 → snapshot --note "v2 上线"
          → compare 两份，看 regime 判定/信号质量有没有变化
          → 若不理想，回滚 v1
```

**关键**：只 snapshots 存数据还不够，要**同时存策略版本的判断结果**，才能对比「同一份数据，两个策略给出什么不同结论」。

### 用途二：Agent 自我进化

```
分析前 → lesson search 相关关键词 → 读已有经验
分析后 → 发现新规律 → lesson add
       → 原经验被证伪 → lesson verify <id> --result miss
```

**这样 agent 下次遇到同类情况，会优先参考已验证的经验，而不是从零推理。**

## 目录结构

```
~/work/AI量化/历史借鉴/
├── snapshots/       每次特征快照（JSON + MD）
├── lessons/         经验条目（index.json + 每条一个 MD）
├── strategy-runs/   策略版本记录（预留）
├── comparisons/     对比报告存档
└── journal/         决策日志（每笔判断 + 到期对账 + cards/ 观点卡副本）
```

改 `config/paths.json` 的 `root` 可换位置（如 iCloud 同步目录）。

### 4. analogy.py — 历史相似性（事件研究）

**回答「历史上出现这个信号时，后来发生了什么」。**

```bash
# 单标的
python3 analogy.py --symbol NVDA.US --signal oversold_in_downtrend

# 多标的合并（样本更多，但独立性打折）
python3 analogy.py --group ai_semis --signal breakout_with_volume

# 自定义信号
python3 analogy.py --symbol MU.US --expr "r250 > 1.5 and r60 < -0.15"
```

输出：出现次数、胜率、平均/中位/分位数、最好最差、期间最大不利波动。

**三个关键处理**（否则结论会失真）：
1. **按事件统计，不按日计数**——连续 12 天命中只是 1 次事件
2. **跨标的按日期去重**——全板块同时命中是 1 次宏观事件
3. **样本 <10 不输出结论**——1 次样本的"胜率 100%"没有意义

信号定义在 `config/signals.json`，可自己加。

> ⚠️ **必读**：`references/analogy-method.md` 的五个陷阱（样本不足、重叠、
> 幸存者偏差、过拟合、状态依赖）。这个工具最诚实的用法是**敢说「样本不够」**。

### 5. noise_check.py — 噪音检测

**回答「这份数据/这个信号值得信吗」。只检测与标注，不做判断。**

```bash
python3 noise_check.py --symbol NVDA.US
python3 noise_check.py --group ai_semis
```

检测十项：

| 层 | 检测项 |
|---|---|
| 数据层 | OHLC 逻辑错误、零成交量、异常跳空（>3 ATR）、插针（>5 ATR）、陈旧度、流动性不足 |
| 信号层 | 单日异常波动（>5σ）、量价背离、指标临界值（ADX 25±2 / RSI 30·70±2）、放量异动（疑调仓） |

输出三级：`干净` / `可用（有警告）` / `不可信`。

> 三个层次的噪音（数据层/信号层/统计层）与完整清单见 `references/noise-detection.md`。
> **统计层噪音最隐蔽**——多重比较：试 50 个信号，按 5% 显著性必有 2-3 个假"显著"。

## 与其他 skill 的关系

| Skill | 关系 |
|---|---|
| `quant-workflow` | 提供统计能力（`watchlist_stats.py`），本 skill 复用它 |
| `quant-signals` | 提供 regime 判定，快照里记录的就是它算的 |
| `quant-core` | 提供指标与数据 |

**本 skill 不重复实现统计逻辑**，只做「存档 / 对比 / 沉淀」。

## references

| 文档 | 内容 |
|---|---|
| `usage-guide.md` | **使用手册**：四个场景 + 与主流程联动的时序 + FAQ |
| `analogy-method.md` | 历史相似性：五个陷阱、均值vs中位、与投资建议的界限 |
| `noise-detection.md` | 噪音识别：数据层/信号层/统计层的完整清单 |
| `evolution-guide.md` | 自我进化：三个时机、提炼模板、经验升级路径 |

## 测试

```bash
cd tests && python3 test_all.py     # 27 条断言
```

覆盖：配置加载、事件去重逻辑（连续 12 天 → 1 个事件）、前瞻收益统计、
经验库 CRUD、噪音检测判定规则。不测网络取数。

## 三条注意事项

1. **快照要带 note**——不然三天后不知道为什么存
2. **经验必须可证伪**——不能写「注意风险」这种永远正确的话
3. **定期清理**——经验超过 50 条时要合并同类项，否则检索效率下降

## 一句话

> 单次分析告诉你「现在是什么」，历史库告诉你「上次怎么想的、对没对」。
> **后者才是能力增长的来源。**

## 6. journal.py — 决策日志 + 事后对账

**回答「我上次的判断到底对不对」。** 借鉴 TradingAgents 的 reflection memory 与
AlphaChain 的决策跟踪：做判断时就写下方向/周期/入场/止损/证伪，到期后用真实行情对账。

```bash
# 记一笔（短线/波段都行）
python3 scripts/journal.py add --symbol NVDA.US --direction long --setup pullback \
    --horizon 3 --entry 141.22 --stop 127.07 --target 155.37 \
    --thesis "RSI2 超卖" --invalidation "收盘跌破 130.4"

# 从观点卡落库（2026-12-29 新增）：解析 Markdown → decisions.jsonl + cards/ 副本（纯文本，无数据库）
python3 scripts/journal.py add --from-card ~/work/AI量化/个股分析/nvda-thesis-20261229.md

python3 scripts/journal.py track           # 每天：持有期跟踪（距止损/目标、是否进区间、过几天、regime 冲突 ⛔）
python3 scripts/journal.py fill <id> --entry 134.5   # 记录实际入场（持有期从入场日起算）
python3 scripts/journal.py cancel <id> --reason "未回踩"   # 放弃（不进统计）

python3 scripts/journal.py list --open     # 未对账
python3 scripts/journal.py review          # 到期对账：收益/超额/先触止损·目标/时间 归因
#   ↑ 2027-01-02 修复：未记录 fill 的卡不再按 entry（区间下沿）假成交——
#     有效期内从未触及入场区间 → status=expired / outcome=unfilled（不进胜率 / Brier / grade）；
#     触及区间但没 fill → simulated_fill（做多按上沿、做空按下沿保守成交，从触价日起算，记录带 fill_note）
#   ↑ track 会顺带标 regime（做多遇 TREND_DOWN/CRISIS、做空遇 TREND_UP → ⛔ regime 冲突：只跟踪、不要 fill）
python3 scripts/journal.py stats           # 按 setup 汇总胜率/平均收益/超额 + Brier（主观胜率校准）
python3 scripts/journal.py report          # 归因报告（总览/setup/退出原因/概率校准/最差最好/样本提示）→ journal/reports/

# 复利规则（2026-12-30 第 2 批）：仓位上限由记录决定
python3 scripts/journal.py grade           # 按 setup 评级 → 上限：L0/L1=1% / L2=2% / L3=3% / SUSPEND=0（写 grade.json）
python3 scripts/journal.py kelly --setup thesis   # 实测胜率喂半凯利；n<30 强制先验 45% + 1% 上限；带熔断乘数
python3 scripts/journal.py equity --record 12650  # 手记净值（总权益）
python3 scripts/journal.py equity          # 总收益 / CAGR / 最大回撤 / 当前回撤 / Sharpe / 熔断档位
python3 scripts/journal.py guard           # 当前回撤 → 熔断乘数（−10%→×0.5、−15%→×0.3、−20%→×0）
```

**复利评级规则（确定性）**：n<10 → L0（1%）｜10≤n<30 → L1（1%）｜n≥30 且胜率≥50% 且平均超额>0 → L2（2%）｜
L2 且 n≥60 且 Brier≤0.22 且近 20 笔超额>0 → L3（3%）｜n≥10 但胜率<50% 或 超额≤0 → SUSPEND（0%）；
另外 Brier>0.30 降回 L1，连亏 ≥3 笔降一档。`grade.json` / `grade_history.jsonl` 留档每次结果。

记录字段除既有字段外还存：`consensus`（分歧点）/ `catalyst`（催化剂）/ `probability`（主观胜率，0–1）/
`odds` / `position_pct`（仓位%）/ `confidence`（⚠️ 初步）/ `card_path`（卡片副本路径）。
`Brier = mean((主观胜率 − 实际输赢)^2)`，0.25 ≈ 无信息，越低说明判断的概率越准。

与 `lesson.py` 的区别：`lesson` 是提炼出的规律，`journal` 是一笔笔原始判断。
没有 journal，AI 只会「每次都说得有道理」而不知道自己错在哪。
