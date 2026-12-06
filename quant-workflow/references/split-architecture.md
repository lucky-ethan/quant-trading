# quant 系列：拆分说明与扩展指南

> 从单一大 skill（431 行 SKILL.md、17 个脚本）拆成 5 个可独立复用的 skill。

## 一、为什么拆

| 拆分前 | 拆分后 |
|---|---|
| 1 个 skill，431 行 SKILL.md | 5 个 skill，66–80 行 SKILL.md |
| 想只用凯利模块，得加载整个 skill | `quant-portfolio` 可单独拿走 |
| 职责混杂：数据+战法+回测+仓位 | 每层职责单一 |
| 新增能力无处安放 | 有明确的归属层 |

## 二、五个 skill 的职责边界

```
┌─────────────────────────────────────────┐
│  quant-workflow   编排：日报、扫描      │  依赖全部
├─────────────────────────────────────────┤
│  quant-research   研究：回测、选股      │  依赖 core + signals
├──────────────────┬──────────────────────┤
│ quant-signals │ quant-portfolio    │  依赖 core
│ 信号：市况/战法/闸门│ 仓位：凯利/组合       │
├──────────────────┴──────────────────────┤
│  quant-core    底层：数据/指标/规则/校验 │  零依赖
└─────────────────────────────────────────┘
```

| Skill | 一句话 | 单独可用？ |
|---|---|---|
| **core** | 拿数据和判断数据真假 | ✅ 完全独立 |
| **signals** | 判断能不能买 | ✅ 需 core |
| **portfolio** | 决定买多少 | ✅ 需 core |
| **research** | 验证策略、选股 | ✅ 需 core + signals |
| **workflow** | 一条命令出完整结论 | ✅ 需全部 |

**最关键的设计：`portfolio` 不依赖 `signals`。**
想只用凯利公式的人，拿走 `core + portfolio` 两个目录即可，不需要战法、回测、闸门。

## 三、跨 skill 怎么调（_bootstrap 方案）

**问题**：`signals/gates.py` 要 import `core/data_adapter.py`，但在兄弟目录。

**方案**：不装包、不改 import，用路径注入。

```python
# 每个下游脚本顶部自动执行
from _bootstrap import ensure_paths
ensure_paths("signals", Path(__file__).parent.parent)
```

`_bootstrap.py` 会按 `DEPENDS` 表把上游的 `scripts/` 插进 `sys.path`：

```python
DEPENDS = {
    "core": [],
    "signals": ["core"],
    "portfolio": ["core"],
    "research": ["core", "signals"],
    "workflow": ["core", "signals", "portfolio", "research"],
}
```

**优点**：
- 不用 `pip install`
- 克隆到任意目录（五个目录同级）即可运行，无需安装
- 每个 skill 可单独拷走（带上它的上游即可）

**注意**：`ensure_paths` 必须传 `this_dir`（当前 skill 根目录），否则会用自己的 `__file__` 定位到错误的 skill（这个 bug 已经踩过）。

## 四、配置归属

| 配置 | 位置 | 说明 |
|---|---|---|
| `markets/{us,cn,hk}.json` | core | 交易制度 |
| `gates.{us,cn,hk}.json` | signals | 各市场闸门 |
| `news_flags.json` | signals | 红旗词典 |
| `positions.json` | portfolio | 真实持仓 |
| `screener.json` | research | 选股阈值 |
| `universe.json` | workflow | 标的池 |

**原则**：配置跟着"用它的那个 skill"走，不建全局配置目录。

## 五、怎么新增一个技能

以"新增一个「期权波动率」技能"为例：

### 步骤 1：判断归属

| 如果是… | 放哪里 |
|---|---|
| 新的数据源/指标计算 | core |
| 新的战法/新的闸门 | signals |
| 新的仓位模型 | portfolio |
| 新的回测方法/因子 | research |
| 新的报告格式/自动化 | workflow |

### 步骤 2：落地

```bash
# 1. 在目标 skill 里加脚本
vim quant-signals/scripts/option_vol.py

# 2. 脚本顶部加引导（复制现成的三行）
from _bootstrap import ensure_paths
ensure_paths("signals", Path(__file__).parent.parent)

# 3. 加测试到 quant-workflow/tests/test_all.py
# 4. 更新该 skill 的 SKILL.md（"何时使用"表格加一行）
# 5. 跑测试
cd quant-workflow/tests && python3 test_all.py
```

### 步骤 3：如果是全新的 skill

```python
# 1. 建目录 quant-options/{scripts,references,config,tests}
# 2. 复制 _bootstrap.py，并在所有副本的 DEPENDS 表里注册
DEPENDS = {
    ...
    "options": ["core", "signals"],     # ← 新增
    "workflow": [..., "options"],       # ← 若 workflow 要用它
}
# 3. 注意：DEPENDS 表在每个 skill 的 _bootstrap.py 里都有一份，必须同步改
```

**这一步的坑**：`DEPENDS` 是复制多份的，改了一处要全部同步。建议后续改成从 `_deps.json` 读取。

## 六、当前规模

| 指标 | 数值 |
|---|---|
| 总代码 | 6043 行 |
| 总文档 | 1658 行 |
| SKILL.md | 66–80 行/个 |
| 测试 | 120 条断言，全过 |
| 模块 | 16 个 Python 脚本 |

## 七、已知待改进

| 问题 | 影响 | 建议 |
|---|---|---|
| `DEPENDS` 多副本 | 新增 skill 要改 6 处 | 抽成 `_deps.json` |
| `bootstrap.py` 多副本 | 同上 | 改为 core 提供 + 其余软链 |
| 无包级 `__init__.py` | 只能用 `sys.path` 而非 `import quant_core` | 想发布到 PyPI 时再改 |
| 港股每手股数硬编码 100 | 实盘会出错 | 建 `hk_lots.json` |
| 生存者偏差 | 回测高估 | 需历史成分股数据 |

## 八、给开源使用者的说明

**最小可用组合**：

```bash
# 只想要仓位管理
cp -r quant-core quant-portfolio /your/path/

# 想要完整流程
cp -r quant-* /your/path/
```

**前置条件**：安装 Longbridge CLI 并登录（`longbridge auth`）。

**验证安装**：

```bash
cd <项目根>/quant-workflow/tests && python3 test_all.py
```
