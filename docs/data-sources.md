# 数据源总表（Data Sources）

> 更新：2026-12-29 ｜ 原则：**主数据源只一个（Longbridge），其余是已知边界的补充源**；每个源都写清「能补什么、不能补什么、有哪些坑」。

## 一、已接入

### 主数据源自动降级（2027-01-02 新增）

`get_provider()` 默认是 `FallbackProvider`：**Longbridge 失败 → 东财日线（push2his，前复权 1000 根）→ yfinance 日线 → 腾讯报价（仅 quote，qt.gtimg.cn）→ 本地日线缓存**（`quant-core/output/cache/kline/`，主源成功时自动写）。
- 每次降级记入 `data_adapter.fallback_events()`；`run_daily` 报告头与 `scan` 输出会打「⚠️ 数据源降级 N 次（Longbridge → …）」；
- 备用源只有日线、非官方、可能滞后/限流（实测 2027-01-01 Longbridge 掉线同日 Yahoo 也在限流，腾讯报价仍可用）→ 报告必须按日线口径读；
- 关闭降级：`export QUANT_FALLBACK=0`。

### 主数据源 · Longbridge CLI（必需）

| 能力 | 状态 | 备注 |
|---|---|---|
| 美股 / 港股实时报价 | ✅ | 已订阅 LV1 |
| 日线 / 周线 K 线 | ✅ | 单次上限 **1000 根**（约 4 年）；`kline history` 指定区间报 301607 |
| 15m / 1h 分钟线 | ⚠️ | 只取得到最近 ~1000 根（15m 约 2 个月、1h 约 7 个月），**不能回测** |
| 新闻 + 正文 | ✅ | `news` / `news detail`；英文标题为主 |
| 资金流（分钟级当日累计） | ⚠️ | **只有当日**一条，常见噪音级（占成交额 <1%） |
| 市场情绪温度 | ✅ | 0–100，含历史序列 |
| 期权 PCR / 行权价列表 | ✅ | `options.py`；`--options` 开启 |
| 期权逐合约 IV / OI / GEX | ❌ | 无 OPRA 权限（301604） |
| 财报日历（actual/estimate EPS） | ✅ | `finance-calendar report`，约 8 个季度 |
| 估值 / 机构评级 | ✅ | `valuation` / `institution-rating` |
| 交易日历（含半日市） | ✅ | `trading days`（单次查询 ≤30 天） |
| 13F / 空头持仓 / 指数成分调整日历 | ❌ | 无 |

### 补充源（全部免费 / 已配置）

| 源 | 脚本 | 补什么 | 怎么用 | 边界（必须写进报告） |
|---|---|---|---|---|
| **金十 MCP** `jin10` | `quant-core/scripts/jin10_client.py` + `news_audit.py --jin10` | 本周财经日历（star/actual/consensus/affect）、7x24 中文快讯（覆盖个股）、资讯文章、宏观品种报价（金/油/汇/指数 97 个） | `jin10_client.py calendar --star 3` · `flash NVDA` · `news 关键词` | 行情**不含美股个股**；快讯只有一段话；日历仅当前自然周；token 在本机 `~/.workbuddy/mcp.json`（不进仓库） |
| **Finnhub**（MCP + 脚本） | `quant-core/scripts/finnhub_client.py` + `quant-signals/scripts/expectation.py`；WorkBuddy 对话里也可直接调 `finnhub_get_*` | 分析师评级趋势（按月 buy/hold/sell 家数 + 加权分 + 环比迁移）、内部人交易 Form 4/5 + 月度情绪（MSPR）、财报 history（actual vs estimate + surprise）/ 日历、公司 profile + 估值 + 同业、公司/市场新闻、代码检索 | `expectation.py --symbol NVDA.US`（报告「预期与筹码」段）· `finnhub_client.py rec / insider / earnings / company` · `scan.py` 单标的美股默认附带 | 免费档 **60 次/分钟、仅美股**（国际代码 `.TO` 等报 `not_us_or_paid`）；财报 history 免费仅 4 个季度、calendar 约 1 个月历史；评级按月快照（滞后）；内部人含机械交易且 Form 4 有申报滞后；新闻是聚合源非官方公告（脚本链路未接 news）；**不作为行情主源**（报价/K 线仍用 Longbridge）；key 在本机 `~/.workbuddy/mcp.json`（不进仓库）；MCP 需 Node ≥24，装法见 [`tools-setup.md`](tools-setup.md) |
| **yfinance 期权链** | `quant-core/scripts/yf_options.py` | ATM IV、IV skew、Put/Call OI、OI 墙、Max Pain、净 GEX 估算、Gamma 翻转价 | `yf_options.py --symbol NVDA.US --expiry 2027-01-15` | Yahoo 非官方接口、延迟 ~15 分钟、可能 429；IV 对低流动性合约不可靠；GEX 按「做市商 long call / short put」假设估算，**非交易所公布值**；是 OPRA 的替代（非等价） |
| **yfinance 预期修正** | `quant-core/scripts/yf_estimates.py`（并接入 `expectation.py`） | EPS 一致预期当前 vs 30/90 天前、30 天上调/下调家数、目标价均值/中位/区间 vs 现价、近 120 天目标价/评级变动 | `yf_estimates.py NVDA.US` | Yahoo 非官方、字段可能缺失/滞后；只有美股；目标价常滞后未更新；免费档 Finnhub 的 `eps-estimate / price-target / upgrade-downgrade / revenue-estimate` 实测 **403**，由它代偿 |
| **CBOE VIX 历史** | `quant-core/scripts/macro_client.py` | VIX 日线（1990→今）、20 日均、一年分位 | `macro_client.py vix --days 30` | 仅 VIX；无宏观修订（要 ALFRED 才有 point-in-time） |
| **美国财政部收益率** | `quant-core/scripts/macro_client.py` | 1M–30Y 全曲线日度、10y−2y / 10y−3m 利差 | `macro_client.py yields --year 2026` | 按年下载；跨年要分别取 |
| **SEC EDGAR** | `quant-core/scripts/sec_client.py` | 近 N 天 8-K（item 编号+含义+原文 URL）、10-Q/10-K 清单、XBRL companyfacts（营收/净利/EPS/经营利润/毛利/资产/现金 as-filed 时序） | `sec_client.py --symbol NVDA.US --facts` | 仅 SEC 注册主体；`recent` 约最近 1000 条申报；XBRL 不做归一化；**需带联系方式的 UA**（见下） |

**SEC User-Agent 配置**（SEC 要求；优先级：环境变量 → 本机文件 → 默认占位值）：

```bash
export SEC_USER_AGENT="quant-research you@example.com"        # 推荐写进 ~/.zshenv
echo 'quant-research you@example.com' > ~/.workbuddy/sec_user_agent   # 或本机文件（不进仓库）
```

## 二、评估过、暂未接入

| 源 | 价格 | 评估 | 结论 |
|---|---|---|---|
| **marketparquet** | $79 一次性（+ Keep Current $15/月） | 24,000+ 代码含 ~11,000 退市，2000 起 1m–1d，parquet；实测 2026-12-24 免费日线与 Longbridge 的 NVDA/SPY OHLCV **完全一致**。split-only 复权（不含股息）；as-is 不担保；**全部购买不退**；1min 全量 93GB | 做**严肃宽池回测**时值得买（去幸存者偏差）；个股分析不必 |
| Sharadar（SEP + SF1） | $69/月 或 $499/年 | 同含退市 + point-in-time 基本面 | 需要基本面回测时再考虑 |
| ThetaData Options | 免费 EOD 1 年；$40/月 | 期权 IV/Greeks/OI 逐笔 | 实盘期权定价时替代 yfinance |
| Massive（原 Polygon） | Options Starter $29/月；Advanced $199 | 当前 IV/OI；历史 IV/OI 要 Advanced | 同上 |
| Databento | 新账户 $125 免费额度 | 分钟/逐笔/订单簿 | 做日内前不开 |
| FRED CSV | 免费 | 本机 **多次超时**（DGS10 一次成功、随后 3 次超时） | 暂不用；要宏观序列用 CBOE/财政部替代 |
| Stooq | 免费 | 本机返回 HTML 挑战页 | 不用 |
| akshare | 免费 | 1.20.x 大量接口改名/移除、东财 push2 限流 | 已卸载 |
| Horizon（Thysrael） | 开源 | AI 新闻雷达，非金融专用；需 LLM API key | 不装 |

## 三、当前缺口（按影响排序）

1. **期权实时报价 / 历史 IV、OI、GEX** → 现在只有 yfinance 延迟估算；要精确需 OPRA（Longbridge 订阅）或 ThetaData / Massive
2. **去幸存者偏差的宽池** → 回测只能用手工池（有选择偏差）；marketparquet（$79 一次性）是最便宜解法
3. **分钟 / 逐笔历史** → Longbridge 只有最近 ~1000 根；Databento / marketparquet 可补
4. **基本面历史 / point-in-time** → SEC companyfacts 可做 as-filed 但需自清洗；Sharadar SF1 更省事（Finnhub 免费档只有 4 个季度财报 history，不够回测）
5. **13F / 空头** → SEC 13F 可自己解析；FINRA / Nasdaq short-interest 免费但双月、滞后 7 个交易日（**内部人交易**已由 Finnhub 补上）
6. **指数成分调整日历** → 无结构化接口；靠新闻（`index_event` 词档）+ 人工整理

## 四、补充源怎么装、怎么验

安装步骤、MCP 配置模板（金十 / Finnhub）、Finnhub 的 Node ≥24 坑、自检与排障 → **[`tools-setup.md`](tools-setup.md)**。

- 金十 token、Finnhub key 都只在 `~/.workbuddy/mcp.json`（权限 600）；SEC 邮箱只在 `~/.zshenv` / `~/.workbuddy/sec_user_agent`
- `finnhub_client.py` 直连 REST，读同一把 key（环境变量 `FINNHUB_API_KEY` 可覆盖 `mcp.json` 里的值）
- `python3 quant-workflow/scripts/doctor.py` 的【5】只报「有没有配置」，**不打印密钥**

## 五、取数纪律

- 所有补充源都必须在报告的「数据边界」里写明：延迟 / 快照 / 估算 / 覆盖范围
- 补充源 **只做取数与确定性计算**，判断留给模型（与 `no-data-no-analysis.md` 一致）
- 未在服务器/仓库里硬编码任何 key；金十 token / Finnhub key 只在 `~/.workbuddy/mcp.json`，SEC 邮箱只在 `~/.zshenv` / `~/.workbuddy/sec_user_agent`
- **Finnhub 与 Longbridge 冲突时以 Longbridge 为准**（Finnhub 只补 Longbridge 没有的：分析师预期、内部人、财报 surprise、估值与同业）
