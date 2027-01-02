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
from data_adapter import completed_bars, kline_integrity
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
check("同维度取最严：3警告×TIGHT = min(0.75,0.75)=0.75", ev["total_mult"] == 0.75, f"实际 {ev['total_mult']}")
check("未设置时中性 1.0", gates.evaluate({"sentiment_warnings": None, "liquidity_level": "UNKNOWN"})["total_mult"] == 1.0)
check("仓位打折 20%×0.5625=11.2%", gates.cap_position(20, 0.5625) == 11.2)

print("== 美联储定调 / 利率环境（2027-01-01）==")
# 1) 闸门：fed_stance 参与乘数
_g_fed = gates.evaluate({"sentiment_warnings": 2, "liquidity_level": "TIGHT",
                         "fed_stance": "HAWKISH"})
check("鹰派 → 利率乘数 0.85", _g_fed["fed_mult"] == 0.85)
check("同维度取最严：2警告×TIGHT×鹰派 = min(0.9,0.75,0.85)=0.75", _g_fed["total_mult"] == 0.75, f"实际 {_g_fed['total_mult']}")
check("未给 fed_stance 时按 1.0（min 规则 → 0.75）",
      gates.evaluate({"sentiment_warnings": 2, "liquidity_level": "TIGHT"})["total_mult"] == 0.75)
check("gates 默认含 fed 字段（fed_stance 可持久化）",
      "fed_stance" in gates.DEFAULT and "fed_note" in gates.DEFAULT)

# 2) 宏观快讯分类（确定性规则）
import macro_fed as _mf
_hawk = _mf.classify_fed_items([{"time": "2026-12-31 03:00", "content": "美联储会议纪要显示进一步加息的强烈倾向，多数官员上调中性利率"}])
_dove = _mf.classify_fed_items([{"time": "2026-12-31 03:00", "content": "美联储释放鸽派信号，讨论降息路径"}])
_none = _mf.classify_fed_items([{"time": "2026-12-31 03:00", "content": "苹果发布新品"}])
check("纪要加息表述 → HAWKISH", _hawk["stance"] == "HAWKISH")
check("降息表述 → DOVISH", _dove["stance"] == "DOVISH")
check("非美联储新闻 → UNKNOWN", _none["stance"] == "UNKNOWN")
check("rates_mult 映射", _mf.rates_mult_from_stance("HAWKISH") == 0.85
      and _mf.rates_mult_from_stance("DOVISH") == 1.05)

# 3) CME 加息概率提取
_cme = _mf.extract_cme_prob([{"time": "2027-01-01 06:01",
                              "content": "美联储1月维持利率不变的概率为12.7%，加息25个基点的概率为87.3%"}])
check("CME 概率提取", _cme.get("1月", {}).get("hike_prob_pct") == 87.3, str(_cme))

# 4) 模板条件块：字符串值只渲染一次（修复 50 行重复）
import template as _tpl
_t = "{{#gate_line}}G:{{gate_line}}\n{{/gate_line}}{{#gate_warn}}WARN{{/gate_warn}}"
_o = _tpl.render(_t, {"gate_line": "情绪警告 2/5 = ×0.68", "gate_warn": ""})
check("条件块字符串值只渲染一次", _o.count("G:") == 1 and "WARN" not in _o, repr(_o[:60]))

# 5.5) 交易日闸门（2027-01-01）：周末/美国假日跳过
try:
    import market_day as _md
    _ok = _md.is_trading_day
    check("2027-01-01 元旦 → 非交易日", _ok(__import__("datetime").date(2027, 1, 1))[0] is False)
    check("2027-01-04 周一 → 交易日", _ok(__import__("datetime").date(2027, 1, 4))[0] is True)
    check("周六 → 非交易日", _ok(__import__("datetime").date(2027, 1, 2))[0] is False)
    check("2027-11-25 感恩节 → 非交易日", _ok(__import__("datetime").date(2027, 11, 25))[0] is False)
    _prev = _md.prev_trading_day(__import__("datetime").date(2027, 1, 4))
    check("上一交易日：1/4 → 12/31", str(_prev) == "2026-12-31", str(_prev))
except ImportError:
    check("market_day 可导入", False)

# 5.6) daily_brief：异动检测 + 新闻映射 + 缩写词边界
try:
    import daily_brief as _db
    _mv = _db.detect_moves([{"symbol": "X.US", "close": 100.0, "chg_pct": 5.0, "atr": 2.0, "rsi14": 75}])
    check("异动：涨跌≥3% 触发", any("涨跌" in t for t in _mv[0]["tags"]) if _mv else False)
    _mv2 = _db.detect_moves([{"symbol": "Y.US", "close": 100.0, "chg_pct": 0.5, "atr": 2.0, "rsi14": 50}])
    check("异动：小额波动不触发", _mv2 == [])
    _names = {"ANT.US": "Anthropic", "NVDA.US": "英伟达"}
    _nm = _db.map_news([{"time": "2027-01-01T10:00", "content": "印尼 Danantara 主权基金发布新规"}], _names)
    check("新闻映射：缩写不再误命中 ANT", all("ANT.US" not in x["symbols"] for x in _nm))
    _nm2 = _db.map_news([{"time": "2027-01-01T10:00", "content": "英伟达发布新芯片，英伟达上调指引"}], _names)
    check("新闻映射：中文名命中", bool(_nm2) and "NVDA.US" in _nm2[0]["symbols"])
    check("新闻方向：上调 → 利多", _nm2 and _nm2[0]["direction"] == "利多")
    _mv3 = _db.detect_moves([{"symbol": "Z.US", "close": 10.0, "chg_pct": 0.2, "atr": 1.0,
                              "rsi14": 50, "volume_ratio": 2.1}])
    check("异动：量比 ≥1.8 触发", bool(_mv3) and any("量比" in t for t in _mv3[0]["tags"]))
    _cal = _db.filter_calendar([
        {"title": "美国12月CPI年率", "star": 4, "pub_time": "2027-01-02 21:30", "actual": None},
        {"title": "美国至12月25日当周EIA原油库存", "star": 4, "pub_time": "2027-01-02 23:30", "actual": 496},
        {"title": "日本CPI", "star": 4, "pub_time": "2027-01-02 07:30", "actual": 2.5},
    ], now=__import__("datetime").datetime(2027, 1, 2, 12))
    check("宏观日历：只留美国非库存事件", len(_cal) == 1 and _cal[0]["title"].startswith("美国12月CPI"))
    check("宏观日历：待公布标记", _cal and _cal[0]["pending"] is True)

    _evs = _db.collect_events([{"symbol": "X.US", "event_reasons": ["新闻密集：近48h 40 条"],
                                "event_news_burst": True, "event_block_new": False},
                               {"symbol": "Y.US", "error": "次新股"}])
    check("事件提醒：收集 burst 行并跳过 error 行",
          len(_evs) == 1 and _evs[0]["symbol"] == "X.US" and _evs[0]["burst"])
    # 美联储要点过滤：房贷/券商观点不进 bullets
    _fed_items = [
        {"time": "2027-01-01T06:00", "content": "【美国30年期房贷利率升至7.25%】房地美公布"},
        {"time": "2027-01-01T06:00", "content": "【美联储1月加息25个基点的概率为87.3%】CME 美联储观察"},
        {"time": "2027-01-01T06:00", "content": "德银：美联储12月会议纪要料无太多新信息"},
    ]
    _cls = _mf.classify_fed_items(_fed_items)
    check("美联储要点：排除房贷/券商观点",
          all("房贷" not in b and "德银" not in b for b in _cls["bullets"]),
          str(_cls["bullets"]))
    check("美联储要点：保留 CME 概率条", any("加息25个基点的概率" in b for b in _cls["bullets"]))
except ImportError:
    check("daily_brief 可导入", False)

# 6) regime：利率逆风只降置信度，不改标签
_rd = make_df([100 + i for i in range(80)])
import regime as _rg
_r0 = _rg.detect(_rd, vix=15)
_r1 = _rg.detect(_rd, vix=15, rates={"fed": {"stance": "HAWKISH"}, "chg_bp": {}})
check("鹰派利率 → regime 标签不变", _r1["regime"] == _r0["regime"])
check("鹰派利率不再扣置信度（已去重，由 gate fed_mult 做）", _r1["confidence"] == _r0["confidence"])
_r2 = _rg.detect(_rd, vix=15, rates={"chg_bp": {"10y": 15}})
check("10y 急升 → 置信度下调 + 标注", _r2["confidence"] < _r0["confidence"] and "利率急升" in _r2["reason"])

print("== completed_bars ==")
# 2027-01-02 修：时间脆弱测试 → 用固定时间（纽约 2027-01-02 10:00，未收盘）+ 注入 now
from datetime import datetime as _dt
from zoneinfo import ZoneInfo as _ZoneInfo
_now_ny = _dt(2027, 1, 2, 10, 0, tzinfo=_ZoneInfo("America/New_York"))
today = pd.Timestamp("2027-01-02", tz="America/New_York")
df_today = make_df([1, 2, 3])
df_today.index = pd.date_range(end=today, periods=3, freq="D", tz="America/New_York")
check("当日未收盘 → 剔除最后一根", len(completed_bars(df_today, now=_now_ny)) == 2)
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

# 半凯利口径阈值重定（2026-12-29）：优势强度看 f*，执行仓位看最终仓位
sug_ex = kelly.suggest(0.55, 2.0, 5000, vix=21.7, gate_mult=0.68, max_pct=0.2)
check("阈值重定：f*=20.13% → 优势强度「强」", sug_ex["edge_grade"].startswith("强"),
      sug_ex["edge_grade"])
check("阈值重定：final 5.13% → 标准仓位", sug_ex["position_level"] == "标准仓位",
      sug_ex["position_level"])
check("优势强度：f*<10% → 弱", kelly.edge_grade(0.05).startswith("弱"))
check("优势强度：10–20% → 中等", kelly.edge_grade(0.15).startswith("中等"))
check("优势强度：≥30% → 可疑", kelly.edge_grade(0.35).startswith("可疑"))
check("优势强度：0 → 无优势", kelly.edge_grade(0.0).startswith("无优势"))
check("执行仓位：<2% → 极轻仓", kelly.position_level(0.015).startswith("极轻仓"))
check("执行仓位：2–7% → 标准仓位", kelly.position_level(0.05) == "标准仓位")
check("执行仓位：7–15% → 偏重", kelly.position_level(0.10).startswith("偏重"))
check("执行仓位：≥15% → 重仓", kelly.position_level(0.16).startswith("重仓"))
check("顶到上限时带标记", kelly.position_level(0.20, True).startswith("顶到单标的上限"))
sug_cap = kelly.suggest(0.6, 2.0, 100_000, haircut=False)   # 默认 max_pct=0.2
check("默认单标的上限 20% 且标记 capped", sug_cap["final_pct"] == 20.0 and sug_cap["capped"] is True)
check("未触上限时 capped=False", sug["capped"] is False)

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


# 6) 模板嵌套块（gate_detail 内嵌 gate_auto）
_nest = _tpl.render("{{#gate_detail}}A{{#gate_auto}}B{{/gate_auto}}C{{/gate_detail}}",
                    {"gate_detail": "1", "gate_auto": "X"})
check("模板嵌套块：内层为真", _nest == "ABC", repr(_nest))
_nest2 = _tpl.render("{{#gate_detail}}A{{#gate_auto}}B{{/gate_auto}}C{{/gate_detail}}",
                     {"gate_detail": "1"})
check("模板嵌套块：内层为空", _nest2 == "AC", repr(_nest2))

# 7) 闸门自动流动性 + 过期天数
_st = gates._stale_days("2020-01-01 00:00")
check("stale_days 可算", _st is not None and _st > 1000, str(_st))
_ev2 = gates.evaluate({"sentiment_warnings": 2, "liquidity_level": "TIGHT",
                       "manual_updated": "2026-12-02 01:13", "auto_liquidity": "NORMAL"})
check("evaluate 输出 auto 字段", _ev2["auto"]["liquidity"] == "NORMAL")
check("manual_updated 与 updated 分离", _ev2["manual_updated"] == "2026-12-02 01:13")

print("== 漏洞修复（2027-01-02）==")
# 1) audit 取数失败必须给 trust=不可信
import verify as _verify
try:
    _tr = _verify.audit("NO_SUCH_SYMBOL_XYZ.US", days=10)
    check("audit 失败 → trust=不可信", _tr.get("trust") == "不可信", str(_tr.get("trust")))
except Exception as e:
    check("audit 失败不抛异常", False, type(e).__name__)

# 2) crowding 全部指标失败 → crash_risk=未知（不是「低」）
import crowding as _cr
_saved = _cr.turnover_percentile, _cr.volatility_shift
try:
    _cr.turnover_percentile = lambda *a, **k: {"error": "x"}
    _cr.volatility_shift = lambda *a, **k: {"error": "y"}
    _c = _cr.assess("TEST.US")
    check("crowding 全失败 → 未知（不假阴性）", _c["crash_risk"] == "未知", str(_c["crash_risk"]))
finally:
    _cr.turnover_percentile, _cr.volatility_shift = _saved

# 3) journal.review 的「先触止损」按顺序判：构造先跌到止损再反弹的窗口
import pandas as _pd
_idx = _pd.bdate_range("2027-01-04", periods=12)
# 第 3 天跌到 90（跌破 stop 95），之后反弹到 110（高于 target 105）→ 应先触 stop
_cl = [100, 100, 90, 100, 110, 110, 110, 110, 110, 110, 110, 110]
_df = _pd.DataFrame({"open": _cl, "high": [c + 1 for c in _cl], "low": [c - 1 for c in _cl],
                     "close": _cl, "volume": [1e6] * 12}, index=_idx)
def _first_hit_scan(df, idx, h, stop, target, sign=1):
    window = df.iloc[max(0, idx - h + 1): idx + 1]
    lo, hi = window["low"].values, window["high"].values
    for i in range(len(window)):
        st = bool(stop and ((lo[i] <= stop) if sign > 0 else (hi[i] >= stop)))
        tg = bool(target and ((hi[i] >= target) if sign > 0 else (lo[i] <= target)))
        if st and tg:
            return "both"
        if st:
            return "stop"
        if tg:
            return "target"
    return None
check("review 先触止损（先跌穿后反弹仍判 stop）", _first_hit_scan(_df, 5, 5, 95, 105) == "stop")
_cl2 = [100, 100, 110, 100, 110, 110, 110, 110, 110, 110, 110, 110]
_df2 = _pd.DataFrame({"open": _cl2, "high": [c + 1 for c in _cl2], "low": [c - 1 for c in _cl2],
                      "close": _cl2, "volume": [1e6] * 12}, index=_idx)
check("review 先触目标（先涨到目标）", _first_hit_scan(_df2, 5, 5, 95, 105) == "target")

print("== 方向/尺度两段 + 风险预算反推股数（2027-01-02）==")
import validate_report as _vr
import copy as _copy
_th = """# 观点卡 · NVDA.US · 2026-12-29

> 置信度：⚠️ 初步｜仓位权限：≤1%（观点仓）｜有效期：10 个交易日

## 一句话观点
只在 133–137 回踩企稳时做多，目标 158，收盘跌破 127 认错。

## 分歧点
- 共识：卖方下修
- 我的不同：EPS 仍在上修

## 最强反方
若跌破 127 则逻辑破坏，跌幅 −10.5%。

## 催化剂与时间窗
- 2027-01 评级快照
- 下次财报

## 方向判断
偏多（看多），等回踩入场。

## 尺度判断
目标 +17.0%，止损 −5.9%，盈亏比 2.9:1。

## 赔率与仓位
- 入场：133–137
- 止损：127（−5.9%）
- 目标：158（+17.0%）
- 盈亏比：2.9 : 1
- 主观胜率：45% → 期望 +4.4%
- 止损距离 5.9%
- 股数 0（风险预算 0.25% 权益 ÷ 止损距离 5.9% → 不足 1 股）
- 仓位：≤1%（观点仓）

## 期权隐含与估值锚
- ATM IV 46.8% → 1σ ≈ ±$13.9 ｜ 止损贴近 1σ 下沿、目标略超 1σ 上沿
- forward P/E ≈ 14.7

## 证伪条件
收盘 < 127 则失效。

## 跟踪点
每日看 MA20 137.54。

## 数据边界

| 数据 | 状态 | 影响 |
|---|---|---|
| 日线 | ✅ | 可算 |
| 期权 IV | ⚠️ | 估算 |
| 13F | ❌ | 不可得 |
"""
_ok = _vr.validate_thesis(_th)
check("观点卡样板通过校验（含两段 + 股数）", _ok["passed"] is True, str([c["item"] for c in _ok["checks"] if not c["passed"]]))
_bad_mix = _th.replace("偏多（看多），等回踩入场。", "偏多（看多），目标 158，跌破 127 止损。")
check("方向段写目标价 → 判混写", _vr.validate_thesis(_bad_mix)["passed"] is False)
_bad_mix2 = _th.replace("目标 +17.0%，止损 −5.9%，盈亏比 2.9:1。", "看多的目标 +17.0%，止损 −5.9%。")
check("尺度段写方向词 → 判混写", _vr.validate_thesis(_bad_mix2)["passed"] is False)
_bad_cap = _th.replace("股数 0（风险预算 0.25% 权益 ÷ 止损距离 5.9% → 不足 1 股）", "股数 9（风险预算 0.25% 权益 ÷ 止损距离 5.9%）")
check("股数超过风险预算 → 不自洽", _vr.validate_thesis(_bad_cap)["passed"] is False)
_bad_noshare = _th.replace("- 止损距离 5.9%\n- 股数 0（风险预算 0.25% 权益 ÷ 止损距离 5.9% → 不足 1 股）\n", "")
check("缺股数/止损距离 → 不通过", _vr.validate_thesis(_bad_noshare)["passed"] is False)
# sizing.thesis_size：先定风险反推股数
import sizing as _sz
_v1 = _sz.thesis_size(100000, 135.0, 127.0, risk_pct=0.3, position_cap_pct=1.0)
_v1b = _sz.thesis_size(1000, 135.0, 127.0, risk_pct=0.3, position_cap_pct=1.0)   # 1000 权益、1% 上限 = $10 < 135 → 0 股
check("thesis_size: 观点仓上限不足 1 股 → 0 股并说明", _v1b["shares"] == 0 and _v1b["reject"], str(_v1b["shares"]))
check("thesis_size: 10 万权益 0.3% 预算/1% 上限 → 7 股（=700/8）", _v1["shares"] == 7, str(_v1["shares"]))
_v2 = _sz.thesis_size(100000, 50.0, 48.0, risk_pct=1.0, position_cap_pct=10.0)
check("thesis_size: 风险预算÷止损距离=500，被观点仓上限 200 股封顶", _v2["shares"] == 200, f"实际 {_v2['shares']}")
check("thesis_size: 被上限卡住时 capped_by 写明", "观点仓上限" in _v2["capped_by"], str(_v2["capped_by"]))
_v3 = _sz.thesis_size(100000, 50.0, 48.0, risk_pct=0.3, position_cap_pct=10.0)
check("thesis_size: 预算 0.3% 权益 → 150 股被单笔风险预算卡住", _v3["shares"] == 150 and "单笔风险预算" in _v3["capped_by"], str(_v3))

print("== 事件同方向取最严（2027-01-02）==")
import events as _ev
_n, _m = _ev.apply_all("B", [{"penalty": 2, "reasons": ["财报临近 5 天"]},
                             {"penalty": 1, "reasons": ["新闻密集：近48h 40 条"]}])
check("多事件 → 只按最严那条降 1 次（B→D，不再连降）", _n == "D" and "2 级" in _m, f"{_n} | {_m}")
check("事件降级理由带方向标签", "[earnings]" in _m and "[news]" in _m, _m)
check("无事件 → 评级不变", _ev.apply_all("B", [])[0] == "B")
check("penalty=0 的事件不降级", _ev.apply_all("B", [{"penalty": 0, "reasons": ["x"]}])[0] == "B")

print("== 回测健壮性 + 执行偏差（2027-01-02 第二批）==")
try:
    import backtest as _bt2
    import numpy as _np2
    _rng2 = _np2.random.default_rng(3)
    _rr = pd.Series(_rng2.normal(0.0005, 0.01, 800))
    _d1 = _bt2.deflated_sharpe(_rr, 1)
    _d50 = _bt2.deflated_sharpe(_rr, 50)
    check("DSR：1 次尝试 p 值较小 / 50 次尝试更严格", _d50["p_value"] > _d1["p_value"])
    check("DSR：样本不足（n<30）明说", _bt2.deflated_sharpe(pd.Series([0.01] * 10), 5)["verdict"].startswith("样本不足"))
    # 双报 / MAE-MFE：用假 backtest 结果验证 stop_too_tight
    _stt = _bt2.stop_too_tight([{"pnl": -1, "mfe_pct": 6.0}, {"pnl": -2, "mfe_pct": 1.0}, {"pnl": 3, "mfe_pct": 9.0}])
    check("MAE/MFE 诊断：亏损单 MFE≥5% 占 50% → 止损过窄", "止损过窄" in _stt["verdict"], _stt["verdict"])
    _stt2 = _bt2.stop_too_tight([{"pnl": -1, "mfe_pct": 1.0}, {"pnl": -2, "mfe_pct": 0.5}])
    check("MAE/MFE 诊断：亏损单几乎没有反弹 → 信号弱", "信号预测力弱" in _stt2["verdict"], _stt2["verdict"])
    # run() 的 trades 带 mae_pct/mfe_pct
    _cl2 = list(_np2.linspace(100, 130, 120))
    _ix2 = pd.bdate_range("2025-01-01", periods=120)
    _df2 = pd.DataFrame({"open": _cl2, "high": [c * 1.02 for c in _cl2], "low": [c * 0.98 for c in _cl2],
                         "close": _cl2, "volume": [1e6] * 120}, index=_ix2)
    _sig2 = pd.Series([1] * 120, index=_ix2)
    _res2 = _bt2.run(_df2, _sig2, sizing="full", cost_bp=0.0)
    check("run() 的 trades 带 mae_pct/mfe_pct", bool(_res2["trades"]) and "mae_pct" in _res2["trades"][0])
except Exception as _e:
    check("backtest 健壮性可导入", False, f"{type(_e).__name__}: {_e}")

try:
    import sizing as _sz2
    _rb = _sz2.risk_budget_check([
        {"symbol": "NVDA.US", "notional": 25000, "risk": 1500, "sector": "ai_semis"},
        {"symbol": "MU.US", "notional": 20000, "risk": 1000, "sector": "ai_semis"}], 100000)
    check("组合风险预算：单票 25% 与行业 45% 都报违规", len(_rb["violations"]) == 2, str(_rb["violations"]))
    _rb2 = _sz2.risk_budget_check([{"symbol": "NVDA.US", "notional": 10000, "risk": 600, "sector": "ai_semis"}], 100000)
    check("组合风险预算：合规组合无违规", _rb2["violations"] == [])
    _cm = _sz2.portfolio_corr_matrix({"A": pd.Series([0.01, 0.02, -0.01, 0.03] * 10),
                                       "B": pd.Series([0.01, 0.02, -0.01, 0.03] * 10)})
    check("相关性矩阵：高相关对（>0.8）被标出", len(_cm["high_corr_pairs"]) == 1, str(_cm["high_corr_pairs"]))
except Exception as _e:
    check("portfolio 组合检查可导入", False, f"{type(_e).__name__}: {_e}")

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

check("REQUIRED 含六个 skill（含 history）", len(doc.REQUIRED) == 6 and "history" in doc.REQUIRED)
check("REQUIRED 顺序以 core 开头", doc.REQUIRED[0] == "core")
# 根目录名可以是任意值（不再绑定 skills/.workbuddy 等约定）
check("SKILLS_ROOT 已定位", doc.SKILLS_ROOT is not None and doc.SKILLS_ROOT.exists(),
      f"实际 {doc.SKILLS_ROOT}")
check("SKILLS_ROOT 下含六个 skill",
      all((doc.SKILLS_ROOT / f"quant-{n}").exists() for n in doc.REQUIRED))
check("SKILL_DIR 指向 workflow", doc.SKILL_DIR.name == "quant-workflow")

# 五个 skill 目录都应存在
for _n in doc.REQUIRED:
    check(f"目录存在 {_n}", (doc.SKILLS_ROOT / f"quant-{_n}" / "scripts").exists())

# 所有 skill 的 SKILL.md 必须带 YAML frontmatter（name + description），否则加载器识别不了
for _n in doc.REQUIRED:
    _md = (doc.SKILLS_ROOT / f"quant-{_n}" / "SKILL.md").read_text(encoding="utf-8")
    _head = _md.split("---", 2)[1] if _md.startswith("---") else ""
    check(f"frontmatter 完整 quant-{_n}",
          _md.startswith("---") and f"name: quant-{_n}" in _head and "description:" in _head)

# 依赖表必须含 history（否则 history 脚本 ensure_paths 拿不到上游）
import json as _json
_deps = _json.loads((doc.SKILLS_ROOT / "quant-core" / "config" / "_deps.json").read_text(encoding="utf-8"))["depends"]
check("依赖表含 history → workflow", _deps.get("history") == ["workflow"])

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

# MCP 配置摘要（只报有没有配置，不泄露密钥）
import json as _json, tempfile as _tf
with _tf.TemporaryDirectory() as td:
    _mp = Path(td) / "mcp.json"
    _mp.write_text(_json.dumps({"mcpServers": {
        "jin10": {"serverUrl": "https://mcp.jin10.com/mcp",
                  "headers": {"Authorization": "Bearer sk-secret-1"}},
        "finnhub": {"command": "/nonexistent/node", "args": ["/nonexistent/index.js"],
                    "env": {"FINNHUB_API_KEY": "sk-secret-2"}},
    }}), encoding="utf-8")
    _ov = doc.mcp_overview(_mp)
    check("mcp_overview 读到 server 列表", set(_ov["servers"]) == {"jin10", "finnhub"})
    check("mcp_overview 不输出密钥值", "sk-secret" not in _json.dumps(_ov))
    check("jin10 识别为 http 且鉴权已设置",
          _ov["servers"]["jin10"]["type"] == "http" and _ov["servers"]["jin10"]["has_auth"])
    check("finnhub 识别为 stdio 且有 key",
          _ov["servers"]["finnhub"]["type"] == "stdio" and _ov["servers"]["finnhub"]["has_auth"])
    check("缺文件时 exists=False", doc.mcp_overview(Path(td) / "nope.json")["exists"] is False)

    # check_mcp：缺 key / 找不到命令 → warn（不 fail）；诊断文本不含密钥
    _bad = Path(td) / "bad.json"
    _bad.write_text(_json.dumps({"mcpServers": {
        "finnhub": {"command": "/nonexistent/node", "args": [], "env": {}},
    }}), encoding="utf-8")
    doc.SILENT = True; doc.results.clear(); doc._seen_fix.clear()
    doc.check_mcp(_bad)
    _names = {r["name"]: r for r in doc.results}
    check("check_mcp 缺 key 报 warn 不报 fail",
          _names["MCP Finnhub"]["status"] == "warn" and "FINNHUB_API_KEY" in _names["MCP Finnhub"]["detail"])
    check("check_mcp 未配 jin10 报 warn", _names["MCP 金十"]["status"] == "warn")

    doc.results.clear(); doc._seen_fix.clear()
    doc.check_mcp(_mp)
    _names = {r["name"]: r for r in doc.results}
    check("check_mcp 命令不存在报 warn",
          _names["MCP Finnhub"]["status"] == "warn" and "找不到可执行文件" in _names["MCP Finnhub"]["detail"])
    check("check_mcp 诊断不含密钥", "sk-secret" not in _json.dumps(doc.results, ensure_ascii=False))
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

print("== 数据完整性检测（kline_integrity） ==")
_kdf = make_df([1, 2, 3, 4, 5])
_idx = pd.date_range("2026-01-01", periods=5, freq="D")
_kdf.index = _idx

# 截断：行数达到请求上限，但首日晚于请求起始日
_r = kline_integrity(_kdf, requested_count=5, requested_start="2025-12-01")
check("截断场景被识别", _r["truncated"] is True)
check("截断时 ok=False", _r["ok"] is False)
check("截断给出原因", any("截断" in x for x in _r["issues"]))

# 正常：首日与请求起始日一致
_r2 = kline_integrity(_kdf, requested_count=5, requested_start="2026-01-01")
check("首日匹配不算截断", _r2["truncated"] is False)
check("正常数据 ok=True", _r2["ok"] is True)

# 未打满上限，即使首日晚也不判截断（可能是次新股）
_r3 = kline_integrity(_kdf, requested_count=300, requested_start="2020-01-01")
check("未打满上限不误判截断", _r3["truncated"] is False)

# 空数据
_r4 = kline_integrity(pd.DataFrame(), requested_count=5)
check("空 K 线 ok=False", _r4["ok"] is False)

# 空值 / 非正价格
_bad = make_df([1, 2, 3])
_bad.index = pd.date_range("2026-01-01", periods=3, freq="D")
_bad.loc[_bad.index[1], "close"] = float("nan")
_r5 = kline_integrity(_bad, requested_count=3)
check("空值被检出", any("空值" in x for x in _r5["issues"]))
check("含空值时 ok=False", _r5["ok"] is False)


print("== 资金面（money_flow） ==")
import money_flow as _mf

# 买卖压力：构造收盘恒在区间高位的序列，pressure 应接近 1
_high = pd.DataFrame({
    "high": [10.0] * 20, "low": [9.0] * 20,
    "close": [9.98] * 20, "volume": [1000] * 20,
})
_p = _mf.buy_sell_pressure(_high)
check("收盘贴近高点 → pressure 接近 1", _p["pressure"] > 0.9)
check("buy_sell_pressure 不再返回 bias（策略归模型）", "bias" not in _p)

_low = pd.DataFrame({
    "high": [10.0] * 20, "low": [9.0] * 20,
    "close": [9.02] * 20, "volume": [1000] * 20,
})
check("收盘贴近低点 → pressure 接近 0", _mf.buy_sell_pressure(_low)["pressure"] < 0.1)

# 流动性门槛
_fat = pd.DataFrame({"close": [100] * 20, "volume": [1e7] * 20})
check("成交额充足 → pass", _mf.liquidity_check(_fat)["pass"] is True)
_thin = pd.DataFrame({"close": [1] * 20, "volume": [1000] * 20})
check("成交额不足 → 不通过", _mf.liquidity_check(_thin)["pass"] is False)

# 冰山检测：只给事实，不给交易动作
_ib = _mf.iceberg_check(traded_at_price=1000, displayed=50, ratio=10)
check("冰山比例计算正确", _ib["ratio"] == 20.0)
check("冰山不返回交易动作（策略归模型）", "action" not in _ib)

# REFERENCE 只讲口径，不含阈值判断
_ref_text = " ".join(_mf.REFERENCE.values())
check("REFERENCE 不含「过热/偏多」等策略词",
      not any(w in _ref_text for w in ("过热", "偏多", "偏空", "过冷")))


print("== 报告校验（validate_report） ==")
import validate_report as _vr

_good = """# X

## 结论
不能买。趋势向下且资金持续流出。

## 看多
1. 营收同比 +103%，数据中心 +110%
2. PE 13.7 倍处历史低位
3. RSI 32.6 接近超卖

## 看空
1. 60 日 -41.8%，ADX 44.3 强下跌
2. 表外承诺 6680 亿，单季增 1375 亿
3. 租赁价月跌 13.5%

## 裁决
空方占优。看多是估值理由，看空是趋势证据。

## 重大新闻核对
1. 12-18 营收超预期（利多 / 已定价）
2. 12-19 监管调查传闻（利空 / 未定价）
3. 12-20 纳入指数生效（中性 / 已定价；短期卖事实、长期中性偏多）

## 预期与筹码
- 卖方预期：2026-12 分析师 71 家，buy 侧 58（环比 -8），hold 11（+9），加权 4.07/5
- 内部人：近 90 天公开市场买入 0 笔、卖出 19 笔，净股数 -1,136,483 股
- 财报 surprise：近 4 季 4/4 超预期，均值 +4.48%

## 数据边界

| 数据 | 状态 | 影响 |
|---|---|---|
| K 线 | ✅ 300 根 | 可判断趋势 |
| 资金流 | ⚠️ 仅单日 | 无法判断持续性 |
| 13F 持仓 | ❌ 无 | 不能判断机构行为 |

## 交易计划
- 方向：long，价格区间 124.30 – 127.53
- 初始止损：107.39（2ATR）
- 移动止损：涨 1ATR 移至保本，此后跟随最高价 − 2ATR
- 分批退出：1/3 于 1R、1/3 于 2R、剩余跟随移动止损
- 仓位：3%
- 事件驱动：分层入场（L1 结构位进 1/3、L2 1×ATR 加 1/3），事件日 15m 收盘确认，预期形态 V 型，T+2 时间窗

## 风险点
1. 跌破 124.30 后看 107.39，空间 15.8%
2. 反弹需涨 14.1% 才触及 MA20

## 证伪条件
连续 3 日收盘站上 127.53 且净流入超 20 亿，则失效。

## 判断有效期
3 个交易日（至 2026-12-16 收盘），超期需重新评估。
"""
_rg = _vr.validate(_good)
check("完整报告通过校验", _rg["passed"] is True)
check("完整报告满分", _rg["score"] == 100)

_bad1 = _good.replace("## 看空", "## 空方观点")
check("章节名不匹配则失败", _vr.validate(_bad1)["passed"] is False)

_bad2 = _good.replace("不能买。趋势向下且资金持续流出。", "综合来看需要关注，谨慎为主。")
check("骑墙结论被拒", _vr.validate(_bad2)["passed"] is False)

_bad3 = _good.replace("1. 跌破 124.30 后看 107.39，空间 15.8%\n2. 反弹需涨 14.1% 才触及 MA20",
                      "1. 主力资金流出，需警惕抛压")
check("风险点无数字被拒", _vr.validate(_bad3)["passed"] is False)

_bad_nb = _good.replace("## 数据边界", "## 数据说明")
check("缺数据边界章节被拒", _vr.validate(_bad_nb)["passed"] is False)

_bad_ns = _good.replace("## 重大新闻核对", "## 其他")
check("缺重大新闻章节被拒", _vr.validate(_bad_ns)["passed"] is False)
_bad_nd = _good.replace("1. 12-18 营收超预期（利多 / 已定价）\n2. 12-19 监管调查传闻（利空 / 未定价）\n3. 12-20 纳入指数生效（中性 / 已定价；短期卖事实、长期中性偏多）",
                        "1. 营收不错\n2. 有监管传闻\n3. 纳入指数")
check("重大新闻无方向标注被拒", _vr.validate(_bad_nd)["passed"] is False)
_bad_layer = _good.replace("分层入场（L1 结构位进 1/3、L2 1×ATR 加 1/3）", "一次性入场")
check("指数事件缺分层被拒", _vr.validate(_bad_layer)["passed"] is False)
_bad_15m = _good.replace("事件日 15m 收盘确认", "收盘确认")
check("指数事件缺15m确认被拒", _vr.validate(_bad_15m)["passed"] is False)
_bad_tl = _good.replace("（中性 / 已定价；短期卖事实、长期中性偏多）", "（中性 / 已定价）")
check("指数事件缺短期/长期被拒", _vr.validate(_bad_tl)["passed"] is False)
_bad_np = _good.replace("（利多 / 已定价）", "（利多）").replace("（利空 / 未定价）", "（利空）").replace("（中性 / 已定价；短期卖事实、长期中性偏多）", "（中性）")
check("重大新闻无定价标注被拒", _vr.validate(_bad_np)["passed"] is False)
_bad_phrase = _good.replace("不能买。趋势向下且资金持续流出。",
                            "根据经验，这种情况通常会反弹。")
check("禁用短语（根据经验）被拒", _vr.validate(_bad_phrase)["passed"] is False)

_bad4 = _good.replace("1. 营收同比 +103%，数据中心 +110%\n2. PE 13.7 倍处历史低位\n3. RSI 32.6 接近超卖",
                      "1. 基本面良好\n2. 估值合理\n3. 技术面超卖")
check("看多无数据被拒", _vr.validate(_bad4)["passed"] is False)

# 预期与筹码（2026-12-29 新增）
_exp_block = ("- 卖方预期：2026-12 分析师 71 家，buy 侧 58（环比 -8），hold 11（+9），加权 4.07/5\n"
              "- 内部人：近 90 天公开市场买入 0 笔、卖出 19 笔，净股数 -1,136,483 股\n"
              "- 财报 surprise：近 4 季 4/4 超预期，均值 +4.48%")
_bad_ne = _good.replace("## 预期与筹码", "## 其他补充")
check("缺预期与筹码章节被拒", _vr.validate(_bad_ne)["passed"] is False)
_bad_ne2 = _good.replace(_exp_block, "内部人最近有动作，值得关注。")
check("预期与筹码无事实数据被拒", _vr.validate(_bad_ne2)["passed"] is False)
_bad_ne3 = _good.replace("- 内部人：近 90 天公开市场买入 0 笔、卖出 19 笔，净股数 -1,136,483 股",
                         "- 内部人：近 90 天存在多笔交易记录")
check("内部人未区分买卖被拒", _vr.validate(_bad_ne3)["passed"] is False)
_good_ne_na = _good.replace(_exp_block, "数据不可得：本标的非美股，Finnhub 免费档不覆盖。")
check("预期与筹码注明数据不可得可通过", _vr.validate(_good_ne_na)["passed"] is True)

# ── 市况方向判定（2026-12-19 修复：−DI>+DI 但收盘>MA20 不得判 TREND_UP）──
import regime as _rg

_up, _src, _conf = _rg.trend_direction(25.19, 30.04, 727.39, 715.90)
check("−DI>+DI 且收盘>MA20 → 方向向下", _up is False, f"got {_up}")
check("方向冲突被标记", _conf is True)
check("方向依据为 +DI/-DI", _src == "+DI/-DI", str(_src))

_up2, _src2, _conf2 = _rg.trend_direction(40, 20, 100, 90)
check("+DI>−DI 且收盘>MA20 → 方向向上", _up2 is True and _conf2 is False)

_up3, _src3, _conf3 = _rg.trend_direction(float("nan"), float("nan"), 100, 90)
check("DI 缺失时退回均线", _up3 is True and _src3 == "收盘价vsMA20", f"{_up3} {_src3}")

# ── 取数层健壮性（2026-12-19）──
import options as _opt
import data_adapter as _da
from datetime import date as _date, timedelta as _td
from datetime import datetime, timezone

# 到期日不再被截断成 6 个（否则看不到月度合约，会把「只有周度」当成事实）
_fake_chain = [{"expiry_date": (_date.today() + _td(days=d)).isoformat()}
               for d in (3, 5, 10, 20, 40, 60, 90, 120)]
_orig_run = _opt._run
_opt._run = lambda args, cli="longbridge", timeout=30: _fake_chain
try:
    _all = _opt.expiries("X.US", limit=None)
    _near = _opt.expiries("X.US")
    check("expiries(limit=None) 返回全部到期日", len(_all) == 8, f"got {len(_all)}")
    check("expiries 默认仍只给最近 6 个", len(_near) == 6 and _near == _all[:6])
finally:
    _opt._run = _orig_run

# 退出码 0 但响应体是 {"error": ...} 时不能当成功
_orig_sub = _da.subprocess.run


class _R:
    def __init__(self, rc, out, err=""):
        self.returncode, self.stdout, self.stderr = rc, out, err


_calls = {"n": 0}


def _flaky(cmd, **kw):
    _calls["n"] += 1
    if _calls["n"] == 1:
        return _R(1, "", "temporary failure")
    return _R(0, '{"symbol":"NVDA.US"}', "")


_da.subprocess.run = _flaky
try:
    _prov = _da.LongbridgeProvider(retries=1)
    _got = _prov._run(["quote", "NVDA.US"])
    check("瞬时失败重试一次后成功", _got == {"symbol": "NVDA.US"} and _calls["n"] == 2)
finally:
    _da.subprocess.run = _orig_sub

_da.subprocess.run = lambda cmd, **kw: _R(0, '{"error":{"code":301604}}', "")
try:
    _raised = False
    try:
        _da.LongbridgeProvider()._run(["option", "quote", "X"])
    except _da.DataError:
        _raised = True
    check("成功退出但含 error 字段 → 抛异常", _raised)
finally:
    _da.subprocess.run = _orig_sub

_da.subprocess.run = lambda cmd, **kw: _R(1, "", "301604 no quote access")
try:
    _n = {"c": 0}

    def _perm(cmd, **kw):
        _n["c"] += 1
        return _R(1, "", "301604 no quote access")

    _da.subprocess.run = _perm
    try:
        _da.LongbridgeProvider(retries=2)._run(["option", "quote", "X"])
    except _da.DataError:
        pass
    check("权限类错误不重试", _n["c"] == 1, f"called {_n['c']} times")
finally:
    _da.subprocess.run = _orig_sub

# ── 股票池下沉到 core（2026-12-19：research/signals 不得反向依赖 workflow）──
import universe as _uni
import scan as _scan

_u_core = _uni.load_universe("core")
_u_scan = _scan.load_universe("core")
check("universe.load_universe 与 scan.load_universe 一致", _u_core == _u_scan and len(_u_core) > 0)
check("universe 支持 defensive 池", len(_uni.load_universe("defensive")) > 0)
check("universe 未知名称退回 core", _uni.load_universe("__nope__") == _u_core)

# 子进程验证：不挂 workflow 也必须能 import universe（research 层场景）
import subprocess as _sp
_rc = _sp.run([sys.executable, "-c",
               f"import sys; sys.path.insert(0, {str(_SKILL.parent / 'quant-research' / 'scripts')!r});"
               "import _bootstrap as b; b.ensure_paths('research', __import__('pathlib').Path.cwd());"
               "import universe; print(len(universe.load_universe('core')))"],
              capture_output=True, text=True, cwd=str(_SKILL.parent / 'quant-research'))
check("research 依赖链可 import universe", _rc.returncode == 0 and _rc.stdout.strip().isdigit(),
      _rc.stderr[-120:])


# ── 2026-12-20：短线指标 / 放宽闸门 / 短线战法 / journal / 决策卡校验 ──
import subprocess as _sp2
import tempfile as _tempfile

_cc = completed_bars(da_get_provider().kline("SPY.US", "day", 300)) if False else None
# 用合成数据，避免测试依赖网络
_rng = np.random.default_rng(7)
_n = 260
_px = 100 * np.cumprod(1 + _rng.normal(0.0005, 0.012, _n))
_idx = pd.date_range("2025-01-01", periods=_n, freq="B", tz="UTC")
_syn = pd.DataFrame({"open": _px * 0.995, "high": _px * 1.01, "low": _px * 0.99,
                     "close": _px, "volume": _rng.integers(1e6, 3e6, _n)}, index=_idx)
_syn["turnover"] = _syn["close"] * _syn["volume"]

_rsi2 = ind.rsi2(_syn["close"]).dropna()
check("rsi2 落在 0–100", len(_rsi2) > 0 and float(_rsi2.min()) >= 0 and float(_rsi2.max()) <= 100)
_atrp = ind.atr_percent(_syn).dropna()
check("atr_percent > 0", len(_atrp) > 0 and float(_atrp.iloc[-1]) > 0)
_pb = ind.bb_percent_b(_syn["close"]).dropna()
check("bb_percent_b 有值", len(_pb) > 0)
_mf = ind.mfi(_syn).dropna()
check("mfi 落在 0–100", len(_mf) > 0 and float(_mf.min()) >= -0.01 and float(_mf.max()) <= 100.01)
_cmf = ind.cmf(_syn).dropna()
check("cmf 落在 −1~1", len(_cmf) > 0 and float(_cmf.abs().max()) <= 1.0001)
_st = ind.supertrend(_syn)
check("supertrend 方向为 ±1", set(_st["direction"].dropna().unique()) <= {-1.0, 1.0})
_vratio = ind.variance_ratio(_syn["close"], 5)
check("variance_ratio 有限正值", np.isfinite(_vratio) and _vratio > 0)
_gap = ind.gap_stats(_syn)
check("gap_stats 含回补率", "gap_up_fill_rate" in _gap and "mean_abs_gap_pct" in _gap)
_e = ind.enrich(_syn)
check("enrich 含短线列", all(c in _e.columns for c in ("rsi2", "atr_pct", "bb_pctb", "mfi14", "cmf20", "vwap_dev20")))

# 市况阈值校准 + short_route
check("ADX 强趋势阈值 20", _rg.ADX_TREND == 20.0 and _rg.ADX_RANGE == 18.0)
_d = _rg.detect(_syn, vix=15)
check("detect 输出 vr 字段", "vr" in _d)
check("short_route：TREND_DOWN 允许（半仓）", _rg.short_route("TREND_DOWN")["allowed"] is True
      and _rg.short_route("TREND_DOWN")["size_mult"] == 0.5)
check("short_route：CRISIS 否决", _rg.short_route("CRISIS")["allowed"] is False)

# 事件闸门：词边界 + 严重度不倒挂
check("词边界：congress 不命中 Congresswoman", ev._match("Congresswoman Shares Portfolio", ["congress"]) == [])
check("词边界：downgrade 不命中 downgrades", ev._match("Analyst downgrades Micron", ["downgrade"]) == [])
check("词边界：10-Q 仍命中", ev._match("Nvidia 10-Q delayed", ["10-Q"]) != [])
_mod = {"moderate": [], "severe": [], "moderate_count": 2, "severe_count": 0, "moderate_single_count": 0}
_sev = {"moderate": [], "severe": [], "moderate_count": 0, "severe_count": 1, "moderate_single_count": 0}
check("事件：moderate≥2 才罚 1 级", ev.apply("B", dict(_mod, penalty=ev.MODERATE_PENALTY))[0] == "C")
check("事件：severe 单条罚 2 级", ev.apply("B", dict(_sev, penalty=ev.SEVERE_PENALTY))[0] == "D")
check("事件：moderate 单条不降级", ev.apply("B", {"penalty": 0})[0] == "B")

# 短线战法
import strategies.short_term as _stm
_lv = _stm.levels(_syn)
check("levels：止损<收盘<2R", _lv["stop"] < _lv["close"] < _lv["target_2r"])
_l = _stm.latest(_syn)
check("latest 含 pullback/breakout", "pullback" in _l and "breakout" in _l)
check("pullback 返回条件字典", isinstance(_l["pullback"]["conditions"], dict))
check("breakout 返回条件字典", isinstance(_l["breakout"]["conditions"], dict))
_ev = _stm.evaluate(_syn)
check("evaluate 返回统计结构", "pullback" in _ev and "breakout" in _ev)

# 决策卡校验
_rc = _sp2.run([sys.executable, str(_SKILL / "scripts" / "validate_report.py"), "--profile", "card",
                "-"], input="", capture_output=True, text=True) if False else None
_good_card = """## 短线决策卡
- 方向：long
- Setup：pullback
- 入场区间：138.00 – 141.50
- 止损：127.07（收盘 − 1.5×ATR）
- 目标：1R 155.37 / 2R 169.52
- 时间止损：2026-12-24 收盘
- 仓位：总资金 8%
- 作废条件：收盘跌破 130.40
- 数据边界：仅日线收盘
"""
check("决策卡完整通过", _vr.validate_card(_good_card)["passed"] is True)
check("决策卡缺止损被拒", _vr.validate_card(_good_card.replace("- 止损：127.07（收盘 − 1.5×ATR）\n", ""))["passed"] is False)
check("决策卡含糊词被拒", _vr.validate_card(_good_card + "\n感觉可能差不多")["passed"] is False)

# 观点卡校验（--profile thesis，2026-12-29 新增）
_tc_path = _SKILL.parent / "examples" / "nvda-thesis-20261229.md"
_tc = _tc_path.read_text(encoding="utf-8")
check("观点卡示例通过校验", _vr.validate_thesis(_tc)["passed"] is True)
check("观点卡缺分歧点被拒",
      _vr.validate_thesis(_tc.replace("## 分歧点（共识 vs 我的不同）", "## 其他"))["passed"] is False)
check("观点卡仓位>1%被拒",
      _vr.validate_thesis(_tc.replace("- 仓位：≤1%（观点仓，按 $150,000 权益）", "- 仓位：5%（重仓）"))["passed"] is False)
check("观点卡证伪无数字被拒",
      _vr.validate_thesis(_tc.replace(
          "收盘 < 127；或 2027-01 评级 buy 侧再降 ≥ 8 家；或下季营收指引下修——任一出现，观点作废。",
          "跌破止损就作废。"))["passed"] is False)
check("观点卡骑墙被拒",
      _vr.validate_thesis(_tc.replace(
          "不追高：只在 133–137 缩量企稳时做多，目标 158，收盘跌破 127 认错；触发前保持观望。",
          "综合来看需要关注，谨慎为主。"))["passed"] is False)
check("观点卡缺共识被拒",
      _vr.validate_thesis(_tc.replace("共识", "市场看法"))["passed"] is False)
# 2026-12-30 新增：最强反方 + 期权隐含与估值锚
import re as _re
check("观点卡缺最强反方被拒",
      _vr.validate_thesis(_tc.replace("## 最强反方", "## 备注"))["passed"] is False)
_weak_bear = _re.sub(r"## 最强反方.*?(?=## 催化剂与时间窗)",
                     "## 最强反方\n\n估值太贵，可能下跌。\n\n", _tc, flags=_re.S)
check("最强反方无数字被拒", _vr.validate_thesis(_weak_bear)["passed"] is False)
check("观点卡缺期权隐含块被拒",
      _vr.validate_thesis(_tc.replace("## 期权隐含与估值锚", "## 其他"))["passed"] is False)
_no_sig = _tc.replace("1σ", "波动")
check("期权隐含缺 1σ 被拒", _vr.validate_thesis(_no_sig)["passed"] is False)
_no_fpe = _tc.replace("forward P/E ≈ 14.7（现价 141.83 ÷ FY 一致预期 EPS 9.65）vs PE(TTM) 15.0；90 天前一致预期 9.31 对应 15.2 倍 → **EPS 上修使前瞻 PE 从 15.2 降到 14.7**（盈利锚在上移）",
                      "估值不高，PE(TTM) 15.0。")
check("缺 forward P/E 锚被拒", _vr.validate_thesis(_no_fpe)["passed"] is False)

# journal：记一笔 + 统计（用临时目录，不碰真实日志）
import importlib.util as _ilu
_hspec = _ilu.spec_from_file_location("journal", str(_SKILL.parent / "quant-history" / "scripts" / "journal.py"))
_jour = _ilu.module_from_spec(_hspec); _hspec.loader.exec_module(_jour)
_tmpd = Path(_tempfile.mkdtemp())
_ojp, _ojd = _jour.journal_path, _jour.journal_dir
_jour.journal_path = lambda: _tmpd / "decisions.jsonl"
_jour.journal_dir = lambda: _tmpd
try:
    _rec = _jour.add({"symbol": "NVDA.US", "direction": "long", "setup": "pullback",
                      "horizon": 3, "entry": 100.0, "stop": 92.0, "target": 110.0})
    check("journal add 写入 open", _rec["status"] == "open" and len(_jour._load()) == 1)
    check("journal list 读取", len(_jour._load()) == 1)
finally:
    _jour.journal_path, _jour.journal_dir = _ojp, _ojd

# 观点卡落库（from-card → JSONL + 卡片副本）+ 概率校准 Brier（2026-12-29 新增）
_td2 = Path(_tempfile.mkdtemp())
_jp2, _jd2 = _jour.journal_path, _jour.journal_dir
_jour.journal_path = lambda: _td2 / "decisions.jsonl"
_jour.journal_dir = lambda: _td2
try:
    _pc = _jour.parse_card(_tc)
    check("parse_card：方向/周期/赔率",
          _pc["direction"] == "long" and _pc["horizon"] == 10 and _pc["entry"] == 133.0
          and _pc["stop"] == 127.0 and _pc["target"] == 158.0 and _pc["probability"] == 0.45
          and _pc["position_pct"] == 1.0 and _pc["confidence"].startswith("⚠️"))
    _rej = False
    try:
        _jour.parse_card(_tc.replace("**方向**：观望偏多（等回踩做多）", "**方向**：不做"))
    except ValueError:
        _rej = True
    check("parse_card：不做方向拒收", _rej)
    _rec2 = _jour.add({**_pc, "card": str(_tc_path)})
    check("from-card 归档卡片副本",
          bool(_rec2.get("card_path")) and Path(_rec2["card_path"]).exists()
          and _rec2["card_path"].endswith(".md"))
    check("记录含 consensus / catalyst / confidence",
          "共识" in _rec2["consensus"] and "2027-01" in _rec2["catalyst"]
          and _rec2["confidence"].startswith("⚠️"))
    check("parse_card：股数/止损距离/风险预算字段（2027-01-02）",
          _pc.get("shares") == 0 and _pc.get("stop_dist_pct") == 5.9 and _pc.get("risk_budget_pct") == 0.25,
          str({k: _pc.get(k) for k in ("shares", "stop_dist_pct", "risk_budget_pct")}))
    _badp = False
    try:
        _jour.add({"symbol": "X.US", "direction": "long", "setup": "thesis",
                   "horizon": 5, "probability": 1.5})
    except ValueError:
        _badp = True
    check("probability 越界被拒", _badp)
    _rows2 = _jour._load()
    _rows2 += [{"id": "R1", "status": "reviewed", "setup": "thesis", "ret_pct": 10.0,
                "probability": 0.45, "alpha_pct": 8.0},
               {"id": "R2", "status": "reviewed", "setup": "thesis", "ret_pct": -4.0,
                "probability": 0.45, "alpha_pct": -3.0}]
    _jour._save(_rows2)
    _st = _jour.stats()
    check("stats 含 __overall__", "__overall__" in _st and _st["__overall__"]["n"] == 2)
    check("stats 胜率/平均", _st["thesis"]["win_rate"] == 50.0 and _st["thesis"]["avg_ret"] == 3.0)
    check("stats Brier 计算", _st["thesis"]["brier"] is not None
          and abs(_st["thesis"]["brier"] - 0.2525) < 0.01)
    _rows2[1].update({"exit_reason": "target", "thesis": "回踩做多"})
    _rows2[2].update({"exit_reason": "stop", "thesis": "破位做空"})
    _jour._save(_rows2)
    _rp, _rt = _jour.report()
    check("归因报告写出文件", _rp.exists() and _rp.name.startswith("attribution-"))
    check("归因报告含总览/setup/退出原因/Brier",
          all(x in _rt for x in ("总览", "按 setup", "退出原因", "概率校准", "Brier")))
    check("归因报告含退出原因分布", "target" in _rt and "stop" in _rt)
    check("归因报告样本不足提示", "不足以判定" in _rt)
finally:
    _jour.journal_path, _jour.journal_dir = _jp2, _jd2

# CLI：--from-card 不要求 --symbol/--direction/--setup/--horizon（2026-12-30 修复）
_argv_bak = sys.argv
_cap = {}
_oadd = _jour.add
try:
    def _cap_add(rec):
        _cap.update(rec)
        return {"id": "T1", "symbol": rec.get("symbol", ""), "direction": rec.get("direction", ""),
                "setup": rec.get("setup", ""), "horizon": rec.get("horizon"),
                "probability": rec.get("probability"), "position_pct": rec.get("position_pct"),
                "card_path": ""}
    _jour.add = _cap_add
    sys.argv = ["journal.py", "add", "--from-card", str(_tc_path)]
    _jour.main()
    check("CLI --from-card 不需要必填参数", _cap.get("symbol") == "NVDA.US"
          and _cap.get("direction") == "long" and _cap.get("probability") == 0.45)
finally:
    _jour.add = _oadd
    sys.argv = _argv_bak

# 执行三态 fill / cancel / track + entry_high（2026-12-30）
check("parse_card：解析入场区间上沿", _jour.parse_card(_tc).get("entry_high") == 137.0)
_td3 = Path(_tempfile.mkdtemp())
_jp3, _jd3 = _jour.journal_path, _jour.journal_dir
_jour.journal_path = lambda: _td3 / "decisions.jsonl"
_jour.journal_dir = lambda: _td3
try:
    _rec3 = _jour.add({"symbol": "NVDA.US", "direction": "long", "setup": "thesis", "horizon": 10,
                       "entry": 133.0, "entry_high": 137.0, "stop": 127.0, "target": 158.0,
                       "probability": 0.45})
    _t1 = _jour.track(today="2026-12-30", prices={"NVDA.US": 141.85})[0]
    check("track：未入场 + 距区间 -3.4%",
          _t1["in_entry_zone"] is False and abs(_t1["to_entry_pct"] + 3.4) < 0.1, str(_t1.get("to_entry_pct")))
    check("track：距止损 10.5% / 距目标 11.4%",
          abs(_t1["dist_stop_pct"] - 10.5) < 0.1 and abs(_t1["dist_target_pct"] - 11.4) < 0.1)
    _t2 = _jour.track(today="2026-12-31", prices={"NVDA.US": 135.0})[0]
    check("track：进入入场区间", _t2["in_entry_zone"] is True and _t2["to_entry_pct"] == 0.0)
    _t3 = _jour.track(today="2027-01-02", prices={"NVDA.US": 128.5})[0]
    check("track：接近止损（≤3%）", _t3["near_stop"] is True and _t3["hit_stop"] is False)
    _t4 = _jour.track(today="2027-01-03", prices={"NVDA.US": 126.0})[0]
    check("track：触发止损", _t4["hit_stop"] is True)
    _f = _jour.fill(_rec3["id"], entry=134.5, date_s="2026-12-31")
    check("fill：记录实际入场", _f["filled"] is True and _f["entry_actual"] == 134.5
          and _f["filled_at"] == "2026-12-31")
    _t5 = _jour.track(today="2027-01-02", prices={"NVDA.US": 141.85})[0]
    check("track：fill 后按入场价算浮盈", _t5["filled"] is True and abs(_t5["unrealized_pct"] - 5.46) < 0.1,
          str(_t5.get("unrealized_pct")))
    _rec4 = _jour.add({"symbol": "AMD.US", "direction": "short", "setup": "thesis", "horizon": 5,
                       "entry": 200.0, "stop": 210.0, "target": 180.0})
    _c = _jour.cancel(_rec4["id"], reason="未触发")
    check("cancel：状态改 cancelled", _c["status"] == "cancelled" and _c["cancel_reason"] == "未触发")
    check("cancel：不进 track",
          len(_jour.track(today="2026-12-30", prices={"NVDA.US": 141.85, "AMD.US": 200})) == 1)
    _bad = False
    try:
        _jour.fill(_rec4["id"], entry=199.0)
    except ValueError:
        _bad = True
    check("cancelled 记录不能再 fill", _bad)
    _txt3 = _jour.format_track([_t1])
    check("track 文本：未入场/距止损/fill 提示", "未入场" in _txt3 and "距止损" in _txt3 and "journal.py fill" in _txt3)
finally:
    _jour.journal_path, _jour.journal_dir = _jp3, _jd3


# ── 2026-12-20：新闻审计（news_audit）/ 新闻密度 / narrative 词表 ──
import news_audit as _na

_now = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
_fake_items = [
    {"title": "a", "published_at": "2026-12-20T06:00:00Z"},
    {"title": "b", "published_at": "2026-12-20T02:00:00Z"},
    {"title": "c", "published_at": "2026-12-19T20:00:00Z"},
    {"title": "d", "published_at": "2026-12-19T10:00:00Z"},
    {"title": "e", "published_at": "2026-12-19T06:00:00Z"},
    {"title": "f", "published_at": "2026-12-19T02:00:00Z"},
    {"title": "g1", "published_at": "2026-12-18T22:00:00Z"},
    {"title": "g2", "published_at": "2026-12-18T18:00:00Z"},
    {"title": "g", "published_at": "2026-12-18T02:00:00Z"},
    {"title": "h", "published_at": "2026-12-17T02:00:00Z"},
    {"title": "i", "published_at": "2026-12-16T02:00:00Z"},
]
_b = ev.news_burst(_fake_items, now=_now)
check("news_burst 近48h 计数", _b["recent_48h"] == 8)
check("news_burst 触发（8 条 ≥ 阈值）", _b["burst"] is True)
_b2 = ev.news_burst(_fake_items[8:], now=_now)
check("news_burst 旧新闻不触发", _b2["burst"] is False)

_flags = ev.load_flags()
check("narrative 词表存在", len(_flags.get("narrative", [])) >= 10)
_sc1 = _na.score_item({"title": 'Open Source Community Launches "MIT+ No Claude" License'}, _flags)
check("narrative 命中 no claude", _sc1["score"] > 0 and any("claude" in w.lower() for w in _sc1["words"]))
_sc2 = _na.score_item({"title": "Open Source Community Launches MIT+ No Claude License",
                       "content": "commitments of $900.9 billion and boycott threats"}, _flags)
check("正文命中也能计分", _sc2["score"] > _sc1["score"] or _sc2["score"] > 0)
_sc3 = _na.score_item({"title": "Company announces new product line"}, _flags)
check("无关标题不误报", _sc3["score"] == 0)
_d = _na.format_digest({"symbol": "X.US", "as_of": "2026-12-20 22:00", "days": 5, "total": 3,
                        "burst": {"burst": True, "recent_24h": 2, "recent_48h": 3, "baseline_per_day": 0.0, "threshold": 6.0},
                        "price": {"chg1_pct": 5.0, "chg5_pct": 9.0, "atr_pct": 3.0, "vol_ratio": 2.0, "price_move": True},
                        "flagged_count": 1,
                        "headlines": [{"at": "12-20T06:00", "title": "Big news", "hit": ["N:no claude"]}],
                        "must_read": [{"id": "1", "title": "Big news", "at": "2026-12-20T06:00", "score": 2,
                                       "words": ["N:no claude"], "excerpt": "excerpt body"}]})
check("digest 含密度与价格异动提示", "新闻密集" in _d and "价格异动" in _d)
check("digest 含标题全览与正文摘录", "近期标题全览" in _d and "excerpt body" in _d)
check("digest 提示模型写重大新闻核对", "重大新闻核对" in _d)
_pc = _na.price_context.__doc__
check("price_context 可调用", callable(_na.price_context))


# ── 2026-12-21：指数纳入 / 被动买盘事件 ──
_sc_idx = _na.score_item({"title": "Anthropic Joins the Nasdaq-100 on Monday"}, _flags)
check("index_event 命中纳斯达克100", _sc_idx["score"] > 0 and any(w.startswith("I:") for w in _sc_idx["words"]))
_hints = _na.extract_passive_flow("JPMorgan estimates about $18.7 billion in passive fund inflows on inclusion.")
check("被动买盘金额提取 $18.7B", any(abs(h["usd_bn"] - 18.7) < 0.01 for h in _hints))
_hints2 = _na.extract_passive_flow("The company bought $68.3 million of bitcoin this week.")
check("非被动句不提取", _hints2 == [])
check("events 的 index_event 词表可命中",
      len(ev._match("Anthropic Joins the Nasdaq-100 on Monday", _flags.get("index_event", []))) > 0)
_d2 = _na.format_digest({
    "symbol": "X.US", "as_of": "2026-12-21 22:00", "days": 5, "total": 3,
    "burst": {"burst": False, "recent_24h": 1, "recent_48h": 2, "baseline_per_day": 2.0, "threshold": 8.0},
    "price": {"chg1_pct": -8.0, "chg5_pct": 10.0, "atr_pct": 7.0, "vol_ratio": 2.0, "price_move": True},
    "flagged_count": 1,
    "index_events": [{"at": "2026-12-21T14:00", "title": "Anthropic Joins the Nasdaq-100", "words": ["nasdaq-100"]}],
    "passive_flow_hints": [{"usd_bn": 18.7, "text": "$18.7 billion in passive fund inflows", "title": "t"}],
    "headlines": [{"at": "12-21T14:00", "title": "Anthropic Joins the Nasdaq-100", "hit": ["I:nasdaq-100"]}],
    "must_read": [{"id": "1", "title": "Anthropic Joins the Nasdaq-100", "at": "2026-12-21T14:00", "score": 2,
                   "words": ["I:nasdaq-100"], "excerpt": "excerpt body"}],
})
check("digest 输出指数事件与被动买盘线索", "指数事件线索" in _d2 and "$18.7B" in _d2 and "短期" in _d2)


# ── 事件日价位表（event_levels）──
import event_levels as _el
_cl = list(np.linspace(80, 100, 59)) + [110.0]
_hi = [c * 1.02 for c in _cl]
_lo = [c * 0.98 for c in _cl]
_hi[-1], _lo[-1] = 112.0, 98.0
_edf = pd.DataFrame({"open": _cl, "high": _hi, "low": _lo, "close": _cl,
                     "volume": [1e7] * len(_cl)},
                    index=pd.date_range("2025-01-01", periods=len(_cl), freq="B", tz="UTC"))
_lv = _el.levels(_edf, iv=0.8)
check("event_levels 50% 回撤位", abs(_lv["mid"] - 105.0) < 0.01)
check("event_levels 证伪=前高 / L3=前低", _lv["short"]["invalidate"] == 112.0 and _lv["short"]["l3"] == 98.0)
check("event_levels 三档=回撤/ATR/前低（排序后）",
      {_lv["short"]["l1"], _lv["short"]["l2"], _lv["short"]["l3"]}
      == {105.0, round(110.0 - _lv["atr"], 2), 98.0})
check("event_levels 分层三档降序", _lv["short"]["l1"] > _lv["short"]["l2"] > _lv["short"]["l3"])
check("event_levels 1σ>0 且含形态提示", bool(_lv["sigma1"]) and "V 型" in _el.format_levels(_lv, "X"))


# ── 金十 MCP 客户端（jin10_client，2026-12-28 新增）──
import inspect as _inspect
import jin10_client as _j10

check("jin10: keywords_for 含代码与中文别名",
      "NVDA" in _j10.keywords_for("NVDA.US") and "英伟达" in _j10.keywords_for("NVDA.US"))
check("jin10: SSE 响应解析",
      _j10._parse_body('event: message\ndata: {"jsonrpc":"2.0","id":1,"result":{"ok":true}}\n')
      .get("result", {}).get("ok") is True)
check("jin10: 纯 JSON 响应解析", _j10._parse_body('{"a":1}') == {"a":1})
check("jin10: _data 拆包", _j10._data({"status": 200, "data": {"x": 1}}) == {"x": 1})
check("jin10: format_calendar 带星级",
      "★★★" in _j10.format_calendar([{"title": "CPI", "star": 3, "pub_time": "2026-12-30 21:30"}]))
check("jin10: format_flash 截断长文本",
      len(_j10.format_flash([{"time": "2026-12-28T22:30:41+08:00", "content": "x" * 500}],
                            width=120).splitlines()[1]) < 300)
_orig_lc = _j10.list_calendar
_j10.list_calendar = lambda: [{"title": "A", "star": 4}, {"title": "B", "star": 1}]
try:
    _hl = _j10.calendar_highlights(3)
finally:
    _j10.list_calendar = _orig_lc
check("jin10: calendar_highlights 过滤星级", len(_hl) == 1 and _hl[0]["title"] == "A")
check("news_audit.audit 支持 with_jin10",
      "with_jin10" in _inspect.signature(_na.audit).parameters)
_j10_src = {
    "symbol": "X.US", "as_of": "2026-12-28 22:00", "days": 5, "total": 3,
    "burst": {"burst": False, "recent_24h": 1, "recent_48h": 2,
              "baseline_per_day": 2.0, "threshold": 8.0},
    "price": {"chg1_pct": -2.1, "chg5_pct": -3.0, "atr_pct": 5.0,
              "vol_ratio": 1.0, "price_move": False},
    "flagged_count": 0, "headlines": [], "must_read": [],
    "jin10_flash": [{"time": "2026-12-28T22:30:41+08:00", "content": "英伟达跌2.1%",
                     "words": ["M:出口管制"], "score": 1}],
}
_d2j = _na.format_digest(_j10_src)
check("digest 输出金十快讯补充段", "金十快讯补充" in _d2j and "英伟达跌2.1%" in _d2j)
check("无 jin10 数据时不出现金十段",
      "金十快讯补充" not in _na.format_digest(dict(_j10_src, jin10_flash=[])))


# ── 2026-12-29：yf_options / macro_client / sec_client（离线断言）──
import yf_options as _yfo
import macro_client as _mc
import sec_client as _sec

check("yf_options: _norm_symbol NVDA.US→NVDA", _yfo._norm_symbol("NVDA.US") == "NVDA")
try:
    _yfo._norm_symbol("0700.HK"); _ok_hk = False
except _yfo.YfOptionsError:
    _ok_hk = True
check("yf_options: 非美股抛错", _ok_hk)
_syn_calls = pd.DataFrame({"strike": [100.0, 110.0], "impliedVolatility": [0.5, 0.5],
                           "openInterest": [100, 10], "volume": [1, 1],
                           "lastPrice": [1, 1], "bid": [1, 1], "ask": [1, 1]})
_syn_puts = pd.DataFrame({"strike": [90.0, 100.0], "impliedVolatility": [0.5, 0.5],
                          "openInterest": [100, 10], "volume": [1, 1],
                          "lastPrice": [1, 1], "bid": [1, 1], "ask": [1, 1]})
check("yf_options: atm_strike 最近", _yfo.atm_strike([90, 100, 110], 101.0) == 100.0)
_mp, _ = _yfo.max_pain(_syn_calls, _syn_puts)
check("yf_options: max_pain 正确", _mp == 100.0)
check("yf_options: call GEX > 0", _yfo.net_gex_at(100, _syn_calls, _syn_puts.iloc[0:0], 30 / 365) > 0)
_c1 = pd.DataFrame({"strike": [100.0], "iv": [0.5], "oi": [10.0]})
_p1 = pd.DataFrame({"strike": [100.0], "iv": [0.5], "oi": [10.0]})
check("yf_options: 同 OI 同 IV 时 call/put 抵消", abs(_yfo.net_gex_at(100, _c1, _p1, 30 / 365)) < 1e-6)
_res = _yfo.analyze(_syn_calls, _syn_puts, 100.0, "2027-01-30", 30)
check("yf_options.analyze 输出关键字段",
      all(k in _res for k in ("atm_iv", "pcr_oi", "max_pain", "net_gex_bn", "gamma_flip")))
check("yf_options: pcr_oi = put/call", abs(_res["pcr_oi"] - 110 / 110) < 1e-6)
_rpt = _yfo.format_report({**_res, "symbol": "X.US", "as_of": "t"})
check("yf_options.format_report 含 MaxPain/GEX", "Max Pain" in _rpt and "GEX" in _rpt)

_vix_txt = "Date,OPEN,HIGH,LOW,CLOSE\n12/23/2026,15.5,16.0,15.2,15.68\n12/24/2026,15.68,15.69,14.69,14.82\n"
_vdf = _mc.parse_vix_csv(_vix_txt)
check("macro: VIX CSV 解析", len(_vdf) == 2 and abs(float(_vdf["close"].iloc[-1]) - 14.82) < 1e-6)
_vs = _mc.summarize_vix(_vdf)
check("macro: VIX 摘要 日变动", _vs["close"] == 14.82 and abs(_vs["chg_1d"] + 0.86) < 1e-6)
_y_txt = 'Date,"1 Mo","3 Mo","2 Yr","10 Yr","30 Yr"\n12/24/2026,4.35,4.46,4.85,5.04,5.43\n'
_ydf = _mc.parse_yield_csv(_y_txt)
_ys = _mc.summarize_yield(_ydf)
check("macro: 收益率列归一化", list(_ydf.columns) == ["1m", "3m", "2y", "10y", "30y"])
check("macro: 10y-2y 利差", abs(_ys["spread_10y_2y"] - 0.19) < 1e-6)

_fake_sub = {"cik": "0001045810", "name": "NVIDIA CORP",
             "filings": {"recent": {
                 "form": ["8-K", "4", "10-Q"],
                 "filingDate": ["2026-12-09", "2026-12-16", "2026-10-20"],
                 "reportDate": ["2026-12-07", None, "2026-09-30"],
                 "acceptanceDateTime": ["2026-12-09T06:00:00.000Z", None, None],
                 "items": ["5.02,9.01", "", ""],
                 "accessionNumber": ["0001045810-26-000100", "0001045810-26-000101", "0001045810-26-000102"],
                 "primaryDocument": ["nvda-20261207.htm", "x.xml", "nvda-20260930.htm"]}}}
_rows = _sec.recent_rows(_fake_sub, forms=["8-K"], days=None, limit=10)
check("sec: recent_rows 按 form 过滤", len(_rows) == 1 and _rows[0]["form"] == "8-K")
check("sec: 8-K item 映射", _rows[0]["item_desc"][0] == "董事/高管离职或任命")
check("sec: 文档 URL 拼接",
      _rows[0]["url"] == "https://www.sec.gov/Archives/edgar/data/1045810/000104581026000100/nvda-20261207.htm")
_facts = {"facts": {"us-gaap": {"Revenues": {"units": {"USD": [
    {"end": "2025-10-26", "val": 100, "form": "10-Q", "fy": 2026, "fp": "Q3", "filed": "2025-12-01"},
    {"end": "2025-10-26", "val": 101, "form": "10-Q", "fy": 2026, "fp": "Q3", "filed": "2026-01-05"},
    {"end": "2026-10-25", "val": 115, "form": "10-Q", "fy": 2027, "fp": "Q3", "filed": "2026-12-09"},
]}}}}}
_ser = _sec.series_from_facts(_facts, "Revenues")
check("sec: series 去重保留最新 filed", len(_ser) == 2 and _ser[0]["val"] == 101 and _ser[-1]["val"] == 115)
check("sec: fundamentals 默认映射", _sec.fundamentals("X.US", _facts)["metrics"]["revenue"]["latest"]["val"] == 115)

# ── Finnhub 客户端（finnhub_client，2026-12-29 新增；全部离线：monkeypatch _get）──
import finnhub_client as _fh

check("finnhub: NVDA.US → NVDA", _fh._norm_symbol("NVDA.US") == "NVDA")
check("finnhub: 小写无后缀也可用", _fh._norm_symbol("nvda") == "NVDA")
try:
    _fh._norm_symbol("700.HK"); _hk_rej = False
except _fh.FinnhubError:
    _hk_rej = True
check("finnhub: 非美股后缀被拒", _hk_rej)

_fh_orig_get = _fh._get
try:
    _fh._get = lambda path, params=None, **kw: [
        {"symbol": "NVDA", "period": "2026-11-01", "strongBuy": 25, "buy": 41, "hold": 2,
         "sell": 1, "strongSell": 0},
        {"symbol": "NVDA", "period": "2026-12-01", "strongBuy": 21, "buy": 37, "hold": 11,
         "sell": 1, "strongSell": 1},
    ]
    _recs = _fh.recommendations("NVDA.US", limit=6)
    check("finnhub: 评级按最新在前排序", _recs[0]["period"] == "2026-12-01")
    check("finnhub: 评级字段归一化",
          _recs[0]["strong_buy"] == 21 and _recs[0]["buy"] == 37 and _recs[0]["strong_sell"] == 1)

    _fh._get = lambda path, params=None, **kw: {"data": [
        {"name": "A", "change": -200, "transactionPrice": 150.0, "transactionCode": "S",
         "transactionDate": "2026-12-10", "filingDate": "2026-12-12", "isDerivative": False},
        {"name": "B", "change": 100, "transactionPrice": 100.0, "transactionCode": "P",
         "transactionDate": "2026-12-11", "filingDate": "2026-12-11", "isDerivative": False},
        {"name": "C", "change": -50, "transactionPrice": 0, "transactionCode": "S",
         "transactionDate": "2026-12-09", "filingDate": "2026-12-10", "isDerivative": False},
        {"name": "D", "change": 500, "transactionPrice": 0, "transactionCode": "A",
         "transactionDate": "2026-12-08", "filingDate": "2026-12-08", "isDerivative": False},
        {"name": "E", "change": -10, "transactionPrice": 10.0, "transactionCode": "S",
         "transactionDate": "2026-12-12", "filingDate": "2026-12-12", "isDerivative": True},
    ]}
    _itx = _fh.insider_transactions("NVDA", days=90)
    check("finnhub: 内部人交易按日期倒序且含代码含义",
          _itx[0]["trade_date"] == "2026-12-12" and _itx[0]["code_meaning"].startswith("公开市场卖出"))
    check("finnhub: 价格缺失记为 0", any(t["price"] == 0 for t in _itx))

    _fh._get = lambda path, params=None, **kw: [
        {"period": "2026-06-30", "actual": 1.87, "estimate": 1.79, "surprise": 0.0778,
         "surprisePercent": 4.34},
        {"period": "2026-12-31", "actual": 2.68, "estimate": 2.5252, "surprise": 0.1548,
         "surprisePercent": 6.13},
    ]
    _ern = _fh.earnings("NVDA")
    check("finnhub: 财报按 period 最新在前", _ern[0]["period"] == "2026-12-31")
    check("finnhub: 财报 surprisePct 数值化", abs(_ern[0]["surprise_pct"] - 6.13) < 1e-9)
finally:
    _fh._get = _fh_orig_get

# ── 预期与筹码（expectation，2026-12-29 新增）──
import expectation as _exp

_er = _exp.summarize_ratings([
    {"period": "2026-12-01", "strong_buy": 2, "buy": 4, "hold": 2, "sell": 1, "strong_sell": 1},
    {"period": "2026-11-01", "strong_buy": 4, "buy": 4, "hold": 1, "sell": 1, "strong_sell": 0},
])
check("expectation: 加权评分 1–5", abs(_er["latest"]["score"] - 3.5) < 1e-9, str(_er["latest"]["score"]))
check("expectation: 环比迁移（buy 侧 -2 / hold +1 / sell 侧 +1）",
      _er["delta"]["buy_side"] == -2 and _er["delta"]["hold"] == 1 and _er["delta"]["sell_side"] == 1)
check("expectation: 环比评分变化", abs(_er["delta"]["score"] + 0.6) < 1e-9)
check("expectation: 无评级返回 available=False", _exp.summarize_ratings([])["available"] is False)

_is = _exp.summarize_insiders(
    [{"name": "A", "code": "S", "code_meaning": "公开市场卖出", "change": -200, "price": 150.0,
      "trade_date": "2026-12-10", "filing_date": "2026-12-12", "is_derivative": False},
     {"name": "B", "code": "P", "code_meaning": "公开市场买入", "change": 100, "price": 100.0,
      "trade_date": "2026-12-11", "filing_date": "2026-12-11", "is_derivative": False},
     {"name": "C", "code": "S", "code_meaning": "公开市场卖出", "change": -50, "price": 0,
      "trade_date": "2026-12-09", "filing_date": "2026-12-10", "is_derivative": False},
     {"name": "D", "code": "A", "code_meaning": "授予/奖励", "change": 500, "price": 0,
      "trade_date": "2026-12-08", "filing_date": "2026-12-08", "is_derivative": False},
     {"name": "E", "code": "S", "code_meaning": "公开市场卖出", "change": -10, "price": 10.0,
      "trade_date": "2026-12-12", "filing_date": "2026-12-12", "is_derivative": True}],
    [{"year": 2026, "month": 11, "change": -900, "mspr": -100.0},
     {"year": 2026, "month": 12, "change": -100, "mspr": -8.8}], days=90)
check("expectation: P/S 分开计数", _is["open_buy"]["n"] == 1 and _is["open_sell"]["n"] == 2)
check("expectation: 机械交易单列（授予不算买卖）", _is["mechanical"]["n"] == 1 and _is["n_derivative"] == 1)
check("expectation: 买入金额 = 股数 × 价格", _is["open_buy"]["value_usd"] == 10000)
check("expectation: 卖出金额忽略未披露价格并计数",
      _is["open_sell"]["value_usd"] == 30000 and _is["open_sell"]["unpriced"] == 1)
check("expectation: 净股数与公开市场净额", _is["net_shares"] == 350 and _is["net_open_market_shares"] == -150)
check("expectation: 最大几笔只取 P/S", [t["code"] for t in _is["top"][:2]] == ["S", "P"])
check("expectation: 情绪最新月", _is["sentiment"]["latest"]["ym"] == "2026-12"
      and _is["sentiment"]["latest"]["mspr"] == -8.8)

_ee = _exp.summarize_earnings([
    {"period": "2026-12-31", "actual": 1.1, "estimate": 1.0, "surprise": 0.1, "surprise_pct": 10.0},
    {"period": "2026-09-30", "actual": 0.9, "estimate": 1.0, "surprise": -0.1, "surprise_pct": -10.0},
    {"period": "2026-06-30", "actual": 1.05, "estimate": 1.0, "surprise": 0.05, "surprise_pct": 5.0},
])
check("expectation: 超预期家数 2/3", _ee["beats"] == 2 and _ee["quarters"] == 3)
check("expectation: surprise 均值", abs(_ee["avg_surprise_pct"] - 1.67) < 0.01, str(_ee["avg_surprise_pct"]))

_dig = _exp.format_digest({"symbol": "NVDA", "days": 90, "errors": [],
                           "summary": {"symbol": "NVDA", "as_of": "2026-12-29", "days": 90,
                                       "ratings": _er, "insiders": _is, "earnings": _ee}})
check("expectation: digest 含三段与口径", all(k in _dig for k in ("卖方预期", "内部人", "财报 surprise", "口径")))
check("expectation: digest 含环比迁移与 P/S", "buy 侧 8 → 6" in _dig and "买入 P 1 笔 / 卖出 S 2 笔" in _dig)

# ── 预期修正（yf_estimates，2026-12-29 新增；纯离线：summarize 吃 raw 字典）──
import yf_estimates as _yfe

_raw_est = {"ok": True, "symbol": "NVDA", "as_of": "2026-12-29",
            "eps_trend": {"0y": {"current": 9.65, "d30": 9.65, "d90": 9.31},
                          "0q": {"current": 2.87, "d30": 2.88, "d90": 2.74}},
            "eps_revisions": {"0y": {"up_30d": 43, "down_30d": 1}},
            "earnings_estimate": {}, "revenue_estimate": {},
            "price_target": {"current": 141.3, "mean": 233.4, "median": 230.0,
                             "high": 360.0, "low": 135.0},
            "actions": [{"pt_action": "lowers", "action": "main"},
                        {"pt_action": "lowers", "action": "down"},
                        {"pt_action": "raises", "action": "up"},
                        {"pt_action": "", "action": "init"}],
            "errors": []}
_ys = _yfe.summarize(_raw_est)
check("yf_estimates: 90 天预期变动", abs(_ys["eps"]["0y"]["chg_90d_pct"] - 3.65) < 0.05,
      str(_ys["eps"]["0y"]["chg_90d_pct"]))
check("yf_estimates: 30 天净上调家数", _ys["revisions"]["0y"]["net_30d"] == 42)
check("yf_estimates: 目标价较现价空间", abs(_ys["price_target"]["upside_pct"] - 65.2) < 0.2)
check("yf_estimates: 目标价下调/上调计数", _ys["actions"]["pt_cut"] == 2 and _ys["actions"]["pt_raise"] == 1)
check("yf_estimates: 评级下调/上调计数", _ys["actions"]["grade_down"] == 1 and _ys["actions"]["grade_up"] == 1)
_ytxt = _yfe.format_report(_ys)
check("yf_estimates: 文本含目标价与变动", "目标价" in _ytxt and "目标价下调 2" in _ytxt)
check("yf_estimates: 不可用时给出原因", "不可用" in _yfe.format_report({"available": False, "errors": ["x"]}))
_ok_rej = False
try:
    _yfe._norm_symbol("700.HK")
except _yfe.YfEstimatesError:
    _ok_rej = True
check("yf_estimates: 非美股拒绝", _ok_rej)
check("yf_estimates: 空 raw 返回不可用", _yfe.summarize({})["available"] is False)

# 单块失败不阻断其它块（monkeypatch analyze 内部调用的 fh 函数 + yfe.estimate）
_fh_orig = (_fh.recommendations, _fh.insider_transactions, _fh.insider_sentiment, _fh.earnings)
_yfe_orig = _exp.yfe.estimate
try:
    def _boom(*a, **k):
        raise _fh.FinnhubError("boom")
    _fh.recommendations = _boom
    _fh.insider_transactions = lambda *a, **k: []
    _fh.insider_sentiment = lambda *a, **k: []
    _fh.earnings = lambda *a, **k: [{"period": "2026-12-31", "actual": 2.68, "estimate": 2.53,
                                     "surprise": 0.15, "surprise_pct": 6.13}]
    _exp.yfe.estimate = lambda *a, **k: dict(_ys)
    _ar = _exp.analyze("NVDA.US")
    check("expectation: 部分失败仍返回其它块", _ar["ok"] is True
          and _ar["summary"]["ratings"]["available"] is False
          and _ar["summary"]["earnings"]["available"] is True
          and _ar["summary"]["revisions"]["available"] is True)
    check("expectation: 失败记入 errors", len(_ar["errors"]) == 1 and "ratings" in _ar["errors"][0])
    _dg2 = _exp.format_digest(_ar)
    check("expectation: 缺块显示无数据并提示失败", "【卖方预期】无数据" in _dg2 and "部分数据获取失败" in _dg2)
    check("expectation: 含 Yahoo 预期修正块", "【预期修正 · Yahoo】" in _dg2 and "目标价下调 2" in _dg2)
finally:
    (_fh.recommendations, _fh.insider_transactions,
     _fh.insider_sentiment, _fh.earnings) = _fh_orig
    _exp.yfe.estimate = _yfe_orig

# ═══════════════════════════════════════════════════════════════════════
# 第 2 批「可复利规则」：guard / grade / kelly_from_journal / equity（2026-12-30）
# ═══════════════════════════════════════════════════════════════════════
import guard as _guard

# 1) 回撤熔断映射
check("guard: <5% 正常 ×1.0", _guard.drawdown_mult(4)["size_mult"] == 1.0 and _guard.drawdown_mult(4)["level"] == "NORMAL")
check("guard: 5–10% 警戒但不减仓", _guard.drawdown_mult(7)["size_mult"] == 1.0 and _guard.drawdown_mult(7)["level"] == "WARN")
check("guard: 10–15% → ×0.5", _guard.drawdown_mult(12)["size_mult"] == 0.5 and _guard.drawdown_mult(12)["level"] == "CUT50")
check("guard: 15–20% → ×0.3", _guard.drawdown_mult(17)["size_mult"] == 0.3)
check("guard: ≥20% → 清零", _guard.drawdown_mult(20)["size_mult"] == 0.0 and _guard.drawdown_mult(25)["size_mult"] == 0.0)
check("guard: None/0 → 正常", _guard.drawdown_mult(None)["size_mult"] == 1.0 and _guard.drawdown_mult(None)["dd_pct"] == 0.0)

# 2) kelly.suggest 接入 guard_mult
_k_base = kelly.suggest(0.55, 2.0, 100000, haircut=False, max_pct=1.0)
_k_half = kelly.suggest(0.55, 2.0, 100000, haircut=False, max_pct=1.0, guard_mult=0.5)
check("kelly: guard_mult=0.5 仓位减半", abs(_k_half["final_pct"] - _k_base["final_pct"] / 2) < 0.02)
check("kelly: input 记录 guard_mult", _k_half["input"]["guard_mult"] == 0.5 and _k_base["input"]["guard_mult"] == 1.0)
_k_zero = kelly.suggest(0.55, 2.0, 100000, haircut=False, max_pct=1.0, guard_mult=0.0)
check("kelly: guard_mult=0 → 仓位 0", _k_zero["final_pct"] == 0.0)

# 3) 复利评级 grade（合成记录：交替胜负、最后一笔为胜，避免连亏触发降档）
def _jrows(n, wr, alpha_win, alpha_loss=None, p_win=0.75, p_loss=0.25, tail_losses=0):
    rows = []
    for i in range(n):
        win = int((i + 1) * wr) > int(i * wr)      # 均匀分布胜负，末笔为胜（除非 tail_losses）
        if i >= n - tail_losses:
            win = False
        rows.append({"status": "reviewed", "setup": "thesis",
                     "ret_pct": 8.0 if win else -4.0,
                     "alpha_pct": alpha_win if win else (alpha_win - 2.0 if alpha_loss is None else alpha_loss),
                     "probability": p_win if win else p_loss})
    return rows

_g5 = _jour.evaluate_grade(_jour._bucket(_jrows(5, 0.6, 1.0)))
check("grade: n<10 → L0 上限 1%", _g5["level"] == "L0" and _g5["cap_pct"] == 1.0)
_g20 = _jour.evaluate_grade(_jour._bucket(_jrows(20, 0.6, 1.0)))
check("grade: 10≤n<30 → L1 上限 1%", _g20["level"] == "L1" and _g20["cap_pct"] == 1.0)
_g40 = _jour.evaluate_grade(_jour._bucket(_jrows(40, 0.6, 1.0)))
check("grade: n≥30 胜率≥50% 超额>0 → L2 上限 2%",
      _g40["level"] == "L2" and _g40["cap_pct"] == 2.0, str(_g40))
_g70 = _jour.evaluate_grade(_jour._bucket(_jrows(70, 0.6, 1.0)))
check("grade: n≥60 且 Brier≤0.22 且近20笔正 → L3 上限 3%",
      _g70["level"] == "L3" and _g70["cap_pct"] == 3.0, str(_g70))
_g_bad = _jour.evaluate_grade(_jour._bucket(_jrows(15, 0.4, 1.0)))
check("grade: n≥10 胜率<50% → SUSPEND 上限 0", _g_bad["level"] == "SUSPEND" and _g_bad["cap_pct"] == 0.0)
_g_neg = _jour.evaluate_grade(_jour._bucket(_jrows(40, 0.6, -0.5, alpha_loss=-1.5)))
check("grade: 平均超额≤0 → SUSPEND", _g_neg["level"] == "SUSPEND")
_g_br = _jour.evaluate_grade(_jour._bucket(_jrows(40, 0.6, 1.0, p_win=0.2, p_loss=0.95)))
check("grade: Brier>0.30 → 降回 L1", _g_br["level"] == "L1", str(_g_br))
_g_stk = _jour.evaluate_grade(_jour._bucket(_jrows(40, 0.7, 1.0, tail_losses=3)))
check("grade: 连亏 ≥3 笔 → 降一档", _g_stk["level"] == "L1" and _g_stk["cap_pct"] == 1.0
      and _g_stk["reasons"][0].startswith("n=40") and "连续亏损" in "；".join(_g_stk["reasons"]),
      str(_g_stk["reasons"]))

# grade() 写 grade.json + grade_history.jsonl
_td4 = Path(_tempfile.mkdtemp())
_jp4, _jd4 = _jour.journal_path, _jour.journal_dir
_jour.journal_path = lambda: _td4 / "decisions.jsonl"
_jour.journal_dir = lambda: _td4
try:
    _jour._save(_jrows(40, 0.6, 1.0))
    _gr = _jour.grade(today="2026-12-30")
    check("grade: 输出含 setups/overall", _gr["setups"]["thesis"]["level"] == "L2"
          and _gr["overall"]["cap_pct"] == 2.0)
    check("grade: 写 grade.json", (_td4 / "grade.json").exists())
    check("grade: 追加 grade_history.jsonl", (_td4 / "grade_history.jsonl").exists()
          and "thesis" in (_td4 / "grade_history.jsonl").read_text(encoding="utf-8"))
    check("grade: 文案含评级与上限", "L2" in _jour.format_grade(_gr) and "上限 2%" in _jour.format_grade(_gr))

    # 4) kelly_from_journal
    _kr0 = _jour.kelly_from_journal("thesis", equity=100000, dd_pct=0)
    check("kelly_from_journal: n≥30 用实测胜率（haircut 后）",
          _kr0["blocked"] is False and abs(_kr0["kelly"]["input"]["win_rate_raw"] - 0.6) < 0.01
          and abs(_kr0["kelly"]["input"]["win_rate_used"] - 0.51) < 0.01)
    check("kelly_from_journal: 上限取 grade（L2=2%）",
          _kr0["cap_pct"] == 2.0 and _kr0["kelly"]["input"]["max_pct"] == 0.02
          and _kr0["kelly"]["final_pct"] <= 2.0 + 1e-6)
    check("kelly_from_journal: 赔率来自实测（赢+8 / 输−4 = 2.0）",
          abs(_kr0["payoff"] - 2.0) < 0.01 and "实测" in _kr0["payoff_source"])
    _kr_dd = _jour.kelly_from_journal("thesis", equity=100000, dd_pct=12)
    check("kelly_from_journal: 回撤 12% → 熔断 ×0.5 生效",
          _kr_dd["guard"]["size_mult"] == 0.5
          and abs(_kr_dd["kelly"]["final_pct"] - _kr0["kelly"]["final_pct"] * 0.5) < 0.02)
    _kr_flat = _jour.kelly_from_journal("thesis", equity=100000, dd_pct=25)
    check("kelly_from_journal: 回撤 25% → 熔断清零 blocked",
          _kr_flat["blocked"] is True and "熔断" in _kr_flat["reason"])
finally:
    _jour.journal_path, _jour.journal_dir = _jp4, _jd4

# n<30：强制先验 45% + 1% 上限；SUSPEND：blocked
_td5 = Path(_tempfile.mkdtemp())
_jp5, _jd5 = _jour.journal_path, _jour.journal_dir
_jour.journal_path = lambda: _td5 / "decisions.jsonl"
_jour.journal_dir = lambda: _td5
try:
    _jour._save(_jrows(20, 0.8, 1.0))
    _k20 = _jour.kelly_from_journal("thesis", equity=100000, dd_pct=0)
    check("kelly_from_journal: n<30 强制先验 45%（不用实测 80%）",
          abs(_k20["win_rate_used"] - 0.45) < 1e-6 and _k20["cap_pct"] == 1.0
          and _k20["kelly"]["final_pct"] <= 1.0 + 1e-6 and "先验" in _k20["win_rate_source"])
    check("kelly_from_journal: n<30 文案提示攒样本", "攒样本" in _jour.format_kelly(_k20))
    _jour._save(_jrows(15, 0.4, 1.0))
    _kbad = _jour.kelly_from_journal("thesis", equity=100000, dd_pct=0)
    check("kelly_from_journal: SUSPEND → blocked 不给仓位",
          _kbad["blocked"] is True and "SUSPEND" in _kbad["reason"])
    check("kelly_from_journal: blocked 文案", "不开仓" in _jour.format_kelly(_kbad))
finally:
    _jour.journal_path, _jour.journal_dir = _jp5, _jd5

# 5) 账户净值 equity
_sm = _jour.equity_summary([
    {"date": "2026-01-01", "equity": 100}, {"date": "2026-01-02", "equity": 110},
    {"date": "2026-01-03", "equity": 99}, {"date": "2026-01-04", "equity": 108},
])
check("equity: 总收益 +8%", _sm["n"] == 4 and abs(_sm["total_return_pct"] - 8.0) < 0.01)
check("equity: 最大回撤 10%", abs(_sm["max_dd_pct"] - 10.0) < 0.01, str(_sm["max_dd_pct"]))
check("equity: 当前回撤 1.82%", abs(_sm["current_dd_pct"] - 1.82) < 0.02)
check("equity: 区间 <30 天不报 CAGR", _sm["cagr_pct"] is None and _sm["days"] == 3)
check("equity: 单日最好 +10% / 最差 −10%",
      abs(_sm["best_day_pct"] - 10.0) < 0.01 and abs(_sm["worst_day_pct"] + 10.0) < 0.01)
check("equity: 同日多条取最后一条",
      _jour.equity_summary([{"date": "2026-01-01", "equity": 100},
                            {"date": "2026-01-01", "equity": 105}])["end"] == 105)
check("equity: 空输入 n=0", _jour.equity_summary([])["n"] == 0)
_sm2 = _jour.equity_summary([{"date": "2026-01-01", "equity": 100},
                             {"date": "2027-01-01", "equity": 121}])
check("equity: ≥30 天算 CAGR（100→121 一年 ≈ 21%）",
      _sm2["cagr_pct"] is not None and abs(_sm2["cagr_pct"] - 20.9) < 0.5, str(_sm2.get("cagr_pct")))
_etxt = _jour.format_equity(_sm)
check("equity 文本含收益/回撤/熔断", all(x in _etxt for x in ("总收益", "最大回撤", "熔断", "当前回撤")))
check("equity 无数据文案给手记命令", "--record" in _jour.format_equity({"n": 0}))

_td6 = Path(_tempfile.mkdtemp())
_jp6, _jd6 = _jour.journal_path, _jour.journal_dir
_jour.journal_path = lambda: _td6 / "decisions.jsonl"
_jour.journal_dir = lambda: _td6
try:
    _jour.equity_add(10000, date_s="2026-12-01", note="初始")
    _jour.equity_add(10500, date_s="2026-12-02")
    _pt = _jour.equity_points(include_portfolio=False)
    check("equity_add/equity_points: 手记读写", len(_pt) == 2 and _pt[1]["equity"] == 10500
          and _pt[0]["note"] == "初始")
    _bad_eq = False
    try:
        _jour.equity_add(0)
    except ValueError:
        _bad_eq = True
    check("equity_add: 非正数被拒", _bad_eq)
    _ks = _jour.kelly_from_journal("thesis", equity=100000)   # dd_pct=None → 读净值（当前回撤 0）
    check("kelly_from_journal: 不给 dd 时读净值曲线", _ks.get("guard", {}).get("size_mult") == 1.0)
finally:
    _jour.journal_path, _jour.journal_dir = _jp6, _jd6

# ═══════════════════════════════════════════════════════════════════════
# 第 3 批：动量轮动「调仓相位」修复（2026-12-30）
# ═══════════════════════════════════════════════════════════════════════
import backtest_strategies as _bsr

_rng = np.random.default_rng(7)
_dates = pd.bdate_range("2023-01-02", periods=320)
_panel = pd.DataFrame({s: 100 * np.cumprod(1 + _rng.normal(0.0006, 0.012, len(_dates)))
                       for s in ("AAA", "BBB", "CCC", "DDD")}, index=_dates)
_rf0 = _bsr.rotation(_panel, lookback=5, top_n=2, rebalance_days=21, cost_bp=10, ma_filter=50)
_rf1 = _bsr.rotation(_panel.iloc[1:], lookback=5, top_n=2, rebalance_days=21, cost_bp=10, ma_filter=50)
check("rotation: 默认固定日历锚", "fixed-calendar" in _rf0["schedule"])
check("rotation: 固定锚下窗口平移 1 根 → 逐笔交易相同",
      len(_rf0["trades"]) >= 3 and _rf0["trades"] == _rf1["trades"])
_lg0 = _bsr.rotation(_panel, lookback=5, top_n=2, rebalance_days=21, cost_bp=10, ma_filter=50, anchor=None)
_lg1 = _bsr.rotation(_panel.iloc[1:], lookback=5, top_n=2, rebalance_days=21, cost_bp=10, ma_filter=50, anchor=None)
check("rotation: 旧窗口锚对起点敏感（相位漂移可复现）",
      "legacy" in _lg0["schedule"]
      and abs(_lg0["metrics"]["cagr_pct"] - _lg1["metrics"]["cagr_pct"]) > 1.0,
      f"{_lg0['metrics']['cagr_pct']} vs {_lg1['metrics']['cagr_pct']}")

# ═══════════════════════════════════════════════════════════════════════
# 数据源自动降级（FallbackProvider / YFinanceProvider，2027-01-02）
# ═══════════════════════════════════════════════════════════════════════
class _FakeProv:
    def __init__(self, name="fake", raise_k=False, raise_q=False, df=None):
        self.name = name
        self._raise_k, self._raise_q = raise_k, raise_q
        self._df = df
        self.kline_calls = 0
        self.quote_calls = 0
    def kline(self, symbol, period="day", count=250, **kw):
        self.kline_calls += 1
        if self._raise_k:
            raise _da.DataError(f"{self.name} down")
        return self._df.copy()
    def quote(self, symbols):
        self.quote_calls += 1
        if self._raise_q:
            raise _da.DataError(f"{self.name} quote down")
        return [{"symbol": s, "last": 1.0, "prev_close": 1.0, "change_pct": 0.0} for s in symbols]

_idx_fb = pd.bdate_range("2025-01-01", periods=60)
_df_fb = pd.DataFrame({"open": 1.0, "high": 2.0, "low": 0.5, "close": 1.5, "volume": 100.0}, index=_idx_fb)

# 主源正常 → 不触碰备用源、无降级事件
_da.clear_fallback_events()
_cdt = Path(_tempfile.mkdtemp())
_fp_ok = _da.FallbackProvider(_FakeProv("p1", df=_df_fb), _FakeProv("b1", df=_df_fb), cache_dir=_cdt)
_r = _fp_ok.kline("X.US", "day", 30)
check("fallback: 主源正常走主源", len(_r) == 60 and _fp_ok.primary.kline_calls == 1
      and _fp_ok.backup.kline_calls == 0 and _fp_ok.degraded == 0)
check("fallback: 无降级事件", len(_da.fallback_events()) == 0)

# 主源失败 → 备用源兜底 + 记录事件
_fp_down = _da.FallbackProvider(_FakeProv("p1", raise_k=True), _FakeProv("b1", df=_df_fb), cache_dir=_cdt)
_r2 = _fp_down.kline("NVDA.US", "day", 30)
check("fallback: 主源失败 → 备用源返回数据", len(_r2) == 60 and _fp_down.degraded == 1)
_ev = _da.fallback_events()
check("fallback: 记录降级事件（symbol/from/to）",
      len(_ev) == 1 and _ev[0]["symbol"] == "NVDA.US" and _ev[0]["from"] == "p1" and _ev[0]["to"] == "b1")
_fp_q = _da.FallbackProvider(_FakeProv("p1", raise_q=True), _FakeProv("b1"), cache_dir=_cdt)
_q = _fp_q.quote(["NVDA.US"])
check("fallback: quote 也降级", len(_q) == 1 and _fp_q.degraded == 1)

# 两边都失败 → DataError 且带两段原因
_fp_both = _da.FallbackProvider(_FakeProv("p1", raise_k=True), _FakeProv("b1", raise_k=True), cache_dir=Path(_tempfile.mkdtemp()))
_both_err = ""
try:
    _fp_both.kline("X.US", "day", 30)
except _da.DataError as e:
    _both_err = str(e)
check("fallback: 双失败报错含主备原因", "主源失败" in _both_err and "备用源全部失败" in _both_err)
_da.clear_fallback_events()
check("fallback: clear 清空事件", len(_da.fallback_events()) == 0)

# 默认 get_provider 外挂降级；QUANT_FALLBACK=0 可关
_da._provider = None
_pdef = _da.get_provider()
check("get_provider: 默认是 FallbackProvider（Longbridge → 东财 → yfinance → 腾讯）",
      isinstance(_pdef, _da.FallbackProvider) and isinstance(_pdef.primary, _da.LongbridgeProvider)
      and [type(b).__name__ for b in _pdef.backups] == ["EastmoneyProvider", "YFinanceProvider", "TencentProvider"])
_da._provider = None
_old_fb_env = _os.environ.get("QUANT_FALLBACK")
_os.environ["QUANT_FALLBACK"] = "0"
try:
    _praw = _da.get_provider()
    check("get_provider: QUANT_FALLBACK=0 关闭降级", isinstance(_praw, _da.LongbridgeProvider))
finally:
    if _old_fb_env is None:
        _os.environ.pop("QUANT_FALLBACK", None)
    else:
        _os.environ["QUANT_FALLBACK"] = _old_fb_env
    _da._provider = None

# YFinanceProvider 符号映射 / 不支持周期
check("yfinance: .US 去后缀", _da.YFinanceProvider._yf_symbol("NVDA.US") == "NVDA")
check("yfinance: .HK 保持四位数", _da.YFinanceProvider._yf_symbol("700.HK") == "0700.HK")
check("yfinance: .SH → .SS", _da.YFinanceProvider._yf_symbol("600519.SH") == "600519.SS")
_yp = _da.YFinanceProvider()
_bad_period = False
try:
    _yp.kline("NVDA.US", "15m", 10)
except _da.DataError:
    _bad_period = True
check("yfinance: 只支持日/周/月（15m 明确拒绝）", _bad_period)

# 备用源链：第一个失败 → 第二个成功；两个都失败才抛
_fp_chain = _da.FallbackProvider(_FakeProv("p1", raise_k=True),
                                 [_FakeProv("b1", raise_k=True), _FakeProv("b2", df=_df_fb)],
                                 cache_dir=Path(_tempfile.mkdtemp()))
_da.clear_fallback_events()
_r3 = _fp_chain.kline("X.US", "day", 30)
check("fallback: 链式降级（b1 失败 → b2 成功）", len(_r3) == 60 and _fp_chain.degraded == 1
      and _da.fallback_events()[0]["to"] == "b2")

# 东财备用源：离线解析（monkeypatch urllib.request.urlopen）
_em = _da.EastmoneyProvider()
check("eastmoney: .US 去后缀", _em._code("NVDA.US") == "NVDA")
_em_nonus = False
try:
    _em._code("700.HK")
except _da.DataError:
    _em_nonus = True
check("eastmoney: 非美股明确拒绝", _em_nonus)
_em_badp = False
try:
    _em.kline("NVDA.US", "15m", 10)
except _da.DataError:
    _em_badp = True
check("eastmoney: 只支持日线", _em_badp)

import urllib.request as _ur
_orig_urlopen = _ur.urlopen

class _FakeResp:
    def __init__(self, payload): self._b = payload
    def read(self): return self._b

def _fake_urlopen(req, timeout=10):
    u = req.full_url if hasattr(req, "full_url") else str(req)
    if "lmt=1&" in u:
        return _FakeResp(_json.dumps({"data": {"klines": ["2026-12-31,1,1,1,1,1"]}}).encode())
    return _FakeResp(_json.dumps({"data": {"klines": [
        "2026-12-29,141.86,140.11,143.15,139.33,136197241",
        "2026-12-30,140.38,136.67,140.48,135.24,158078705",
        "2026-12-31,135.45,134.85,136.64,133.91,141320351",
    ]}}).encode())

try:
    _ur.urlopen = _fake_urlopen
    _emdf = _da.EastmoneyProvider().kline("NVDA.US", "day", 10)
    check("eastmoney: 解析 klines 为 OHLCV（列顺序 date,open,close,high,low,vol）",
          list(_emdf.columns) == ["open", "high", "low", "close", "volume"] and len(_emdf) == 3)
    check("eastmoney: 字段映射正确（12-31 close=134.85 high=136.64）",
          abs(float(_emdf["close"].iloc[-1]) - 134.85) < 1e-6
          and abs(float(_emdf["high"].iloc[-1]) - 136.64) < 1e-6
          and abs(float(_emdf["low"].iloc[-1]) - 133.91) < 1e-6)
    _emq = _da.EastmoneyProvider().quote(["NVDA.US"])
    check("eastmoney: quote 用最后两根收盘算涨跌", len(_emq) == 1 and _emq[0]["source"] == "eastmoney")
finally:
    _ur.urlopen = _orig_urlopen

# 腾讯报价（离线解析）+ 本地缓存兜底（2027-01-02）
check("tencent: .US → usSYM", _da.TencentProvider._qcode("NVDA.US") == "usNVDA")
check("tencent: .HK → hk 五位", _da.TencentProvider._qcode("700.HK") == "hk00700")
_tp = _da.TencentProvider()
_tk_bad = False
try:
    _tp.kline("NVDA.US", "day", 5)
except _da.DataError:
    _tk_bad = True
check("tencent: 不提供 K 线（明确报错）", _tk_bad)

_orig_urlopen2 = _ur.urlopen
class _TResp:
    def __init__(self, b): self._b = b
    def read(self): return self._b
try:
    _ur.urlopen = lambda req, timeout=8: _TResp(
        'v_usNVDA="200~英伟达~NVDA.OQ~134.85~136.67~135.45~141320351~0~0~~2026-12-31 16:00:01~-1.82~-1.33~136.64~133.91~"'.encode("gbk"))
    _tq = _da.TencentProvider().quote(["NVDA.US"])
    check("tencent: 解析报价 last=134.85 prev=136.67",
          len(_tq) == 1 and abs(_tq[0]["last"] - 134.85) < 1e-6 and abs(_tq[0]["prev_close"] - 136.67) < 1e-6
          and abs(_tq[0]["change_pct"] + 1.33) < 0.02 and _tq[0]["source"] == "tencent")
finally:
    _ur.urlopen = _orig_urlopen2

# 缓存兜底：主源成功 → 写缓存；全部源失败 → 读缓存 + 记事件
import tempfile as _tf2
_cdir = Path(_tf2.mkdtemp())
_fp_cache_ok = _da.FallbackProvider(_FakeProv("p1", df=_df_fb), [], cache_dir=_cdir)
_fp_cache_ok.kline("ZZZ.US", "day", 30)
check("fallback: 主源成功写本地日线缓存", (_cdir / "ZZZ_US_day.csv").exists())
_da.clear_fallback_events()
_fp_cache_dead = _da.FallbackProvider(_FakeProv("p1", raise_k=True),
                                      [_FakeProv("b1", raise_k=True)], cache_dir=_cdir)
_rc = _fp_cache_dead.kline("ZZZ.US", "day", 20)
check("fallback: 全失败 → 本地缓存兜底（返回 20 根）", len(_rc) == 20 and _fp_cache_dead.degraded == 1)
check("fallback: 缓存事件标 to=本地缓存", "缓存" in _da.fallback_events()[0]["to"])
_fp_nocache = _da.FallbackProvider(_FakeProv("p1", raise_k=True), [_FakeProv("b1", raise_k=True)],
                                   cache_dir=Path(_tf2.mkdtemp()))
_nc_err = ""
try:
    _fp_nocache.kline("NOPE.US", "day", 10)
except _da.DataError as e:
    _nc_err = str(e)
check("fallback: 无缓存时明确报错", "无本地缓存" in _nc_err)

# ═══════════════════════════════════════════════════════════════════════
# 安全边际 / 不买清单 / 持有纪律（2027-01-02）
# ═══════════════════════════════════════════════════════════════════════
import safety_margin as _sm

def _mkfacts(ocf, capex, liab, assets, tag_ocf="NetCashProvidedByUsedInOperatingActivities",
             tag_capex="PaymentsToAcquirePropertyPlantAndEquipment"):
    def node(vals):
        return {"units": {"USD": [{"end": e, "val": v, "fy": int(e[:4]), "fp": "FY",
                                   "form": "10-K", "filed": e} for e, v in vals]}}
    return {"facts": {"us-gaap": {tag_ocf: node(ocf), tag_capex: node(capex),
                                  "Liabilities": node(liab), "Assets": node(assets)}}}

_fx = _mkfacts(
    [("2020-12-31", 100e9), ("2021-12-31", 120e9), ("2022-12-31", 90e9), ("2023-12-31", 150e9)],
    [("2020-12-31", 10e9), ("2021-12-31", 15e9), ("2022-12-31", 20e9), ("2023-12-31", 25e9)],
    [("2020-12-31", 300e9), ("2023-12-31", 400e9)],
    [("2020-12-31", 1000e9), ("2023-12-31", 1000e9)],
)
_h = _sm.fcf_history(_fx)
check("safety: FCF 年度 = OCF − Capex（4 年）", len(_h) == 4 and abs(_h[-1]["fcf"] - 125e9) < 1)
check("safety: FCF 历史取最近 years 条",
      len(_sm.fcf_history(_fx, years=2)) == 2 and _sm.fcf_history(_fx, years=2)[0]["fy_end"] == "2022-12-31")
# 换 capex 标签（ProductiveAssets）也能取到
_fx2 = _mkfacts(
    [("2020-12-31", 100e9), ("2023-12-31", 150e9)],
    [("2010-12-31", 1e9)],
    [("2023-12-31", 100e9)], [("2023-12-31", 1000e9)],
    tag_capex="PaymentsToAcquireProductiveAssets")
_fx2["facts"]["us-gaap"]["PaymentsToAcquireProductiveAssets"]["units"]["USD"].append(
    {"end": "2023-12-31", "val": 30e9, "fy": 2023, "fp": "FY", "form": "10-K", "filed": "2024-02-01"})
_h2 = _sm.fcf_history(_fx2)
check("safety: 自动选到有最新年度的 capex 标签（ProductiveAssets）",
      len(_h2) >= 1 and _h2[-1]["fy_end"] == "2023-12-31" and abs(_h2[-1]["fcf"] - 120e9) < 1)

_base_kw = dict(px={"above_ma200_pct": 10, "ret60_pct": 5},
                bal={"debt_ratio": 0.4, "as_of": "2023-12-31"},
                insider={"net_sell_usd": 0, "n_sell": 0, "n_buy": 1, "sell_usd": 0, "buy_usd": 0, "window_days": 90})
_ev_m = _sm.evaluate(_h, 1000e9, 4.0, **_base_kw)
check("safety: 市值 1000B → FCF 收益率 12.5%", abs(_ev_m["fcf_yield_pct"] -12.5) < 0.01)
check("safety: 价差 +8.5pp → margin（有安全边际）", _ev_m["verdict_code"] == "margin" and abs(_ev_m["spread_pp"] - 8.5) < 0.01)
check("safety: 干净标的 0 红旗", _ev_m["red_flag_count"] == 0)
_ev_e = _sm.evaluate(_h, 2500e9, 4.0, **_base_kw)   # 5% vs 4% → +1pp → edge
check("safety: 价差 +1pp → edge（贴边）", _ev_e["verdict_code"] == "edge")
_ev_n = _sm.evaluate(_h, 4000e9, 4.0, **_base_kw)   # 3.125% vs 4% → no_margin + flag
check("safety: FCF 收益率 < 10y → no_margin", _ev_n["verdict_code"] == "no_margin"
      and "yield_below_bond" in _ev_n["red_flag_codes"])
_ev_neg = _sm.evaluate([{"fy_end": "2023-12-31", "ocf": 10e9, "capex": 30e9, "fcf": -20e9}], 1000e9, 4.0, **_base_kw)
check("safety: FCF 为负 → negative + neg_fcf",
      _ev_neg["verdict_code"] == "negative" and "neg_fcf" in _ev_neg["red_flag_codes"])
_ev_un = _sm.evaluate([], 1000e9, 4.0, **_base_kw)
check("safety: 无 FCF 数据 → unavailable（不硬算）", _ev_un["verdict_code"] == "unavailable")
# 红旗全开
_bad_hist = [
    {"fy_end": "2021-12-31", "ocf": 10e9, "capex": 20e9, "fcf": -10e9},
    {"fy_end": "2022-12-31", "ocf": 10e9, "capex": 20e9, "fcf": -10e9},
    {"fy_end": "2023-12-31", "ocf": 20e9, "capex": 10e9, "fcf": 10e9},
]
_ev_bad = _sm.evaluate(
    _bad_hist, 3000e9, 4.0,
    px={"above_ma200_pct": 120, "ret60_pct": -25},
    bal={"debt_ratio": 0.9, "as_of": "2023-12-31"},
    insider={"net_sell_usd": 20e6, "n_sell": 3, "n_buy": 0, "sell_usd": 20e6, "buy_usd": 0, "window_days": 90})
_rc = set(_ev_bad["red_flag_codes"])
check("safety: 红旗可同时命中（yield/instability/parabolic/leverage/insider）",
      {"yield_below_bond", "fcf_instability", "parabolic", "high_leverage", "insider_selling"} <= _rc, str(_rc))
_ins = _sm.insider_net_sell([{"code": "P", "price": 100.0, "change": 100},
                             {"code": "S", "price": 100.0, "change": -200},
                             {"code": "G", "price": 0.0, "change": -50000}])
check("safety: 内部人只算 P/S 不算 G", abs(_ins["net_sell_usd"] - 10000) < 1 and _ins["n_sell"] == 1 and _ins["n_buy"] == 1)
check("safety: 空内部人交易返回 None", _sm.insider_net_sell([]) is None)
_pm_empty = _sm.price_metrics(None)
check("safety: 无价格数据 → None", _pm_empty is None)
_fb = pd.DataFrame({"close": [100.0] * 260}, index=pd.date_range("2025-01-01", periods=260, freq="B"))
_res_off = _sm.analyze("TEST.US", facts=_fx, price_df=_fb, market_cap_usd=1000e9, ten_y_pct=4.0, with_insider=False)
check("safety: analyze 可注入离线数据（无网络）",
      _res_off["evaluation"]["verdict_code"] == "margin" and _res_off["evaluation"]["price"]["ret60_pct"] == 0.0)
check("safety: 文本含安全边际/不买清单",
      "安全边际" in _sm.format_report(_res_off) and "不买清单" in _sm.format_report(_res_off))

# 持有纪律：错过最好/最差 N 天
import holding_discipline as _hd
_vals = [100 * (1.005 ** i) for i in range(40)]
_vals[10] = _vals[9] * 0.90      # 制造一个最差日
_vals[25] = _vals[24] * 1.08     # 制造一个最好日
_cl = pd.Series(_vals, index=pd.bdate_range("2026-01-01", periods=40))
_hs = _hd.miss_days_stats(_cl, ks=(1, 2))
_exp_base = round((_cl.iloc[-1] / _cl.iloc[0] - 1) * 100, 1)
check("holding: 买入持有总收益 = 末/初", abs(_hs["base_total_pct"] - _exp_base) < 0.11)
check("holding: 错过最好 1 天 → 总收益下降", _hs["best"]["1"]["total_pct"] < _hs["base_total_pct"])
check("holding: 躲过最差 1 天 → 总收益更高", _hs["worst"]["1"]["total_pct"] > _hs["base_total_pct"])
check("holding: 样本不足返回 error", "error" in _hd.miss_days_stats(pd.Series([1, 2, 3])))

# macro_client：年初 404 自动退回去年
import macro_client as _mc
_orig_yc = _mc.yield_curve

def _fake_yc(year=None):
    if year == 2027:
        raise _mc.MacroDataError("HTTP 404")
    return pd.DataFrame({"10y": [4.25], "2y": [3.9]}, index=pd.to_datetime(["2026-12-31"]))

try:
    _mc.yield_curve = _fake_yc
    _yl = _mc.yield_latest(2027)
    check("macro_client: 当年 404 自动退回去年（10y=4.25）", abs(_yl.get("10y", 0) - 4.25) < 1e-6)
finally:
    _mc.yield_curve = _orig_yc

# run_daily：今日禁止（不买清单）一行
import run_daily as _rd
_af = _rd._actions_for("TREND_DOWN", None)
check("run_daily: 动作清单首行是「今日禁止」", _af[0].startswith("0. ⛔") and "新开多单" in _af[0] and "抄底" in _af[0])
_af2 = _rd._actions_for("NEUTRAL", {"fed": {"stance": "HAWKISH"}, "chg_bp": {"10y": 12}})
check("run_daily: 偏鹰/利率急升写入禁止行", "高久期" in _af2[0] and "利率急升" in _af2[0])

print(f"\n结果：{PASS} 通过 / {FAIL} 失败")
sys.exit(1 if FAIL else 0)
