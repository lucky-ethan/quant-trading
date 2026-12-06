"""市场规则层：把不同市场的交易制度差异集中到这里

核心能力：
  - 按代码识别所属市场（.US / .SH / .SZ / .HK / .BJ）
  - 涨跌停判断（A股必需：涨停买不到、跌停卖不掉）
  - 手数取整（A股 100 股、港股每手不一）
  - 单边成本估算（含印花税/过户费/佣金）
  - 战法可用性校验（如 A股禁用日内网格）

用法：
    from markets import get_market, limit_pct, is_limit_up, round_lot, round_trip_cost_bp
    m = get_market("600519.SH")          # → CN 配置
    is_limit_up("600519.SH", 1513.0, 1485.0)   # → True/False
"""
from __future__ import annotations

import json
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
MARKET_DIR = BASE / "config" / "markets"

_cache: dict[str, dict] = {}

SUFFIX_TO_MARKET = {
    ".US": "US",
    ".SH": "CN", ".SZ": "CN", ".BJ": "CN", ".SS": "CN",
    ".HK": "HK",
}


# ---------------------------------------------------------------- 加载

def load_market(market: str) -> dict:
    market = market.upper()
    if market in _cache:
        return _cache[market]
    p = MARKET_DIR / f"{market.lower()}.json"
    if not p.exists():
        raise FileNotFoundError(f"找不到市场配置：{p}")
    cfg = json.loads(p.read_text(encoding="utf-8"))
    _cache[market] = cfg
    return cfg


def detect_market(symbol: str) -> str:
    """按后缀识别市场。"""
    s = symbol.upper()
    for suf, mkt in SUFFIX_TO_MARKET.items():
        if s.endswith(suf):
            return mkt
    raise ValueError(f"无法识别市场：{symbol}（需 .US/.SH/.SZ/.BJ/.HK 后缀）")


def get_market(symbol_or_market: str) -> dict:
    """接受代码（600519.SH）或市场名（CN）。"""
    s = symbol_or_market.upper()
    if s in ("US", "CN", "HK"):
        return load_market(s)
    return load_market(detect_market(s))


# ---------------------------------------------------------------- 涨跌停

def board_of(symbol: str) -> str:
    """判断 A股板块，用于确定涨跌幅限制。"""
    s = symbol.upper()
    code = s.split(".")[0]
    if s.endswith(".BJ"):
        return "bj"
    if code.startswith("688") or code.startswith("689"):
        return "star"          # 科创板 20%
    if code.startswith("300") or code.startswith("301"):
        return "gem"           # 创业板 20%
    if code.startswith("8") or code.startswith("4"):
        return "bj"            # 北交所 30%
    return "main"              # 主板 10%


def limit_pct(symbol: str, is_st: bool = False) -> float | None:
    """返回该标的的涨跌幅限制（小数）。无限制返回 None。"""
    mkt = detect_market(symbol)
    cfg = load_market(mkt)
    pl = cfg.get("price_limit")
    if not pl:
        return None
    if mkt != "CN":
        return None
    if is_st:
        return pl.get("st", 0.05)
    return pl.get(board_of(symbol), pl.get("main", 0.10))


def limit_prices(symbol: str, prev_close: float, is_st: bool = False) -> tuple[float | None, float | None]:
    """返回 (涨停价, 跌停价)，四舍五入到 0.01（A股规则）。"""
    pct = limit_pct(symbol, is_st)
    if pct is None or not prev_close:
        return None, None
    up = round(prev_close * (1 + pct), 2)
    dn = round(prev_close * (1 - pct), 2)
    return up, dn


def is_limit_up(symbol: str, close: float, prev_close: float,
                is_st: bool = False, tol: float = 0.001) -> bool:
    """是否涨停（买不到）。tol 容差防止浮点误差。"""
    up, _ = limit_prices(symbol, prev_close, is_st)
    if up is None:
        return False
    return close >= up - tol


def is_limit_down(symbol: str, close: float, prev_close: float,
                  is_st: bool = False, tol: float = 0.001) -> bool:
    """是否跌停（卖不掉）。"""
    _, dn = limit_prices(symbol, prev_close, is_st)
    if dn is None:
        return False
    return close <= dn + tol


# ---------------------------------------------------------------- 手数

def lot_size(symbol: str, hk_lots: dict[str, int] | None = None) -> int:
    """最小交易单位。港股需查表，缺失时按 100 保守估计。"""
    mkt = detect_market(symbol)
    if mkt == "HK":
        if hk_lots and symbol.upper() in hk_lots:
            return hk_lots[symbol.upper()]
        return 100          # 保守默认，实盘须替换为真实每手股数
    return int(load_market(mkt).get("lot_size") or 1)


def round_lot(shares: float, symbol: str, hk_lots: dict[str, int] | None = None) -> int:
    """向下取整到最小交易单位的整数倍。"""
    lot = lot_size(symbol, hk_lots)
    if lot <= 1:
        return int(shares)
    return int(shares // lot * lot)


# ---------------------------------------------------------------- 成本

def round_trip_cost_bp(symbol: str, side: str = "both") -> float:
    """估算单边/双边成本（bp = 万分之一）。

    包含：佣金 + 印花税 + 过户费/交易费
    滑点不在此计算，由回测的 cost_bp 另行叠加。
    """
    mkt = detect_market(symbol)
    cfg = load_market(mkt)
    commission = float(cfg.get("commission_bp", 0.0))
    duty = cfg.get("stamp_duty") or {}
    transfer = float(cfg.get("transfer_fee", 0.0)) * 10_000
    sec = float(cfg.get("sec_fee", 0.0)) * 10_000
    tf = float(cfg.get("trading_fee", 0.0)) * 10_000

    buy = commission + float(duty.get("buy", 0)) * 10_000 + transfer
    sell = commission + float(duty.get("sell", 0)) * 10_000 + transfer + sec + tf

    if side == "buy":
        return round(buy, 2)
    if side == "sell":
        return round(sell, 2)
    return round((buy + sell) / 2, 2)


def slippage_bp(symbol: str) -> float:
    """按市场给一个保守的滑点假设。"""
    mkt = detect_market(symbol)
    return {"US": 3.0, "HK": 8.0, "CN": 8.0}.get(mkt, 5.0)


def total_cost_bp(symbol: str, side: str = "both") -> float:
    """单边总成本 = 交易成本 + 滑点，用于回测。"""
    return round(round_trip_cost_bp(symbol, side) + slippage_bp(symbol), 2)


# ---------------------------------------------------------------- 战法校验

def strategy_allowed(symbol: str, strategy: str) -> tuple[bool, str]:
    """检查某战法在该市场是否可用。返回 (可用, 原因)。"""
    cfg = get_market(symbol)
    disabled = cfg.get("disabled_strategies") or {}
    if strategy in disabled:
        return False, disabled[strategy]
    enabled = cfg.get("enabled_strategies") or []
    if enabled and strategy not in enabled:
        return False, f"{cfg['name']}未启用该战法（enabled: {', '.join(enabled)}）"
    return True, ""


def can_intraday(symbol: str) -> bool:
    return bool(get_market(symbol).get("allow_intraday", False))


def benchmark_of(market: str) -> str:
    return load_market(market).get("benchmark", "SPY.US")


def vix_proxy_of(market: str) -> str | None:
    return load_market(market).get("vix_proxy")


# ---------------------------------------------------------------- CLI

if __name__ == "__main__":
    import sys

    syms = sys.argv[1:] or ["NVDA.US", "600519.SH", "300750.SZ", "688981.SH", "700.HK"]
    for s in syms:
        try:
            cfg = get_market(s)
            pct = limit_pct(s)
            print(f"{s:<12} 市场={cfg['market']:<3} 币种={cfg['currency']:<4} "
                  f"手数={lot_size(s):<4} 涨跌停={'无' if pct is None else f'{pct*100:.0f}%':<5} "
                  f"成本(单边)={total_cost_bp(s):.1f}bp  T+0={'是' if cfg['allow_intraday'] else '否'}")
        except Exception as e:
            print(f"{s:<12} ❌ {e}")
