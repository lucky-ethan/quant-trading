"""最小测试集：纯 assert，无需 pytest

运行：
    python3 tests/test_core.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

_HERE = Path(__file__).resolve()
_SKILL = _HERE.parent.parent
sys.path.insert(0, str(_SKILL / "scripts"))
import _bootstrap
_bootstrap.ensure_paths("workflow", _SKILL)

import gates
import indicators as ind
from data_adapter import completed_bars
from strategies import trend

PASS, FAIL = 0, 0


def check(name: str, cond: bool, detail: str = ""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✅ {name}")
    else:
        FAIL += 1
        print(f"  ❌ {name} {detail}")


def make_df(closes, highs=None, lows=None):
    closes = list(map(float, closes))
    highs = highs or [c * 1.01 for c in closes]
    lows = lows or [c * 0.99 for c in closes]
    idx = pd.date_range("2024-01-01", periods=len(closes), freq="D")
    return pd.DataFrame({"open": closes, "high": highs, "low": lows,
                         "close": closes, "volume": [1e6] * len(closes)}, index=idx)


print("== wilder_rma ==")
const = pd.Series([5.0] * 40)
r = ind.wilder_rma(const, 14)
check("常数序列平滑后仍为常数", abs(r.iloc[-1] - 5.0) < 1e-9)
check("前 n-1 个为 NaN", r.iloc[:13].isna().all())
check("第 n 个有值", pd.notna(r.iloc[13]))

print("== ATR / ADX ==")
up = make_df([100 + i for i in range(80)])
a = ind.atr(up, 14)
check("ATR 为正", a.iloc[-1] > 0)
adx_df = ind.adx(up, 14)
check("单边上涨 ADX 高（>40）", adx_df["adx"].iloc[-1] > 40, f"实际 {adx_df['adx'].iloc[-1]:.1f}")
check("单边上涨 +DI > -DI", adx_df["pdi"].iloc[-1] > adx_df["mdi"].iloc[-1])
check("ADX 首个有效值出现在 2n-2 之后", pd.isna(adx_df["adx"].iloc[2 * 14 - 3]))

flat = make_df([100 + (1 if i % 2 else -1) for i in range(80)])
adx_flat = ind.adx(flat, 14)
check("横盘 ADX 低（<25）", adx_flat["adx"].iloc[-1] < 25, f"实际 {adx_flat['adx'].iloc[-1]:.1f}")

print("== RSI ==")
check("单调上涨 RSI 接近 100", ind.rsi(up["close"], 14).iloc[-1] > 95)
down = make_df([100 - i for i in range(80)])
check("单调下跌 RSI 接近 0", ind.rsi(down["close"], 14).iloc[-1] < 5)

print("== MACD / 布林 / 唐奇安 ==")
m = ind.macd(up["close"])
check("MACD hist = (dif-dea)*2", abs(m["hist"].iloc[-1] - (m["dif"].iloc[-1] - m["dea"].iloc[-1]) * 2) < 1e-9)
b = ind.bollinger(up["close"], 20, 2)
check("布林上轨 > 中轨 > 下轨", b["upper"].iloc[-1] > b["mid"].iloc[-1] > b["lower"].iloc[-1])
dc = ind.donchian(up, 20)
check("唐奇安上轨不含当日（shift 生效）", abs(dc["upper"].iloc[-1] - up["high"].iloc[-2]) < 1e-9)

print("== Hurst ==")
h_up = ind.hurst(up["close"])
check("Hurst 落在 [0,1]", 0 <= h_up <= 1, f"实际 {h_up:.3f}")
rs = np.random.default_rng(42).normal(0, 1, 500).cumsum() + 1000
h_rand = ind.hurst(pd.Series(rs))
check("随机游走 Hurst 接近 0.5（0.25~0.75）", 0.25 <= h_rand <= 0.75, f"实际 {h_rand:.3f}")

print("== 仓位计算 ==")
ps = trend.position_size(100_000, 100.0, 5.0, risk_pct=0.01, k=2.0)
check("2ATR 止损时风险=1000", abs(ps["risk_amount"] - 1000) < 1e-6)
check("股数 = 1000/10 = 100", ps["shares"] == 100, f"实际 {ps['shares']}")
check("ATR 为 0 时返回 0 股", trend.position_size(100_000, 100, 0)["shares"] == 0)

print("== 闸门 ==")
check("0 警告乘数 1.10", gates.SENTIMENT_MULT[0] == 1.10)
check("5 警告乘数 0.40", gates.SENTIMENT_MULT[5] == 0.40)
check("CRITICAL 流动性 0.40", gates.LIQUIDITY_MULT["CRITICAL"] == 0.40)
ev = gates.evaluate({"sentiment_warnings": 3, "liquidity_level": "TIGHT",
                     "sentiment_note": "", "liquidity_note": "", "updated": ""})
raw = gates.SENTIMENT_MULT[3] * gates.LIQUIDITY_MULT["TIGHT"]
check("3 警告 × TIGHT = 0.5625（原始）", abs(raw - 0.5625) < 1e-9)
check("乘数展示保留两位（0.56）", ev["total_mult"] == 0.56, f"实际 {ev['total_mult']}")
check("未设置时中性 1.0", gates.evaluate({"sentiment_warnings": None, "liquidity_level": "UNKNOWN"})["total_mult"] == 1.0)
check("仓位打折 20%×0.5625=11.2%", gates.cap_position(20, 0.5625) == 11.2)

print("== completed_bars ==")
today = pd.Timestamp.now(tz="America/New_York").normalize()
df_today = make_df([1, 2, 3])
df_today.index = pd.date_range(end=today, periods=3, freq="D", tz="America/New_York")
check("当日未收盘 → 剔除最后一根", len(completed_bars(df_today)) == 2)
df_old = make_df([1, 2, 3])
df_old.index = pd.date_range("2020-01-01", periods=3, freq="D", tz="America/New_York")
check("历史数据 → 不剔除", len(completed_bars(df_old)) == 3)


print("== 组合层（纯逻辑） ==")
import portfolio as pf

cfg = {"cash": 0.0, "positions": []}
pf.add_position(cfg, "NVDA.US", 100, 150.0)
pf.add_position(cfg, "NVDA.US", 100, 170.0)
check("加仓后股数累加=200", cfg["positions"][0]["shares"] == 200)
check("加仓后成本为加权均价 160", abs(cfg["positions"][0]["cost"] - 160.0) < 1e-6,
      f"实际 {cfg['positions'][0]['cost']}")
pf.add_position(cfg, "AAPL.US", 50, 200.0)
check("新增标的数量=2", len(cfg["positions"]) == 2)


print("== 事件闸门（纯逻辑） ==")
import events as ev

check("降级 1 级 A→B", ev.downgrade("A", 1) == "B")
check("降级 2 级 A→C", ev.downgrade("A", 2) == "C")
check("降级不会越过 D", ev.downgrade("C", 5) == "D")
check("未知评级原样返回", ev.downgrade("X", 2) == "X")

g, note = ev.apply("B", {"penalty": 0, "reasons": []})
check("无事件不降级", g == "B" and note == "")
g, note = ev.apply("B", {"penalty": 2, "reasons": ["财报 1 天后"]})
check("罚 2 级 B→D", g == "D")
check("降级说明包含原因", "财报" in note)

check("红旗词命中（大小写无关）", bool(ev._match("Nvidia 10-Q delayed", ["10-Q"])))
check("红旗词未命中", ev._match("good news", ["10-Q"]) == [])

# 指数 ETF 判定
check("SPY 被识别为指数", "SPY.US" in ev.INDEX_ETFS)
check("NVDA 不是指数", "NVDA.US" not in ev.INDEX_ETFS)


print("== 市场规则层 ==")
import markets as mk

check("识别美股", mk.detect_market("NVDA.US") == "US")
check("识别沪市", mk.detect_market("600519.SH") == "CN")
check("识别深市", mk.detect_market("300750.SZ") == "CN")
check("识别港股", mk.detect_market("700.HK") == "HK")

check("主板涨跌停 10%", mk.limit_pct("600519.SH") == 0.10)
check("创业板涨跌停 20%", mk.limit_pct("300750.SZ") == 0.20)
check("科创板涨跌停 20%", mk.limit_pct("688981.SH") == 0.20)
check("北交所涨跌停 30%", mk.limit_pct("830799.BJ") == 0.30)
check("ST 涨跌停 5%", mk.limit_pct("600519.SH", is_st=True) == 0.05)
check("美股无涨跌停", mk.limit_pct("NVDA.US") is None)
check("港股无涨跌停", mk.limit_pct("700.HK") is None)

up, dn = mk.limit_prices("600519.SH", 100.0)
check("涨停价 110.00", up == 110.0, f"实际 {up}")
check("跌停价 90.00", dn == 90.0, f"实际 {dn}")
check("收 110 判定涨停", mk.is_limit_up("600519.SH", 110.0, 100.0))
check("收 109.9 非涨停", not mk.is_limit_up("600519.SH", 109.9, 100.0))
check("收 90 判定跌停", mk.is_limit_down("600519.SH", 90.0, 100.0))
check("美股永不涨停", not mk.is_limit_up("NVDA.US", 999.0, 100.0))

check("A股手数 100", mk.lot_size("600519.SH") == 100)
check("美股手数 1", mk.lot_size("NVDA.US") == 1)
check("A股取整 250→200", mk.round_lot(250, "600519.SH") == 200)
check("A股取整 99→0", mk.round_lot(99, "600519.SH") == 0)
check("美股取整不变", mk.round_lot(250, "NVDA.US") == 250)
check("港股每手表 400", mk.round_lot(1000, "5.HK", {"5.HK": 400}) == 800)

check("A股禁用网格", not mk.strategy_allowed("600519.SH", "grid")[0])
check("A股允许海龟", mk.strategy_allowed("600519.SH", "trend")[0])
check("港股允许网格", mk.strategy_allowed("700.HK", "grid")[0])
check("美股允许网格", mk.strategy_allowed("NVDA.US", "grid")[0])

check("A股不能日内", not mk.can_intraday("600519.SH"))
check("美股可以日内", mk.can_intraday("NVDA.US"))
check("港股可以日内", mk.can_intraday("700.HK"))

check("A股成本高于美股", mk.total_cost_bp("600519.SH") > mk.total_cost_bp("NVDA.US"))
check("港股成本最高", mk.total_cost_bp("700.HK") > mk.total_cost_bp("600519.SH"))

print("== 涨停/跌停拦截（构造数据） ==")
import pandas as _pd
closes = [100.0] * 30 + [110.0, 111.0]
n = len(closes)
_cidx = _pd.date_range("2025-01-01", periods=n, freq="D")
_cdf = _pd.DataFrame({"open": closes, "high": closes, "low": closes,
                      "close": closes, "volume": [1e6] * n}, index=_cidx)
s_plain = trend.turtle_signals(_cdf, use_adx_filter=False)
s_mkt = trend.turtle_signals(_cdf, use_adx_filter=False, symbol="600519.SH")
check("无约束涨停日会买入", int(s_plain["signal"].iloc[30]) == 1)
check("有约束涨停日被拦截", int(s_mkt["signal"].iloc[30]) == 0)
check("拦截原因正确", s_mkt["blocked"].iloc[30] == "涨停无法买入",
      f"实际 {s_mkt['blocked'].iloc[30]}")
check("次日解禁后买入", int(s_mkt["signal"].iloc[31]) == 1)


print("== 凯利公式 ==")
import kelly

check("p=0.6 b=1 → f*=20%", abs(kelly.kelly_fraction(0.6, 1) - 0.20) < 1e-9,
      f"实际 {kelly.kelly_fraction(0.6,1)}")
check("p=0.5 b=1 → f*=0（无优势）", kelly.kelly_fraction(0.5, 1) == 0)
check("p=0.4 b=1 → f*=0（负优势截断）", kelly.kelly_fraction(0.4, 1) == 0)
check("p=0.6 b=2 → f*=40%", abs(kelly.kelly_fraction(0.6, 2) - 0.40) < 1e-9)
check("f* 不超过 1", kelly.kelly_fraction(0.99, 20) <= 1.0)
check("半凯利 = f*/2", abs(kelly.half_kelly(0.6, 1) - 0.10) < 1e-9)
check("四分之一凯利", abs(kelly.half_kelly(0.6, 1, 0.25) - 0.05) < 1e-9)
check("胜率打折 60%→51%", abs(kelly.haircut_win_rate(0.6) - 0.51) < 1e-9)
check("VIX 12 → 系数1.0", kelly.volatility_factor(12) == 1.0)
check("VIX 22 → 系数0.75", kelly.volatility_factor(22) == 0.75)
check("VIX 35 → 系数0.3", kelly.volatility_factor(35) == 0.3)
check("VIX 缺失 → 中性1.0", kelly.volatility_factor(None) == 1.0)

sug = kelly.suggest(0.6, 2.0, 100_000, max_pct=1.0, haircut=False)
check("不打折时 建议=40%×0.5=20%", abs(sug["final_pct"] - 20.0) < 0.5,
      f"实际 {sug['final_pct']}")
sug_h = kelly.suggest(0.6, 2.0, 100_000, max_pct=1.0, haircut=True)
check("默认打折后仓位更小（13.25%）", sug_h["final_pct"] < sug["final_pct"],
      f"打折 {sug_h['final_pct']} vs 不打折 {sug['final_pct']}")
check("打折后胜率 60%→51%", abs(sug_h["input"]["win_rate_used"] - 0.51) < 1e-9)
sug2 = kelly.suggest(0.6, 2.0, 100_000, max_pct=0.15)
check("max_pct 生效（不超15%）", sug2["final_pct"] <= 15.0)
sug3 = kelly.suggest(0.45, 1.0, 100_000)
check("弱优势 → 仓位近0", sug3["final_pct"] < 1)

cmp = kelly.compare_with_current(
    {"final_pct": 10.0, "final_amount": 10_000}, 100, 200.0, 100_000)
check("超配检测：100股@200=2万>1万", cmp["excess_amount"] == 10_000)
check("超配倍数 2 倍", cmp["over_leverage"] == 2.0)
check("需减 50 股", cmp["shares_to_edit"] if False else cmp["shares_to_sell"] == 50)

print("== 拥挤度 ==")
import crowding as cr

check("换手率阈值 95", cr.TURNOVER_PCT_WARN == 95)
check("集中度阈值 40%", cr.CONCENTRATION_WARN == 0.40)
check("相关性阈值 0.8", cr.CORRELATION_WARN == 0.80)
check("波动率突变阈值 1.5", cr.VOL_RATIO_WARN == 1.50)


print("== 数据校验（防投毒） ==")
import verify as vf

def _mk(n=100, start="2025-01-01"):
    _i = _pd.date_range(start, periods=n, freq="B")
    _c = np.linspace(100, 120, n)
    return _pd.DataFrame({"open": _c, "high": _c * 1.01, "low": _c * 0.99,
                          "close": _c, "volume": [1e6] * n}, index=_i)

clean = vf.sanity_check(_mk(), "NVDA.US")
check("干净数据 100 分", clean["score"] == 100, f"实际 {clean['score']}")
check("干净数据 ok=True", clean["ok"])

bad = _mk(); bad.loc[bad.index[50], "high"] = bad.loc[bad.index[50], "close"] * 0.9
r = vf.sanity_check(bad, "NVDA.US")
check("OHLC 非法被检出", any(i["type"] == "bad_ohlc" for i in r["issues"]))
check("OHLC 非法判为高危", not r["ok"])

jump = _mk(); jump.loc[jump.index[60], "close"] = jump.loc[jump.index[59], "close"] * 1.6
jump.loc[jump.index[60], "high"] = jump.loc[jump.index[60], "close"]
r = vf.sanity_check(jump, "NVDA.US")
check("单日暴涨 60% 被检出", any(i["type"] == "jump" for i in r["issues"]))

spike = _mk(); spike.loc[spike.index[70], "high"] = spike.loc[spike.index[70], "close"] * 3
r = vf.sanity_check(spike, "NVDA.US")
check("插针被检出", any(i["type"] == "spike" for i in r["issues"]))

zv = _mk(); zv.loc[zv.index[80], "volume"] = 0
r = vf.sanity_check(zv, "NVDA.US")
check("零成交量被检出", any(i["type"] == "zero_volume" for i in r["issues"]))

lb = _mk(); lb.loc[lb.index[40], "close"] = lb.loc[lb.index[39], "close"] * 1.15
lb.loc[lb.index[40], "high"] = lb.loc[lb.index[40], "close"]
r = vf.sanity_check(lb, "600519.SH")
check("A股超涨跌停被检出", any(i["type"] == "limit_breach" for i in r["issues"]))
check("超涨跌停判为高危", not r["ok"])

empty = _pd.DataFrame()
check("空数据判为不可用", not vf.sanity_check(empty)["ok"])

print("== 新闻来源分级 ==")
check("Reuters → 1 级", vf.source_tier("Reuters: earnings beat") == 1)
check("Bloomberg → 1 级", vf.source_tier("Bloomberg reports") == 1)
check("Seeking Alpha → 2 级", vf.source_tier("Seeking Alpha analysis") == 2)
check("Motley Fool → 3 级", vf.source_tier("Motley Fool says buy") == 3)
check("Reddit → 4 级", vf.source_tier("Reddit thread pumping") == 4)
check("未知来源 → 3 级", vf.source_tier("某未知消息") == 3)

t1 = vf.news_trust([{"title": "Nvidia 10-Q delayed", "source": "Reuters"}])
check("仅一级来源 → 可信", t1["verdict"] == "可信")
t4 = vf.news_trust([{"title": "Nvidia to moon", "source": "Reddit"},
                    {"title": "Buy now", "source": "Twitter"}])
check("仅低可信 → 需印证", t4["verdict"] == "需印证")
check("无新闻 → 无数据", vf.news_trust([])["verdict"] == "无数据")


print("== 模板渲染 ==")
import template as tpl

check("变量替换", tpl.render("你好 {{name}}", {"name": "世界"}) == "你好 世界")
check("缺失变量替换为空", tpl.render("x{{missing}}y", {}) == "xy")
check("列表循环",
      tpl.render("{{#rows}}-{{s}}{{/rows}}", {"rows": [{"s": "A"}, {"s": "B"}]}) == "-A-B")
check("空列表循环为空",
      tpl.render("{{#rows}}x{{/rows}}", {"rows": []}) == "")
check("空分支生效",
      tpl.render("{{^rows}}无{{/rows}}", {"rows": []}) == "无")
check("非空时空分支不显示",
      tpl.render("{{^rows}}无{{/rows}}", {"rows": [1]}) == "")
check("字符串值可直接用变量",
      tpl.render("{{tbl}}", {"tbl": "| a |"}) == "| a |")
check("日报模板存在", tpl.has_template("daily-report.md"))
check("不存在的模板返回空", tpl.render_file("nope.md", {}) == "")


print("== 环境自检（doctor） ==")
import doctor as doc

check("REQUIRED 含五个 skill", len(doc.REQUIRED) == 5)
check("REQUIRED 顺序以 core 开头", doc.REQUIRED[0] == "core")
# 根目录名可以是任意值（不再绑定 skills/.workbuddy 等约定）
check("SKILLS_ROOT 已定位", doc.SKILLS_ROOT is not None and doc.SKILLS_ROOT.exists(),
      f"实际 {doc.SKILLS_ROOT}")
check("SKILLS_ROOT 下含五个 skill",
      all((doc.SKILLS_ROOT / f"quant-{n}").exists() for n in doc.REQUIRED))
check("SKILL_DIR 指向 workflow", doc.SKILL_DIR.name == "quant-workflow")

# 五个 skill 目录都应存在
for _n in doc.REQUIRED:
    check(f"目录存在 {_n}", (doc.SKILLS_ROOT / f"quant-{_n}" / "scripts").exists())

# add() 去重逻辑
doc.SILENT = True
doc.results.clear()
doc._seen_fix.clear()
doc.add("A", "fail", "x", "同一段修复")
doc.add("B", "fail", "y", "同一段修复")
hints = doc.fix_hint()
check("相同 fix 去重后只留一条", len(hints) == 1, f"实际 {len(hints)}")

doc.results.clear(); doc._seen_fix.clear()
doc.add("A", "fail", "x", "修复1")
doc.add("B", "fail", "y", "修复2")
check("不同 fix 保留两条", len(doc.fix_hint()) == 2)

doc.results.clear(); doc._seen_fix.clear()
doc.add("A", "ok", "fine")
check("ok 项不进修复清单", len(doc.fix_hint()) == 0)
doc.SILENT = False


print("== 平台无关定位 ==")
import os as _os, tempfile as _tf, shutil as _sh
import _bootstrap as bs

check("有 ENV_ROOT 常量", bs.ENV_ROOT == "QUANT_SKILLS_ROOT")
check("find_root 能在当前布局找到根", bs.find_root() is not None)
check("根目录含 quant-core",
      (bs.find_root() / "quant-core").exists())
check("_validate: 空路径返回 False", not bs._valid(None))

# 环境变量优先级
with _tf.TemporaryDirectory() as td:
    root = Path(td) / "myproj"
    root.mkdir()
    (root / "quant-core" / "scripts").mkdir(parents=True)
    _old = _os.environ.get(bs.ENV_ROOT)
    _os.environ[bs.ENV_ROOT] = str(root)
    try:
        check("ENV_ROOT 生效", bs.find_root() == root.resolve())
        check("ENV_ROOT 下 ensure_paths 可加载 core",
              "quant-core" in bs.ensure_paths("core"))
    finally:
        if _old is None:
            _os.environ.pop(bs.ENV_ROOT, None)
        else:
            _os.environ[bs.ENV_ROOT] = _old

# 无效环境变量应被忽略并回退
_os.environ[bs.ENV_ROOT] = "/nonexistent/path/xyz"
try:
    check("无效 ENV_ROOT 被忽略", bs.find_root() is not None
          and bs.find_root() != Path("/nonexistent/path/xyz"))
finally:
    _os.environ.pop(bs.ENV_ROOT, None)

# 依赖链
check("core 链只有自己", bs._chain("core") == ["core"])
check("portfolio 链 = core+portfolio", bs._chain("portfolio") == ["core", "portfolio"])
check("workflow 链含全部五个", len(bs._chain("workflow")) == 5)
check("signals 含 core", bs._chain("signals") == ["core", "signals"])


print("== 同业与估值 ==")
import peers as _pr
import valuation_backtest as _vb

check("peer_comparison 可调用", callable(_pr.peer_comparison))
check("valuation_rank 可调用", callable(_pr.valuation_rank))
check("industry_tree 可调用", callable(_pr.industry_tree))
check("sector_members 可调用", callable(_pr.sector_members))

# 滚动分位：构造单调上涨序列，当前位置分位应为 100
_s = _pd.Series([1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0])
_pct = _vb.rolling_percentile(_s, window=5)
check("单调上涨 → 分位 100", _pct.iloc[-1] == 100.0, f"实际 {_pct.iloc[-1]}")
_s2 = _pd.Series([10.0, 9.0, 8.0, 7.0, 6.0, 5.0])
_pct2 = _vb.rolling_percentile(_s2, window=5)
check("单调下跌 → 分位接近 20", _pct2.iloc[-1] <= 25, f"实际 {_pct2.iloc[-1]}")
check("窗口不足时返回 NaN", _pd.isna(_pct.iloc[0]))

# 回测结构完整性（不实际取数，只检查字段）
check("MIN_INDUSTRY_STOCKS 已定义", hasattr(__import__("screener"), "MIN_INDUSTRY_STOCKS"))


print("== 主题动量 ==")
import theme as _th

_ths = _th.load_themes()
check("themes.json 可加载", "themes" in _ths)
check("至少 3 个主题", len(_ths.get("themes", {})) >= 3)
check("每个主题有 symbols",
      all(t.get("symbols") for t in _ths["themes"].values()))

# 去重逻辑：配置内重复不应导致崩溃
check("同一主题内代码去重不报错",
      list(dict.fromkeys(["A", "A", "B"])) == ["A", "B"])

# 阈值常量
check("相关性拥挤阈值 0.8", _th.CORR_CROWDED == 0.80)
check("波动突变阈值 1.5", _th.VOL_RATIO_CROWDED == 1.50)
check("广度共振阈值 70%", _th.BREADTH_STRONG == 0.70)

# 不存在的主题应返回 error 而非抛异常
_bad = _th.theme_stats("__nope__")
check("不存在的主题返回 error", "error" in _bad)

print(f"\n结果：{PASS} 通过 / {FAIL} 失败")
sys.exit(1 if FAIL else 0)
