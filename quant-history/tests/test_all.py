#!/usr/bin/env python3
"""quant-history 测试

不测网络取数，只测纯逻辑：
- config 加载与路径解析
- 快照去重（dedupe_hits）
- 事件统计的正确性
- 经验库 CRUD 与校验
- 噪音检测的判定规则
"""

import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL = HERE.parent
sys.path.insert(0, str(SKILL / "scripts"))
import _bootstrap as _bs   # 随项目位置定位上游 skill，不写死 ~/.workbuddy
_bs.ensure_paths("history", SKILL)

import pandas as pd
import numpy as np

PASS = FAIL = 0


def check(name, cond):
    global PASS, FAIL
    if cond:
        print(f"  ✅ {name}")
        PASS += 1
    else:
        print(f"  ❌ {name}")
        FAIL += 1


print("== 配置加载 ==")
cfg_path = SKILL / "config" / "signals.json"
check("signals.json 存在", cfg_path.exists())
cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
check("包含 signals 字段", "signals" in cfg)
check("预置信号 ≥5 个", len(cfg.get("signals", {})) >= 5)
check("每个信号有 expr", all("expr" in v for v in cfg["signals"].values()))
check("horizons 含 20 日", 20 in cfg.get("horizons", []))
check("min_samples ≥10", cfg.get("min_samples", 0) >= 10)

paths_cfg = json.loads((SKILL / "config" / "paths.json").read_text(encoding="utf-8"))
check("paths.json 有 root", "root" in paths_cfg)
check("paths.json 有四个目录",
      all(k in paths_cfg.get("dirs", {})
          for k in ("snapshots", "lessons", "strategy_runs", "comparisons")))
check("比较阈值含 pct_change_abs",
      "pct_change_abs" in paths_cfg.get("compare", {}).get("significant", {}))


print("== 事件去重（关键逻辑） ==")
import analogy as A

# 连续 12 天命中 → 应聚为 1 个事件
idx = pd.date_range("2026-01-01", periods=12, freq="D")
groups = A.dedupe_hits(idx, gap=20)
check("连续 12 天聚为 1 个事件", len(groups) == 1)
check("取首个命中日", groups[0][0] == idx[0])

# 相隔很远的两次 → 2 个事件
idx2 = pd.DatetimeIndex([pd.Timestamp("2026-01-01"), pd.Timestamp("2026-06-01")])
groups2 = A.dedupe_hits(idx2, gap=20)
check("相隔 5 个月算 2 个事件", len(groups2) == 2)

# 空输入
check("空输入返回空列表", A.dedupe_hits(pd.DatetimeIndex([]), 20) == [])


print("== 前瞻收益统计 ==")
# 构造：100 天，每天涨 1%
close = pd.Series(np.linspace(100, 200, 100),
                  index=pd.date_range("2026-01-01", periods=100, freq="D"))
feat = pd.DataFrame({"close": close})
hits = pd.DatetimeIndex([close.index[0], close.index[10]])
st = A.forward_stats(feat, hits, [5, 10], gap=5)
check("按事件统计（相隔 10 天且 gap=5 → 2 个事件）", st["n"] == 2)
check("有 5 日窗口结果", 5 in st["horizons"])
check("5 日收益为正", st["horizons"][5].get("mean", 0) > 0)
check("胜率 100%", st["horizons"][5].get("win_rate") == 1.0)

# 样本不足场景
hits_one = pd.DatetimeIndex([close.index[0]])
st1 = A.forward_stats(feat, hits_one, [5], gap=5)
check("单事件 n=1", st1["n"] == 1)


print("== 经验库 ==")
import lesson as L

with tempfile.TemporaryDirectory() as td:
    d = Path(td)
    # 手工构造 index
    items = []
    L.save_index(d, items)
    check("空索引可保存", L.load_index(d) == [])
    check("首个 id 为 L001", L.next_id([]) == "L001")
    check("递增 id 正确", L.next_id([{"id": "L005"}]) == "L006")
    check("忽略非标准 id", L.next_id([{"id": "x"}, {"id": "L002"}]) == "L003")


print("== 噪音检测规则 ==")
import noise_check as N

# 构造正常数据
n = 100
idx_n = pd.date_range("2026-01-01", periods=n, freq="D")
base = pd.DataFrame({
    "open": np.full(n, 100.0), "high": np.full(n, 101.0),
    "low": np.full(n, 99.0), "close": np.full(n, 100.0),
    "volume": np.full(n, 1e7), "turnover": np.full(n, 1e9),
}, index=idx_n)

# OHLC 逻辑错误检测（high < close）
bad = base.copy()
bad.loc[bad.index[5], "high"] = 90.0
bad_hl = ((bad["high"] < bad[["open", "close"]].max(axis=1)) |
          (bad["low"] > bad[["open", "close"]].min(axis=1)))
check("能检出 OHLC 逻辑错误", bool(bad_hl.any()))
ok_hl = ((base["high"] < base[["open", "close"]].max(axis=1)) |
         (base["low"] > base[["open", "close"]].min(axis=1)))
check("正常数据无误报", not ok_hl.any())

# 零成交量检测
zero = base.copy()
zero.loc[zero.index[3], "volume"] = 0
check("能检出零成交量", int((zero["volume"] <= 0).sum()) == 1)

# 流动性门槛
avg_to = float(base["turnover"].tail(20).mean())
check("大成交额通过门槛", avg_to >= 20_000_000)
thin = base.copy()
thin["turnover"] = 5e6
check("小成交额不通过", float(thin["turnover"].tail(20).mean()) < 20_000_000)



# ── journal（2026-12-20 新增）──
import journal as _jn
import tempfile as _tf
check("paths.json 含 journal 目录", "journal" in _jn.load_cfg().get("dirs", {}))
_td = Path(_tf.mkdtemp())
_ojp, _ojd = _jn.journal_path, _jn.journal_dir
_jn.journal_path = lambda: _td / "decisions.jsonl"
_jn.journal_dir = lambda: _td
try:
    _r = _jn.add({"symbol": "NVDA.US", "direction": "long", "setup": "pullback", "horizon": 3,
                  "entry": 100.0, "stop": 92.0, "target": 110.0})
    check("journal.add 记录为 open", _r["status"] == "open" and _r["id"])
    _r2 = _jn.add({"symbol": "AMD.US", "direction": "short", "setup": "breakout", "horizon": 5,
                   "entry": 200.0, "stop": 210.0, "target": 180.0})
    check("journal 追加两条", len(_jn._load()) == 2)
    check("journal 未对账时 stats 为空", _jn.stats() == {})
finally:
    _jn.journal_path, _jn.journal_dir = _ojp, _ojd

# ---- 预测校准（calib，2027-01-02 新增）----
import calib as _cal
import json as _json
_td2 = Path(_tf.mkdtemp())
_sig = _td2 / "signals.jsonl"
_sig.write_text("\n".join(_json.dumps(x) for x in [
    {"ts": "2026-12-30T06:04:31+08:00", "symbol": "X.US", "close": 100.0, "grade": "C", "action": "观察", "regime": "TREND_UP"},
    {"ts": "2026-12-31T06:01:16+08:00", "symbol": "X.US", "close": 98.0, "grade": "D", "action": "空仓/不追多", "regime": "TREND_DOWN"},
    {"ts": "2027-01-02T10:00:00+08:00", "symbol": "X.US", "close": 96.0, "grade": "C", "action": "观察", "regime": "TREND_DOWN"},
]), encoding="utf-8")
_res = _cal.run(_sig)
check("calib: 休市日（1-2）快照被过滤", len(_res["days"]) == 2)
check("calib: 次日收益 = (98/100-1) = -2%", _res["n_pairs"] == 1 and abs(_res["pairs"][0]["ret_pct"] + 2.0) < 1e-6)
_g = _res["by_grade"]
check("calib: 按 grade 分组 C 得 -2%", _g.get("C", {}).get("n") == 1 and abs(_g["C"]["avg_ret_pct"] + 2.0) < 1e-6)

# ---- 校准多日游标 + 可统计性结论（2027-01-02）----
_td3 = Path(_tf.mkdtemp())
_sig3 = _td3 / "signals.jsonl"
_rows3 = []
for i, (d, px) in enumerate([("2026-12-28", 100.0), ("2026-12-29", 102.0),
                             ("2026-12-30", 101.0), ("2026-12-31", 104.0)]):
    _rows3.append({"ts": f"{d}T06:00:00+08:00", "symbol": "X.US", "close": px,
                   "grade": "C", "action": "观察", "regime": "NEUTRAL"})
_sig3.write_text("\n".join(_json.dumps(x) for x in _rows3), encoding="utf-8")
_r3 = _cal.run(_sig3, horizon=3)
check("calib: horizon=3 → 12-28 对 12-31（+4.0%）", _r3["n_pairs"] == 1 and abs(_r3["pairs"][0]["ret_pct"] - 4.0) < 1e-6)
check("calib: 样本 <30 → verdict 明说只记录不解读", "只记录不解读" in _r3["verdict"])
_r2 = _cal.run(_sig3, horizon=1)
check("calib: horizon=1 → 3 对样本", _r2["n_pairs"] == 3)

# prune：非交易日残留清理（2027-01-02）
_td4 = Path(_tf.mkdtemp())
_sig4 = _td4 / "signals.jsonl"
_sig4.write_text("\n".join(_json.dumps(x) for x in [
    {"ts": "2026-12-30T06:00:00+08:00", "symbol": "X.US", "close": 100.0, "grade": "C"},
    {"ts": "2027-01-02T10:00:00+08:00", "symbol": "X.US", "close": 101.0, "grade": "C"},
    {"ts": "2027-01-01T10:00:00+08:00", "symbol": "Y.US", "close": 50.0, "grade": "B"},
]), encoding="utf-8")
_pr = _cal.prune_non_trading(_sig4)
check("prune: 移除 2 条非交易日（1-2 周六 / 1-1 假日），保留 1 条", _pr["removed"] == 2 and _pr["kept"] == 1)
check("prune: 文件只剩交易日那一行", len(_sig4.read_text(encoding="utf-8").splitlines()) == 1)

# ═══════════════════════════════════════════════════════════════════
# journal.review 未成交处理 + track regime 冲突（2027-01-02 修复）
# ═══════════════════════════════════════════════════════════════════
import data_adapter as _da

class _FakeProv:
    def __init__(self, df):
        self._df = df
    def kline(self, symbol, period="day", count=250, **kw):
        return self._df.copy()
    def quote(self, symbols):
        return []

_dates = pd.bdate_range("2026-01-05", periods=40)

def _mk(o=100.0, h=101.0, l=99.0, c=100.0, mods=None):
    """构造日线；mods = {row_index: dict(high=, low=, close=, open=)}"""
    df = pd.DataFrame({"open": o, "high": h, "low": l, "close": c, "volume": 1_000_000.0},
                      index=_dates)
    for i, m in (mods or {}).items():
        for k, v in m.items():
            df.iloc[i, df.columns.get_loc(k)] = v
    return df

_tdj = Path(_tf.mkdtemp())
_ojp2, _ojd2 = _jn.journal_path, _jn.journal_dir
_ojn_gp = _da.get_provider
_jn.journal_path = lambda: _tdj / "decisions.jsonl"
_jn.journal_dir = lambda: _tdj
try:
    # A) 从未触及入场区间 → expired，不进统计
    _jn._save([])
    _rA = _jn.add({"symbol": "AAA.US", "direction": "long", "setup": "thesis", "horizon": 5,
                   "entry": 90.0, "entry_high": 95.0, "stop": 70.0, "target": 130.0,
                   "created": "2026-01-05 00:00"})
    _da.get_provider = lambda *a, **k: _FakeProv(_mk())    # low 99 > 95，永不到区间
    _jn.review(today="2026-02-01")
    _rowA = _jn._load()[0]
    check("review: 未触及区间 → expired/unfilled（不再按 entry 假成交）",
          _rowA["status"] == "expired" and _rowA["outcome"] == "unfilled"
          and _rowA["exit_reason"] == "unfilled" and "ret_pct" not in _rowA)
    check("review: expired 不计入 stats", _jn.stats() == {})

    # B) 触及但未 fill → simulated_fill（做多按区间上沿 95 保守成交，从触价日起算）
    _jn._save([])
    _jn.add({"symbol": "BBB.US", "direction": "long", "setup": "thesis", "horizon": 5,
             "entry": 90.0, "entry_high": 95.0, "stop": 70.0, "target": 130.0,
             "created": "2026-01-05 00:00"})
    # row1 (2026-01-06) 低点 94 进入 [90,95]；之后价格 100
    _dfB = _mk(mods={1: {"low": 94.0}})
    _da.get_provider = lambda *a, **k: _FakeProv(_dfB)
    _jn.review(today="2026-02-01")
    _rowB = _jn._load()[0]
    check("review: 触及区间 → simulated_fill 按上沿 95 成交",
          _rowB.get("simulated_fill") is True and _rowB.get("entry_actual") == 95.0
          and _rowB.get("filled_at") == "2026-01-06")
    check("review: 模拟成交从触价日起算（h=5 含首日 → exit=01-12，ret=+5.26%）",
          _rowB.get("exit_date") == "2026-01-12" and abs(_rowB.get("ret_pct", 0) - 5.26) < 0.02)
    check("review: 模拟成交 outcome=win 且带 fill_note",
          _rowB.get("outcome") == "win" and "首次触及" in (_rowB.get("fill_note") or ""))

    # C) 做空触及 → 按区间下沿（最差卖价）成交
    _jn._save([])
    _jn.add({"symbol": "CCC.US", "direction": "short", "setup": "thesis", "horizon": 5,
             "entry": 110.0, "entry_high": 120.0, "stop": 125.0, "target": 90.0,
             "created": "2026-01-05 00:00"})
    _dfC = _mk(c=100.0, l=99.0, h=101.0, mods={2: {"high": 121.0, "low": 99.0}})
    _da.get_provider = lambda *a, **k: _FakeProv(_dfC)
    _jn.review(today="2026-02-01")
    _rowC = _jn._load()[0]
    check("review: 做空模拟成交取下沿 110（最差卖价）",
          _rowC.get("simulated_fill") is True and _rowC.get("entry_actual") == 110.0
          and _rowC.get("filled_at") == "2026-01-07")

    # D) 用户已 fill → 用真实 entry_actual / filled_at（不被模拟覆盖）
    _jn._save([])
    _rD = _jn.add({"symbol": "DDD.US", "direction": "long", "setup": "thesis", "horizon": 5,
                   "entry": 90.0, "entry_high": 95.0, "stop": 70.0, "target": 130.0,
                   "created": "2026-01-05 00:00", "probability": 0.6})
    _jn.fill(_rD["id"], entry=93.5, date_s="2026-01-06")
    _da.get_provider = lambda *a, **k: _FakeProv(_mk())
    _jn.review(today="2026-02-01")
    _rowD = _jn._load()[0]
    check("review: 已 fill 的卡仍用真实成交价",
          _rowD.get("simulated_fill") is None and _rowD.get("entry_actual") == 93.5
          and _rowD.get("status") == "reviewed"
          and abs(_rowD.get("ret_pct", 0) - (100 / 93.5 - 1) * 100) < 0.05)

    # F) 数据还没覆盖到到期日 → 不能判到期（2027-01-02 实盘事故回归：10 日卡在 2 天数据后被误对账）
    _jn._save([])
    _jn.add({"symbol": "GGG.US", "direction": "long", "setup": "thesis", "horizon": 10,
             "entry": 133.0, "entry_high": 137.0, "stop": 127.0, "target": 158.0,
             "created": "2026-01-05 00:00"})
    _df_short = _mk(mods={1: {"low": 134.0}}).iloc[:3]          # 只有 01-05/06/07 三根
    _da.get_provider = lambda *a, **k: _FakeProv(_df_short)
    _jn.review(today="2026-01-20")
    _rowF = _jn._load()[0]
    check("review: K线不够 h 根 → 保持 open（不提前对账 / 不转 expired）",
          _rowF["status"] == "open" and "ret_pct" not in _rowF and "simulated_fill" not in _rowF,
          )
    check("review: 提前 review 后 track 仍是未入场", 
          _jn.track(today="2026-01-20", prices={"GGG.US": 135.0})[0]["filled"] is False)

    # E) track regime 冲突标记（做多遇 TREND_DOWN → conflict；做空不冲突）
    import regime as _rgm
    _orig_detect = _rgm.detect
    try:
        _rgm.detect = lambda df, **kw: {"regime": "TREND_DOWN", "confidence": 0.6, "as_of": "2026-01-12"}
        _jn._save([])
        _jn.add({"symbol": "EEE.US", "direction": "long", "setup": "thesis", "horizon": 10,
                 "entry": 90.0, "entry_high": 95.0, "stop": 70.0, "target": 130.0,
                 "created": "2026-01-05 00:00"})
        _jn.add({"symbol": "FFF.US", "direction": "short", "setup": "thesis", "horizon": 10,
                 "entry": 110.0, "entry_high": 120.0, "stop": 125.0, "target": 90.0,
                 "created": "2026-01-05 00:00"})
        _da.get_provider = lambda *a, **k: _FakeProv(_mk())
        _it = _jn.track(today="2026-01-12")
        _long = [x for x in _it if x["symbol"] == "EEE.US"][0]
        _short = [x for x in _it if x["symbol"] == "FFF.US"][0]
        check("track: 做多卡遇 TREND_DOWN 标 regime_conflict",
              _long.get("regime") == "TREND_DOWN" and _long.get("regime_conflict") is True)
        check("track: 做空卡遇 TREND_DOWN 不算冲突", _short.get("regime_conflict") is False)
        _txt = _jn.format_track(_it)
        check("track 文本: 冲突行带 ⛔ regime 冲突", "⛔ regime 冲突" in _txt and "TREND_DOWN" in _txt)
    finally:
        _rgm.detect = _orig_detect
finally:
    _jn.journal_path, _jn.journal_dir = _ojp2, _ojd2
    _da.get_provider = _ojn_gp

print(f"\n结果：{PASS} 通过 / {FAIL} 失败")
sys.exit(1 if FAIL else 0)
