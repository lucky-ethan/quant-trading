# quant-history · 历史借鉴与自我进化

**把每一次分析变成可累积的知识资产。**不是又跑一遍统计，而是让历史数据反过来改进判断。

## 何时使用

| 需求 | 命令 |
|---|---|
| 记录当前状态，供日后对比 | `snapshot.py` |
| 复盘：上次判断后变了什么 | `compare.py` |
| 沉淀一条规律 | `lesson.py add` |
| 分析前先查已有经验 | `lesson.py search` |

## 核心循环

```
分析 → 存快照 → 过一段时间对比 → 提炼经验 → 改进下次分析
        ↑                                        ↓
        └────────────────────────────────────────┘
```

**没有这个循环，每次分析都是孤立的，不会积累。**

## 三个脚本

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
└── comparisons/     对比报告存档
```

改 `config/paths.json` 的 `root` 可换位置（如 iCloud 同步目录）。

## 与其他 skill 的关系

| Skill | 关系 |
|---|---|
| `quant-workflow` | 提供统计能力（`watchlist_stats.py`），本 skill 复用它 |
| `quant-signals` | 提供 regime 判定，快照里记录的就是它算的 |
| `quant-core` | 提供指标与数据 |

**本 skill 不重复实现统计逻辑**，只做「存档 / 对比 / 沉淀」。

## 三条注意事项

1. **快照要带 note**——不然三天后不知道为什么存
2. **经验必须可证伪**——不能写「注意风险」这种永远正确的话
3. **定期清理**——经验超过 50 条时要合并同类项，否则检索效率下降

## 一句话

> 单次分析告诉你「现在是什么」，历史库告诉你「上次怎么想的、对没对」。
> **后者才是能力增长的来源。**
