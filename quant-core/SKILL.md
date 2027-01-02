---
name: quant-core
description: 量化底层数据层。提供 Longbridge 数据适配、技术指标（ADX/ATR/Hurst/MACD/布林/唐奇安）、市场交易规则（美股/港股/A股的涨跌停、手数、成本）、数据校验防投毒。当需要取行情数据、算指标、判断涨跌停或校验数据真伪时使用。这是 quant 系列的基础层，其余五个 skill 都直接或间接依赖它。
---

# quant-core · 量化底层

**职责**：数据 + 指标 + 市场规则 + 数据校验。**不做任何交易判断。**

## 何时使用

| 需求 | 入口 |
|---|---|
| 取 K 线 / 报价 / 新闻 | `data_adapter.py` |
| 算 ADX / ATR / RSI / Hurst / 布林 | `indicators.py` |
| A股涨停价 / 港股每手 / 交易成本 | `markets.py` |
| 校验数据真假（防脏数据） | `verify.py` |
| 财经日历 / 7x24 快讯 / 资讯（金十 MCP） | `jin10_client.py` |
| 期权链结构：ATM IV / OI 墙 / Max Pain / GEX 估算（yfinance，无 OPRA 时） | `yf_options.py` |
| 预期修正：EPS 一致预期趋势 / 目标价 / 评级变动（Yahoo） | `yf_estimates.py` |
| 宏观：CBOE VIX 历史 / 国债收益率曲线（无 key） | `macro_client.py` |
| SEC EDGAR：8-K 申报日历 / 财报 XBRL 原值（无 key） | `sec_client.py` |
| 分析师预期趋势 / 内部人交易 / 财报 surprise / 估值与同业（Finnhub） | `finnhub_client.py`（脚本）· 对话中也可调 `finnhub_get_*`（MCP） |

## 核心 API

```python
from _bootstrap import ensure_paths
ensure_paths("core", Path(__file__).parent.parent)

from data_adapter import get_provider, completed_bars
from markets import limit_pct, is_limit_up, round_lot, total_cost_bp

p = get_provider()
df = completed_bars(p.kline("NVDA.US", "day", 300))   # 自动剔除未收盘 K 线

is_limit_up("600519.SH", 110.0, 100.0)               # → True（主板 10% 涨停）
round_lot(250, "600519.SH")                          # → 200（100 股一手）
total_cost_bp("700.HK")                              # → 20.78（港股含双向印花税）
```

## 数据校验（防投毒）

```bash
python3 verify.py --symbol NVDA.US
```

| 检查 | 阈值 |
|---|---|
| OHLC 关系非法 | high < max(open,close) → **高危** |
| 单日跳变 | > 40% |
| 疑似插针 | 振幅 > 6 倍 ATR |
| 零成交量 | 可能停牌 |
| 涨跌停越界 | A股超限制 → **高危** |
| 日期断档 | > 5 天 |
| 数据过期 | > 5 天（仅实时取数时检查） |

跨源校验：kline 收盘 vs quote 现价（容差 2%）。

## 补充数据源（2026-12-29，免费档）

| 脚本 | 数据 | 关键输出 | 边界 |
|---|---|---|---|
| `yf_options.py` | yfinance 期权链 | ATM IV、IV skew、Put/Call OI、OI 墙、Max Pain、净 GEX 估算、Gamma 翻转价 | Yahoo 延迟 ~15 分钟、非官方接口（可能 429）；IV 对低流动性合约不可靠；GEX 是「做市商 long call / short put」假设下的估算，非交易所公布值 |
| `macro_client.py` | CBOE VIX CSV + 美国财政部收益率 CSV | VIX 最新/20 日均/一年分位；1M–30Y 全曲线 + 10y-2y / 10y-3m 利差 | 只覆盖 VIX 与国债收益率；不含 CPI/非农（用金十 `list_calendar`） |
| `sec_client.py` | SEC EDGAR（submissions / XBRL companyfacts） | 近 N 天 8-K 列表（含 item 编号+含义+原文链接）；营收/净利/EPS/经营利润/毛利/资产/现金 的 as-filed 时序 | 只有 SEC 注册主体（美股）；recent 仅 ~1000 条申报；XBRL 原始标签不做归一化；**需联系方式 UA**（见下） |
| `yf_estimates.py` | yfinance（Yahoo） | EPS 一致预期当前 vs 30/90 天、30 天上调/下调家数、目标价均值/中位/区间 vs 现价、近 120 天目标价/评级变动 | 非官方接口、可能缺字段/滞后；仅美股；Finnhub 免费档该 4 个接口 403 的替代 |
| `finnhub_client.py` | Finnhub 免费 API（key 在 `~/.workbuddy/mcp.json` 或 `FINNHUB_API_KEY`） | 分析师评级按月（strong-buy/buy/hold/sell/strong-sell）、内部人 Form 4/5 逐笔 + 月度 MSPR、财报 actual vs estimate（4 季）、公司 profile + 关键估值 + 同业、报价 | **仅美股**、60 次/分；评级按月快照（滞后）；内部人含机械交易；财报口径未声明；免费档 4 季不可回测 |

```bash
python3 yf_options.py --symbol NVDA.US --expiry 2027-01-15   # 期权链结构（--list 看到期日，--json 输出）
python3 macro_client.py all                                   # VIX + 收益率快照
python3 sec_client.py --symbol NVDA.US --facts                # 8-K 日历 + 财报原值
python3 finnhub_client.py check                               # key 是否可用（不打印 key）
python3 finnhub_client.py rec NVDA --limit 6                  # 分析师评级按月
python3 finnhub_client.py insider NVDA --days 90              # 内部人逐笔 + MSPR
python3 finnhub_client.py earnings NVDA                       # 财报 surprise（4 季）
python3 finnhub_client.py company NVDA                        # 估值 + 同业
python3 yf_estimates.py NVDA.US                               # 预期修正（EPS 趋势 / 目标价 / 评级变动）
```

口径说明：
- `yf_options` 是 **OPRA 的替代（非等价）**：能算 GEX/MaxPain 的结构估计，但不是实时报价；
  真要做期权定价/下单，仍需 OPRA（Longbridge 订阅）或 ThetaData/Massive。
- `sec_client` 的 8-K `items` 是 SEC 固定事件编号（2.02 业绩、5.02 高管变动、8.01 其他），不是新闻摘要。
- `macro_client` 的收益率按年下载；跨年需分别取。
- 读 parquet 需要 `pyarrow`（若接入 marketparquet 数据）。
- `sec_client.py` 的 User-Agent 优先级：`SEC_USER_AGENT` 环境变量 → `~/.workbuddy/sec_user_agent`（一行，本机文件不进仓库）→ 默认占位值；建议用真实邮箱（SEC 要求带联系方式，占位值可能被限速）。

```bash
export SEC_USER_AGENT="quant-research you@example.com"     # 推荐写进 ~/.zshenv
# 或者：echo 'quant-research you@example.com' > ~/.workbuddy/sec_user_agent
```

**MCP 补充源**（无脚本，对话里由模型直接调工具；装法 / 排障见 `docs/tools-setup.md`）：

| MCP | 工具 | 补什么 | 边界 |
|---|---|---|---|
| `jin10` | `list_calendar` / `search_flash` / `list_news` … | 本周财经日历、7x24 中文快讯、资讯 | 不含美股个股行情；脚本侧用 `jin10_client.py` |
| `finnhub` | `finnhub_get_recommendations` / `get_insider_activity` / `get_earnings` / `get_company` / `get_news` / `get_quote` / `search_symbols` | 分析师评级趋势、内部人 Form 4/5 + MSPR、财报 actual vs estimate（免费 4 季）+ 日历、估值与同业、公司/市场新闻 | **仅美股**、免费档 60 次/分；**报价/K 线仍以 Longbridge 为准** |

## 三条约束

0. **主源挂了会自动降级（2027-01-02 新增）**：`get_provider()` 默认返回 `FallbackProvider(Longbridge → 东财日线 → yfinance 日线 → 腾讯报价 → 本地日线缓存)`；
   每次降级记入 `data_adapter.fallback_events()`，`run_daily` 报告头与 `scan` 会打「⚠️ 数据源降级」——备用源只有日线、非官方、可能滞后，
   结论按日线口径读；`QUANT_FALLBACK=0` 可关闭。主源成功时会把日线缓存到 `quant-core/output/cache/kline/`，全挂时至少有上一份。
1. **单一数据源只能作为提示，不能作为交易依据**
2. **可疑数据标记而非静默修正**——宁可少用一个点，不用假数据点
3. **取不到就报错**，不编造

## 详细文档

`references/multi-market.md`（多市场数据与规则） · `references/us-market-rules.md`（美股交易规则） · `references/input-guardrails.md`（输入校验）

## 依赖

- 必需：pandas、numpy
- 可选：`yfinance`（`yf_options.py`）；`pyarrow`（读 parquet 数据，如 marketparquet）
- 这是最底层，不依赖其他 quant skill。
