# 工具安装与配置（Tools & Setup）

> 更新：2026-12-29 ｜ 配套：[`data-sources.md`](data-sources.md)（每个源补什么、不能补什么）
> 原则：**必需依赖只有 Python + pandas/numpy + Longbridge CLI**；其余全是可选补充源。
> 任何 key / token 都只放在本机（`~/.workbuddy/`、`~/.zshenv`），**不进仓库、不进文档、不进日志**。

## 一、总览

| 工具 | 版本 / 档位 | 必需 | 用来做什么 | 获取 |
|---|---|---|---|---|
| **Python** | 3.10+ | ✅ | 全部脚本（用了 `X \| None` 语法和 zoneinfo） | python.org / brew |
| **pandas** | ≥1.5 | ✅ | K 线、指标计算 | `requirements.txt` |
| **numpy** | ≥1.23 | ✅ | 数值运算 | `requirements.txt` |
| **Longbridge CLI** | ≥0.32 | ✅ | **主数据源**：行情 / K 线 / 新闻 / PCR / 财报日历 | `brew install --cask longbridge/tap/longbridge-terminal` |
| **Longbridge 账户** | 已订阅 LV1 | ✅ | 美股 / 港股实时行情 | open.longbridge.cn |
| yfinance | ≥0.2 | ❌ | `yf_options.py`：期权链估算；`yf_estimates.py`：**预期修正**（EPS 一致预期 30/90 天变化、目标价、评级变动） | `pip install yfinance` |
| pyarrow | ≥14 | ❌ | 读 parquet（如 marketparquet 归档） | `pip install pyarrow` |
| SEC User-Agent | 真实邮箱 | ❌ | `sec_client.py` 访问 EDGAR 必须带联系方式 | 见 §四 |
| **金十 MCP** `jin10` | 远程 HTTP | ❌ | 本周财经日历 / 7x24 中文快讯 / 资讯 / 宏观品种 | WorkBuddy 自定义 MCP（§五） |
| **Finnhub MCP** `finnhub` | 本地 stdio | ❌ | 分析师评级趋势 / 内部人交易 / 财报 surprise / 公司新闻 / 估值与同业 | finnhub.io 免费注册（§五） |
| **Finnhub 脚本** | 共享 MCP 的 key | ❌ | `finnhub_client.py` + `expectation.py`（报告「预期与筹码」段，不依赖 Node） | 无需另装（§五） |
| OPRA 期权权限 | 交易所订阅 | ❌ | 逐合约 IV / OI / GEX 实时值（没订用 `yf_options.py` 延迟估算） | Longbridge 订阅 |

**不需要**：TA-Lib、数据库、Jinja2。Node.js **只在**使用 Finnhub MCP 时需要（且要 ≥24，见 §六的坑）。

## 二、必需项安装

```bash
# 1. Python 依赖
pip install -r quant-workflow/requirements.txt

# 2. Longbridge CLI（macOS）
brew install --cask longbridge/tap/longbridge-terminal
# Windows / 其它平台：https://open.longbridge.cn/docs/cli

# 3. 登录并确认订阅
longbridge auth login
longbridge quote NVDA.US --format json     # 能返回价格 = 行情权限正常

# 4. 自检（8 类 + MCP 可选项）
python3 quant-workflow/scripts/doctor.py
```

## 三、可选 Python 包

```bash
pip install yfinance pyarrow     # 期权链估算 / 预期修正 + 读 parquet
python3 quant-core/scripts/yf_estimates.py NVDA.US   # 预期修正（Finnhub 免费档 4 个接口 403，用 Yahoo 代偿）
```

## 四、SEC User-Agent（用 `sec_client.py` 时）

SEC 要求请求头带可联系的身份信息，**邮箱填真实可用的**（只放本机）：

```bash
# 优先级：环境变量 → 本机文件 → 默认占位值
export SEC_USER_AGENT="quant-research you@example.com"              # 推荐写进 ~/.zshenv
echo 'quant-research you@example.com' > ~/.workbuddy/sec_user_agent  # 或本机文件（不进仓库）
```

## 五、MCP 接入（WorkBuddy）

金十与 Finnhub 都通过 WorkBuddy 的**自定义 MCP** 接入。通用流程只有四步：

1. 编辑 `~/.workbuddy/mcp.json`（**文件名不带点前缀**，不是 `.mcp.json`），把条目合并进 `mcpServers`，不要整个覆盖
2. `chmod 600 ~/.workbuddy/mcp.json`（里面会有 key / token）
3. **完全退出 WorkBuddy 再重开**（自定义连接器只在启动时扫描；托盘图标也要退）
4. 输入框左下角「+」→ 连接器管理 → 右上角「自定义连接器」→ 找到条目点「信任」

> 配置写对了但列表里没有？九成是文件名写成了 `.mcp.json`，或者没重启。

### 5.1 金十 MCP（远程 HTTP，token）

```jsonc
{
  "mcpServers": {
    "jin10": {
      "serverUrl": "https://mcp.jin10.com/mcp",
      "headers": { "Authorization": "Bearer <你的 token>", "Content-Type": "application/json" }
    }
  }
}
```

- `jin10_client.py` 先读 mcp.json 的 `headers.Authorization`，环境变量 `JIN10_TOKEN`（不带 `Bearer ` 前缀也行）会**覆盖**它
- 验证：`python3 quant-core/scripts/jin10_client.py check`
- 边界：行情 97 个品种**不含美股个股**；日历只有当前自然周；快讯只有一段话 + url

### 5.2 Finnhub MCP（本地 stdio，免费 API key）

**① 拿 key**：<https://finnhub.io/register> 注册 → Dashboard 复制 API key（免费档 60 次/分钟；仅美股；财报 history 免费 4 个季度、calendar 约 1 个月历史）。

**② 装包**（`@cyanheads/finnhub-mcp-server`，它给出 7 个工具）：

```bash
# 该包要求 Node ≥24。WorkBuddy 自带的 npx 是 Node 22，直接用会起不来（见下方「坑」）。
# 用本机 Node ≥24 把包装到固定目录（不污染全局）：
/usr/local/bin/npm install --prefix ~/.workbuddy/mcp-servers/finnhub @cyanheads/finnhub-mcp-server
```

**③ 写配置**（`command` 用 Node ≥24 的绝对路径，`args[0]` 指向包入口）：

```jsonc
{
  "mcpServers": {
    "finnhub": {
      "command": "/usr/local/bin/node",
      "args": ["/Users/<you>/.workbuddy/mcp-servers/finnhub/node_modules/@cyanheads/finnhub-mcp-server/dist/index.js"],
      "env": { "FINNHUB_API_KEY": "<你的 key>" }
    }
  }
}
```

**④ 验证**：重启 + 信任后，在对话里说「用 finnhub 查一下 NVDA 的分析师评级趋势」。

| 工具 | 返回 | 免费档边界 |
|---|---|---|
| `finnhub_get_quote` | 现价 / 涨跌 / OHLC / 前收 + 是否盘中实时（`priceIsLive`） | 仅美股；国际代码（`.TO` 等）报 `not_us_or_paid` |
| `finnhub_get_company` | 公司 profile、P/E / P/B / EPS / 52 周区间 / beta / 股息率 / 利润率 / 增速、同业（subIndustry / industry / sector） | 仅美股 |
| `finnhub_get_earnings` | `history`：单标的过去季度 actual vs estimate + surprise（免费 4 季）；`calendar`：日期窗口内财报（免费约 1 个月历史） | 会计口径 Finnhub 未声明（通常非 GAAP） |
| `finnhub_get_recommendations` | 每月 strong-buy / buy / hold / sell / strong-sell 家数（新→旧） | — |
| `finnhub_get_insider_activity` | `transactions`：Form 4/5 逐笔（默认近 90 天）；`sentiment`：月度内部人情绪（MSPR，默认近 365 天） | 单次取数 100 行左右，不保证完整 |
| `finnhub_get_news` | `company`：单标的新闻（标题/来源/时间/摘要/URL，免费约 1 年）；`market`：general / forex / crypto / merger | 聚合新闻，非官方公告 |
| `finnhub_search_symbols` | 公司名 / 代码片段 → 匹配代码（含 `isLikelyUS`） | — |

**坑（实测踩过）**：WorkBuddy 内置 `npx` 是 Node **22.23.4**，而 `@cyanheads/finnhub-mcp-server@0.3.0`（依赖 `@cyanheads/mcp-ts-core`）要求 **Node ≥24**——直接 `npx -y @cyanheads/finnhub-mcp-server` 会报
`SyntaxError: Invalid regular expression: /^(?-i:...)/: Invalid group` 然后进程退出，界面表现为连接失败/红色。
解法就是上面 ②③：**用 Node ≥24 的绝对路径做 `command`**，把 `npm install --prefix` 到固定目录，`args[0]` 指向 `dist/index.js`。

**分工**：行情报价、K 线、资金流、新闻仍以 **Longbridge 为主**；Finnhub 只补它弱/没有的——分析师预期变化、内部人交易、财报 surprise 历史、估值与同业。

**两条调用路径（同一把 key）**：

| 路径 | 入口 | 用在哪 |
|---|---|---|
| MCP（对话） | 上面 7 个 `finnhub_get_*` 工具 | 对话中模型临时查；WorkBuddy 需信任并保持 Node ≥24 |
| 脚本（REST） | `quant-core/scripts/finnhub_client.py`（`check / quote / rec / insider / earnings / company`） | `quant-signals/scripts/expectation.py`（报告「预期与筹码」段）、`scan.py` 单标的美股默认附带 |

```bash
python3 quant-core/scripts/finnhub_client.py check                # key / 连通性
python3 quant-signals/scripts/expectation.py --symbol NVDA.US     # 卖方预期迁移 + 内部人 P/S + 财报 surprise
python3 quant-workflow/scripts/scan.py --symbols NVDA.US          # 末尾自动附「预期与筹码」段（多标的加 --expectation）
```

脚本链路目前只接了 rec / insider / earnings / company 四个接口；新闻仍走 Longbridge + `news_audit.py`，未接 Finnhub news。

## 六、自检与排障

| 现象 | 检查 |
|---|---|
| `doctor.py` 提示 `MCP 金十 / MCP Finnhub` warn | 打开 `~/.workbuddy/mcp.json` 看条目是否在 `mcpServers` 里、字段是否拼对（`doctor.py` 只报「有没有配置」，不打印密钥） |
| 自定义连接器里看不到条目 | 文件名是不是 `~/.workbuddy/mcp.json`（不是 `.mcp.json`）；是否完全退出并重启过 WorkBuddy |
| 条目一直是红色 / 连接失败 | 本地 stdio：`command` 能否执行、入口路径是否存在、Node 是否 ≥24；远程 HTTP：网络能否到 `mcp.jin10.com`、token 是否过期 |
| 工具列表是空的 | 改完配置重启 WorkBuddy；在「自定义连接器」里重新点「信任」 |
| Finnhub 返回 401 | `FINNHUB_API_KEY` 写错 / 没复制完整 / 没重启 |
| Finnhub 返回 403 `not_us_or_paid` | 标的不是美股，或用了免费档不开放的接口 |
| 想确认密钥没泄露 | `git grep -nE "sk-|api[_-]?key" -- . ':!docs'`；密钥只应出现在 `~/.workbuddy/mcp.json`（权限 600） |
