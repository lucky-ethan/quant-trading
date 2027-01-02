"""美股量化数据适配层（可插拔）

默认使用 Longbridge CLI 取数，预留 CSV / yfinance / Tushare 接口。

用法：
    from data_adapter import get_provider
    p = get_provider()
    df = p.kline("NVDA.US", "day", 250)     # DataFrame: open/high/low/close/volume
    qs = p.quote(["NVDA.US", "SPY.US"])     # list[dict]

扩展一个新数据源只需：
    1) 继承 DataProvider，实现 quote() 与 kline()
    2) 注册到 PROVIDERS
"""
from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Iterable

import pandas as pd

# ---------------------------------------------------------------- 异常

class DataError(RuntimeError):
    """取数失败（命令报错、权限不足、数据为空等）。"""


# ---------------------------------------------------------------- 基类

class DataProvider(ABC):
    """统一数据接口。子类至少要实现 quote / kline。"""

    name = "base"

    @abstractmethod
    def quote(self, symbols: Iterable[str]) -> list[dict]:
        """返回报价列表，字段至少含 symbol/last/prev_close/change_pct。"""

    @abstractmethod
    def kline(self, symbol: str, period: str = "day", count: int = 250) -> pd.DataFrame:
        """返回 DataFrame，索引为 DatetimeIndex，列 open/high/low/close/volume。"""

    # 可选能力，默认不支持
    def news(self, symbol: str, count: int = 10) -> list[dict]:
        return []

    def news_detail(self, news_id: str) -> dict:
        return {}

    def depth(self, symbol: str) -> dict:
        raise DataError(f"{self.name} 不支持盘口深度")


# ---------------------------------------------------------------- Longbridge

_PERIOD_ALIAS = {
    "60m": "1h", "60min": "1h", "hour": "1h", "1hour": "1h",
    "d": "day", "1d": "day", "daily": "day",
    "w": "week", "weekly": "week",
    "m": "month", "1mo": "month", "monthly": "month",
}


class LongbridgeProvider(DataProvider):
    """通过 longbridge CLI 取数（需已 `longbridge auth login`）。"""

    name = "longbridge"

    # 这些错误重试也没用（权限/鉴权/参数问题），直接抛
    _PERMANENT_HINTS = (
        "301604", "no quote access", "permission", "permission denied",
        "unauthorized", "token", "scope", "invalid", "not found",
    )

    def __init__(self, cli: str = "longbridge", timeout: int = 30, cache: bool = True,
                 retries: int = 1):
        self.cli = cli
        self.timeout = timeout
        self.cache = cache
        self.retries = retries
        self._mem: dict[str, list[dict]] = {}
        self._lock = threading.Lock()

    # -- 底层调用 --------------------------------------------------
    def _run(self, args: list[str]) -> list | dict:
        """调用 CLI。瞬时故障（并发下偶发的空返回/退出码非 0）重试一次。

        起因：scan 的 market_context 会并行起 5 个 CLI 子进程，偶发某个
        调用返回非 0，单个子进程失败会让整个市况判定抛 RuntimeError。
        权限类错误不重试，直接抛。
        """
        cmd = [self.cli, *args, "--format", "json"]
        last_err = None
        for attempt in range(self.retries + 1):
            try:
                r = subprocess.run(cmd, capture_output=True, text=True, timeout=self.timeout)
            except FileNotFoundError as e:
                raise DataError(
                    "找不到 longbridge 命令。请先安装并登录：\n"
                    "  brew install --cask longbridge/tap/longbridge-terminal\n"
                    "  longbridge auth login"
                ) from e
            except subprocess.TimeoutExpired as e:
                last_err = DataError(f"取数超时：{' '.join(cmd)}")
                if attempt < self.retries:
                    time.sleep(0.8)
                    continue
                raise last_err from e

            out = (r.stdout or "").strip()
            if r.returncode == 0 and out:
                try:
                    data = json.loads(out)
                except json.JSONDecodeError as e:
                    raise DataError(f"无法解析 JSON：{out[:200]}") from e
                # 退出码 0 但响应体是 {"error": ...} —— 不能当成功
                if isinstance(data, dict) and "error" in data:
                    raise DataError(f"longbridge 报错：{str(data['error'])[:300]}")
                return data

            msg = (r.stderr or out or "").strip()
            last_err = DataError(f"longbridge 报错：{msg[:400] or '空返回'}")
            if any(h in msg.lower() for h in self._PERMANENT_HINTS):
                raise last_err
            if attempt < self.retries:
                time.sleep(0.8)
                continue
            raise last_err
        raise last_err  # pragma: no cover

    # -- 报价 ------------------------------------------------------
    def quote(self, symbols: Iterable[str]) -> list[dict]:
        symbols = [s for s in symbols if s]
        if not symbols:
            return []
        # CLI 单次批量上限保守取 50，分批
        out: list[dict] = []
        for i in range(0, len(symbols), 50):
            raw = self._run(["quote", *symbols[i:i + 50]])
            if isinstance(raw, dict):
                raw = [raw]
            for q in raw:
                out.append(self._norm_quote(q))
        return out

    @staticmethod
    def _norm_quote(q: dict) -> dict:
        def f(v, default=None):
            try:
                return float(v)
            except (TypeError, ValueError):
                return default

        last = f(q.get("last") if q.get("last") is not None else q.get("last_done"))
        prev = f(q.get("prev_close"))
        chg = f(q.get("change_percentage"))
        if chg is None and last is not None and prev:
            chg = (last - prev) / prev * 100
        return {
            "symbol": q.get("symbol"),
            "last": last,
            "prev_close": prev,
            "open": f(q.get("open")),
            "high": f(q.get("high")),
            "low": f(q.get("low")),
            "volume": f(q.get("volume")),
            "turnover": f(q.get("turnover")),
            "change_pct": chg,
            "status": q.get("status"),
            "pre_market": q.get("pre_market"),
            "post_market": q.get("post_market"),
            "overnight": q.get("overnight"),
        }

    # -- K 线 ------------------------------------------------------
    def kline(self, symbol: str, period: str = "day", count: int = 250,
              adjust: str = "forward", session: str = "intraday") -> pd.DataFrame:
        period = _PERIOD_ALIAS.get(period.lower(), period.lower())
        key = f"{symbol}|{period}|{count}|{adjust}|{session}"
        if self.cache:
            with self._lock:
                if key in self._mem:
                    return self._mem[key].copy()

        raw = self._run([
            "kline", symbol, "--period", period, "--count", str(count),
            "--adjust", adjust, "--session", session,
        ])
        if not isinstance(raw, list) or not raw:
            raise DataError(f"{symbol} 无 K 线数据")

        df = pd.DataFrame(raw)
        for c in ("open", "high", "low", "close", "volume", "turnover"):
            if c in df.columns:
                df[c] = pd.to_numeric(df[c], errors="coerce")
        if "time" not in df.columns:
            raise DataError(f"{symbol} K 线缺少 time 字段，实际字段：{list(df.columns)}")
        df["time"] = pd.to_datetime(df["time"])
        df = df.set_index("time").sort_index()
        keep = [c for c in ("open", "high", "low", "close", "volume", "turnover") if c in df]
        df = df[keep].dropna(subset=["close"])
        if df.empty:
            raise DataError(f"{symbol} K 线清洗后为空")

        if self.cache:
            with self._lock:
                self._mem[key] = df
        return df.copy()

    # -- 新闻 ------------------------------------------------------
    def news(self, symbol: str, count: int = 10) -> list[dict]:
        """个股新闻列表（标题级）。count 会传给 CLI —— 默认只返回 20 条，
        算「新闻密度」时需要更多样本（40 条），否则基线会被截断抬高。"""
        try:
            raw = self._run(["news", symbol, "--count", str(max(int(count), 10))])
        except DataError:
            return []
        if isinstance(raw, dict):
            raw = raw.get("news") or raw.get("items") or []
        return raw[:count] if isinstance(raw, list) else []

    def news_detail(self, news_id: str) -> dict:
        """单条新闻正文（title/content）。失败返回 {}，调用方自行降级。"""
        if not news_id:
            return {}
        try:
            raw = self._run(["news", "detail", str(news_id)])
        except DataError:
            return {}
        return raw if isinstance(raw, dict) else {}


# ---------------------------------------------------------------- CSV

class CSVProvider(DataProvider):
    """本地 CSV 留口子。

    目录结构（文件名即代码）：
        data_dir/
            NVDA.US_day.csv      # 列: time,open,high,low,close,volume
            SPY.US_day.csv

    也支持不带周期的 NVDA.US.csv。
    """

    name = "csv"

    def __init__(self, data_dir: str | Path):
        self.dir = Path(data_dir).expanduser()
        if not self.dir.exists():
            raise DataError(f"CSV 目录不存在：{self.dir}")

    def _path(self, symbol: str, period: str) -> Path:
        for name in (f"{symbol}_{period}.csv", f"{symbol}.csv"):
            p = self.dir / name
            if p.exists():
                return p
        raise DataError(f"找不到 {symbol} 的 CSV（{self.dir}）")

    def kline(self, symbol: str, period: str = "day", count: int = 250) -> pd.DataFrame:
        df = pd.read_csv(self._path(symbol, period))
        tcol = "time" if "time" in df.columns else ("date" if "date" in df.columns else df.columns[0])
        df[tcol] = pd.to_datetime(df[tcol])
        df = df.set_index(tcol).sort_index()
        for c in ("open", "high", "low", "close", "volume"):
            if c in df.columns:
                df[c] = pd.to_numeric(df[c], errors="coerce")
        return df.tail(count).copy()

    def quote(self, symbols: Iterable[str]) -> list[dict]:
        out = []
        for s in symbols:
            df = self.kline(s, "day", 2)
            last, prev = float(df["close"].iloc[-1]), float(df["close"].iloc[-2])
            out.append({"symbol": s, "last": last, "prev_close": prev,
                        "change_pct": (last - prev) / prev * 100, "status": "CSV"})
        return out


# ---------------------------------------------------------------- 预留

class YFinanceProvider(DataProvider):
    """预留：pip install yfinance 后实现。"""

    name = "yfinance"

    def quote(self, symbols):
        raise DataError("YFinanceProvider 尚未实现（预留接口）")

    def kline(self, symbol, period="day", count=250):
        raise DataError("YFinanceProvider 尚未实现（预留接口）")


class TushareProvider(DataProvider):
    """预留：如需 A 股数据可在此实现。"""

    name = "tushare"

    def quote(self, symbols):
        raise DataError("TushareProvider 尚未实现（预留接口）")

    def kline(self, symbol, period="day", count=250):
        raise DataError("TushareProvider 尚未实现（预留接口）")


# ---------------------------------------------------------------- 工具

def _as_date(v):
    """把 date / datetime / str 统一成 date；失败返回 None"""
    from datetime import date as _d, datetime as _dt
    if v is None:
        return None
    if isinstance(v, _dt):
        return v.date()
    if isinstance(v, _d):
        return v
    s = str(v).strip()
    if not s:
        return None
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y%m%d"):
        try:
            return _dt.strptime(s[:10], fmt).date()
        except ValueError:
            continue
    return None


def kline_integrity(df: pd.DataFrame, requested_count: int | None = None,
                    requested_start=None) -> dict:
    """K 线完整性检查——检测"返回 200 但数据被截断"的静默错误。

    为什么需要：API 返回非空、状态正常，但行数被打满上限且首根日期晚于
    请求起始日，说明数据被截断了。用截断数据算 ADX/MA，结果全错且不自知。

    判定逻辑（借鉴 daily_stock_analysis）：
        行数 == 请求上限 且 首根日期 > 请求起始日  → 疑似截断

    返回
    ----
    {
      "ok": bool,              # 数据是否可信
      "actual": 实际根数,
      "requested": 请求根数,
      "first_date": 首根日期,
      "last_date": 末根日期,
      "issues": [问题描述...],
      "truncated": bool,       # 是否疑似截断
    }
    """
    out = {
        "ok": True,
        "actual": None,
        "requested": requested_count,
        "first_date": None,
        "last_date": None,
        "issues": [],
        "truncated": False,
    }

    if df is None or len(df) == 0:
        out.update({"ok": False, "actual": 0,
                    "issues": ["K 线为空"]})
        return out

    n = len(df)
    out["actual"] = n

    try:
        first = df.index[0]
        last = df.index[-1]
        first_date = first.date() if hasattr(first, "date") else first
        last_date = last.date() if hasattr(last, "date") else last
        out["first_date"] = str(first_date)
        out["last_date"] = str(last_date)
    except Exception:
        first_date = None

    # 1) 空值/零价检查
    try:
        if df["close"].isna().any():
            out["issues"].append(f"收盘价含 {int(df['close'].isna().sum())} 个空值")
        if (df["close"] <= 0).any():
            out["issues"].append(f"存在 {int((df['close'] <= 0).sum())} 个非正价格")
    except (KeyError, AttributeError):
        pass

    # 2) 截断检测：打满上限 + 首日偏晚
    if requested_count and first_date is not None and requested_start is not None:
        try:
            req_date = _as_date(requested_start)
            if req_date is not None and n >= requested_count and first_date > req_date:
                out["truncated"] = True
                out["issues"].append(
                    f"疑似截断：请求 {requested_count} 根，实际 {n} 根"
                    f"（已打满上限），但首根为 {first_date}，晚于期望 {req_date}")
        except Exception:
            pass

    # 3) 根数明显不足（对比策略所需最小长度）
    if requested_count and n < requested_count * 0.5:
        out["issues"].append(
            f"根数偏少：请求 {requested_count}，实际 {n}（可能是次新股或数据源缺失）")

    out["ok"] = (not out["truncated"]) and not any(
        "空值" in i or "非正价格" in i for i in out["issues"])
    return out


def completed_bars(df: pd.DataFrame, close_hour: int = 16,
                   tz: str = "America/New_York",
                   now: "datetime | None" = None) -> pd.DataFrame:
    """丢掉"正在形成中"的最后一根 K 线，避免未来函数。

    若最后一根 K 线的日期是今天、且美东时间尚未收盘，则剔除它。
    now: 可注入当前时间（测试用；2027-01-02 修「时间脆弱测试」——纽约夜间跑测试会误报）。
    """
    if df is None or df.empty:
        return df
    try:
        from datetime import datetime
        from zoneinfo import ZoneInfo

        now = now or datetime.now(ZoneInfo(tz))
        idx = df.index[-1]
        last_day = idx.tz_convert(tz).date() if getattr(idx, "tzinfo", None) else idx.date()
        if last_day == now.date() and now.hour < close_hour:
            return df.iloc[:-1]
    except Exception:
        pass
    return df


# ---------------------------------------------------------------- 工厂

PROVIDERS: dict[str, type[DataProvider]] = {
    "longbridge": LongbridgeProvider,
    "csv": CSVProvider,
    "yfinance": YFinanceProvider,
    "tushare": TushareProvider,
}

_provider: DataProvider | None = None

def get_provider(name: str | None = None, **kwargs) -> DataProvider:
    """获取数据源。优先级：参数 > 环境变量 QUANT_DATA_PROVIDER > longbridge。"""
    global _provider
    name = (name or os.getenv("QUANT_DATA_PROVIDER") or "longbridge").lower()

    if name == "csv":
        data_dir = kwargs.pop("data_dir", None) or os.getenv("QUANT_CSV_DIR", "./data")
        return CSVProvider(data_dir, **kwargs)

    if _provider is not None and name == getattr(_provider, "name", None):
        return _provider
    if name not in PROVIDERS:
        raise DataError(f"未知数据源：{name}，可选：{list(PROVIDERS)}")
    _provider = PROVIDERS[name](**kwargs)  # type: ignore[call-arg]
    return _provider


if __name__ == "__main__":
    p = get_provider()
    print("provider:", p.name)
    print(p.kline("NVDA.US", "day", 5)[["close"]].to_string())
    print(p.quote(["NVDA.US", "SPY.US", ".VIX.US"]))

def trading_days(market: str = "US", start: str | None = None,
                 end: str | None = None, cli: str = "longbridge") -> dict:
    """交易日历（含半日市）。失败返回 {}，调用方自行降级。

    返回：{"trading_days": [...], "half_trading_days": [...]}
    """
    from datetime import date, timedelta
    start = start or date.today().isoformat()
    end = end or (date.today() + timedelta(days=30)).isoformat()
    # 注意：CLI 一次最多查询约 35 天，超过会报 301600 too many query days → 返回 {}
    cmd = [cli, "trading", "days", market, "--start", start, "--end", end,
           "--format", "json"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
        if r.returncode != 0:
            return {}
        data = json.loads((r.stdout or "").strip() or "{}")
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}
