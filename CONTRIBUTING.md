# 贡献指南

## 最欢迎的贡献

**指出这个项目哪里说谎了。**

具体来说：

- 某个回测数字无法复现
- 某个结论样本不足却下了强判断
- 某段代码逻辑上应该生效，实际没生效
- 某处文档说的和代码做的不一致

这比"加一个新战法"有价值得多。

---

## 开发环境

```bash
git clone https://github.com/lucky-ethan/quant-trading.git
cd quant

pip install -r quant-workflow/requirements.txt
longbridge auth          # 需要 Longbridge 账户

# 验证
cd quant-workflow/scripts && python3 doctor.py
bash scripts/ci.sh                     # 离线自检：编译 + 两套测试 + 示例报告校验（CI 同款）
```

---

## 改动规范

### 1. 改代码前先跑测试

```bash
bash scripts/ci.sh          # 或只跑：cd quant-workflow/tests && python3 test_all.py
git config core.hooksPath scripts/hooks   # 启用 pre-push 钩子：push 前自动跑 ci.sh，红则阻止
```

**测试不过，先搞清楚是环境问题还是代码问题。**

### 2. 新增功能必须带测试

测试统一放在 `quant-workflow/tests/test_all.py`，格式：

```python
check("断言描述", 实际值 == 期望值, f"实际 {实际值}")
```

### 3. 修改后必须全量验证

```bash
for d in quant-core quant-signals quant-portfolio quant-research quant-workflow; do
  python3 -m compileall -q $d/scripts
done
cd quant-workflow/tests && python3 test_all.py
```

### 4. 分层原则

| 如果是… | 放哪个 skill |
|---|---|
| 数据源、指标计算、市场规则、校验 | `core` |
| 战法、闸门、市况 | `signals` |
| 仓位、组合风险 | `portfolio` |
| 回测、选股 | `research` |
| 报告、编排 | `workflow` |

**依赖必须单向**：下游依赖上游，不能反向。
新增 skill 时改 `quant-core/config/_deps.json`（唯一真相源）。

### 5. 跨模块导入

每个下游脚本顶部需要：

```python
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _bootstrap as _bs
_bs.ensure_paths("<本skill名>", Path(__file__).resolve().parent.parent)
```

**注意**：这行必须放在 `from __future__ import annotations` 之后，否则 SyntaxError。

---

## 提交规范

```
feat: 新增 XXX 战法
fix: 修正 A股涨停判断的浮点误差
docs: 补充 walkforward 的用法说明
test: 补 5 条边界断言
refactor: 把报告渲染抽到 report.py
```

**一个提交做一件事。** 不要在一次提交里既改逻辑又调格式。

---

## 数据与隐私

**绝对不要提交以下内容：**

```
output/                       # 交易记录、日报
*/output/
positions.json                # 真实持仓
*/config/positions.json
*.jsonl                       # 信号留痕
*.log
```

已在 `.gitignore` 中排除。**如果你 fork 后改了目录结构，请自己确认。**

提交前自查：

```bash
grep -rn "你的用户名\|/home/\|/Users/" --include="*.py" --include="*.md" .
```

---

## 不要做的事

| 不要 | 原因 |
|---|---|
| 提交硬编码的绝对路径 | 别人跑不了 |
| 提交真实持仓或账户信息 | 隐私泄露 |
| 写"年化 XX% 稳赚"这类描述 | 误导他人 |
| 加没有测试的新功能 | 后续维护会崩 |
| 在 core 里 import signals | 破坏单向依赖 |
| 编造回测数据 | 这个项目最不该犯的错 |

---

## 关于"效果不好"的结论

**欢迎提交负面结论。**

如果某个策略回测下来跑输基准，请照样提交，并在文档里写清楚：

- 测试了什么、参数是什么
- 数据区间和样本量
- 为什么失效（你的推断）
- 什么条件下可能有效

**这个项目里有三个"跑输盘"的结论（QQQ 海龟 −78.9%、估值分位 −312%、A股动量 −35.5%），它们和有效结论一样有价值。**

因为知道什么不管用，比假装什么都管用更安全。

---

## 许可

贡献即表示同意以 MIT 协议发布。
