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
import re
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
    """yfinance 备用源（2027-01-02 实现）：

    - 只做日/周/月 K 线（Yahoo 历史可回溯多年，但非官方接口、延迟/限流）；
    - quote 用最近 2 根日线收盘算涨跌幅（轻量，仅降级时用）；
    - 无新闻 / 盘口 / 实时。主源（Longbridge）挂了时由 FallbackProvider 自动切过来。
    """

    name = "yfinance"
    _INTERVAL = {"day": "1d", "week": "1wk", "month": "1mo"}

    def __init__(self, **kw):
        self._mem: dict = {}

    @staticmethod
    def _yf_symbol(symbol: str) -> str:
        s = str(symbol).strip().upper()
        if s.endswith(".US"):
            return s[:-3]
        if s.endswith(".SH"):
            return s[:-3] + ".SS"
        if s.endswith(".HK"):
            return s[:-3].lstrip("0").zfill(4) + ".HK"
        return s

    def kline(self, symbol: str, period: str = "day", count: int = 250, **kw):
        p = _PERIOD_ALIAS.get(str(period).lower(), str(period).lower())
        iv = self._INTERVAL.get(p)
        if not iv:
            raise DataError(f"yfinance 备用源只支持日/周/月 K 线（收到 {period}）")
        key = (symbol, iv, int(count))
        if key in self._mem:
            return self._mem[key].copy()
        try:
            import yfinance as _yf
        except Exception as e:  # noqa: BLE001
            raise DataError(f"yfinance 未安装，无法降级：{type(e).__name__}") from e
        sym = self._yf_symbol(symbol)
        try:
            h = _yf.Ticker(sym).history(period="max", interval=iv, auto_adjust=True)
        except Exception as e:  # noqa: BLE001
            raise DataError(f"yfinance {symbol} 取数失败：{type(e).__name__}: {str(e)[:80]}") from e
        if h is None or len(h) == 0:
            raise DataError(f"yfinance {symbol} 无数据")
        df = h.rename(columns=str.lower)
        cols = [c for c in ("open", "high", "low", "close", "volume") if c in df.columns]
        if "close" not in cols:
            raise DataError(f"yfinance {symbol} 返回缺少 close 列")
        df = df[cols].copy()
        idx = pd.to_datetime(df.index)
        if getattr(idx, "tz", None) is not None:
            idx = idx.tz_localize(None)
        df.index = idx
        df = df.sort_index().tail(int(count)).dropna(subset=["close"])
        if df.empty:
            raise DataError(f"yfinance {symbol} 清洗后为空")
        self._mem[key] = df
        return df.copy()

    def quote(self, symbols):
        out = []
        for s in symbols:
            try:
                df = self.kline(s, "day", 5)
            except DataError:
                continue
            last = float(df["close"].iloc[-1])
            prev = float(df["close"].iloc[-2]) if len(df) > 1 else last
            out.append({"symbol": s, "last": round(last, 4), "prev_close": round(prev, 4),
                        "change_pct": round((last / prev - 1) * 100, 2) if prev else 0.0,
                        "source": "yfinance"})
        if not out:
            raise DataError("yfinance 备用源取不到任何报价")
        return out


class EastmoneyProvider(DataProvider):
    """东方财富备用源（2027-01-02 实现）：美股日线（前复权）+ 简易报价。

    为什么不用只有 yfinance：2027-01-01 Longbridge 挂掉同日 Yahoo 也在限流（yf_options 12-31 已被 429），
    只挂一个备用源等于没兜底。东财 push2his 接口实测稳定、无需 key、返回最近 1000 根日线
    （字段 date,open,close,high,low,volume），是当前环境下真正可用的日线兜底。
    市场编号：105=NASDAQ（NVDA/AAPL/QQQ）、106=NYSE（JPM）、107=AMEX/Arca（SPY/XLK）→ 自动探测并缓存。
    """

    name = "eastmoney"
    _MKTS = (105, 106, 107)

    def __init__(self, **kw):
        self._secid_cache: dict = {}
        self._mem: dict = {}
        self._down = False          # 本轮探测全失败（网络级）→ 后续直接跳过，避免每个标的都等 3×8s

    @staticmethod
    def _code(symbol: str) -> str:
        s = str(symbol).strip().upper()
        if s.endswith(".US"):
            return s[:-3]
        raise DataError(f"eastmoney 备用源只支持美股 .US（收到 {symbol}）")

    def _secid(self, symbol: str) -> str:
        if self._down:
            raise DataError("eastmoney 备用源本轮不可用（网络级失败）")
        if symbol in self._secid_cache:
            return self._secid_cache[symbol]
        code = self._code(symbol)
        import urllib.request
        net_err = 0
        for m in self._MKTS:
            secid = f"{m}.{code}"
            url = ("https://push2his.eastmoney.com/api/qt/stock/kline/get?"
                   f"secid={secid}&klt=101&fqt=1&lmt=1&end=20500101&fields1=f1,f2,f3&fields2=f51,f52")
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                raw = urllib.request.urlopen(req, timeout=8).read().decode("utf-8", "replace")
                d = json.loads(raw)
                if (d.get("data") or {}).get("klines"):
                    self._secid_cache[symbol] = secid
                    return secid
            except Exception:  # noqa: BLE001
                net_err += 1
                continue
        if net_err >= len(self._MKTS):
            self._down = True
            raise DataError("eastmoney 备用源本轮不可用（3 个市场编号都连接失败）")
        raise DataError(f"eastmoney 找不到 {symbol}（105/106/107 都无数据）")

    def kline(self, symbol: str, period: str = "day", count: int = 250, **kw):
        p = _PERIOD_ALIAS.get(str(period).lower(), str(period).lower())
        if p != "day":
            raise DataError(f"eastmoney 备用源只支持日线（收到 {period}）")
        key = (symbol, int(count))
        if key in self._mem:
            return self._mem[key].copy()
        secid = self._secid(symbol)
        import urllib.request
        want = max(1, min(int(count), 1000))
        url = ("https://push2his.eastmoney.com/api/qt/stock/kline/get?"
               f"secid={secid}&klt=101&fqt=1&lmt={want}&end=20500101"
               "&fields1=f1,f2,f3&fields2=f51,f52,f53,f54,f55,f56")
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            raw = urllib.request.urlopen(req, timeout=15).read().decode("utf-8", "replace")
            d = json.loads(raw)
            kl = (d.get("data") or {}).get("klines") or []
        except Exception as e:  # noqa: BLE001
            raise DataError(f"eastmoney {symbol} 取数失败：{type(e).__name__}: {str(e)[:80]}") from e
        if not kl:
            raise DataError(f"eastmoney {symbol} 无日线数据")
        rows = []
        for line in kl:
            parts = str(line).split(",")
            if len(parts) < 6:
                continue
            # 字段：date, open, close, high, low, volume
            rows.append((parts[0], float(parts[1]), float(parts[3]), float(parts[4]),
                         float(parts[2]), float(parts[5])))
        if not rows:
            raise DataError(f"eastmoney {symbol} 日线解析为空")
        df = pd.DataFrame(rows, columns=["date", "open", "high", "low", "close", "volume"])
        df["date"] = pd.to_datetime(df["date"])
        df = df.set_index("date").sort_index().tail(int(count))
        self._mem[key] = df
        return df.copy()

    def quote(self, symbols):
        out = []
        for s in symbols:
            try:
                df = self.kline(s, "day", 5)
            except DataError:
                continue
            last = float(df["close"].iloc[-1])
            prev = float(df["close"].iloc[-2]) if len(df) > 1 else last
            out.append({"symbol": s, "last": round(last, 4), "prev_close": round(prev, 4),
                        "change_pct": round((last / prev - 1) * 100, 2) if prev else 0.0,
                        "source": "eastmoney"})
        if not out:
            raise DataError("eastmoney 备用源取不到任何报价")
        return out


class TencentProvider(DataProvider):
    """腾讯行情备用源（2027-01-02 实现）：**只做实时报价快照**（qt.gtimg.cn，无需 key）。

    实测 2027-01-01 Longbridge 全天失联时腾讯行情仍可用（仅东财/南向等接口不可达）。
    不提供历史 K 线（腾讯美股日线只返回首尾两根，不能当历史用）→ kline 明确抛错。
    """

    name = "tencent"

    @staticmethod
    def _qcode(symbol: str) -> str:
        s = str(symbol).strip().upper()
        if s.endswith(".US"):
            return "us" + s[:-3]
        if s.endswith(".HK"):
            return "hk" + s[:-3].zfill(5)
        if s.endswith(".SH"):
            return "sh" + s[:-3]
        if s.endswith(".SZ"):
            return "sz" + s[:-3]
        return s

    def kline(self, symbol, period="day", count=250, **kw):
        raise DataError("tencent 备用源不提供历史 K 线（只做实时报价兜底）")

    def quote(self, symbols):
        import urllib.request
        out = []
        for s in symbols:
            code = self._qcode(s)
            try:
                req = urllib.request.Request(f"https://qt.gtimg.cn/q={code}",
                                             headers={"User-Agent": "Mozilla/5.0"})
                raw = urllib.request.urlopen(req, timeout=8).read().decode("gbk", "replace")
                m = re.search(r'="([^"]*)"', raw)
                parts = m.group(1).split("~") if m else []
                if len(parts) < 6:
                    continue
                last = float(parts[3])
                prev = float(parts[4])
                out.append({"symbol": s, "last": round(last, 4), "prev_close": round(prev, 4),
                            "change_pct": round((last / prev - 1) * 100, 2) if prev else 0.0,
                            "source": "tencent"})
            except Exception:  # noqa: BLE001
                continue
        if not out:
            raise DataError("tencent 备用源取不到任何报价")
        return out


# ---------------------------------------------------------------- 自动降级

# 每次「主源失败 → 备用源兜底」都会记到这里（进程级）；run_daily / scan 据此在报告里提示
FALLBACK_EVENTS: list[dict] = []


def fallback_events() -> list[dict]:
    """本进程内发生的降级事件（symbol / from / to / error）。"""
    return list(FALLBACK_EVENTS)


def clear_fallback_events() -> None:
    FALLBACK_EVENTS.clear()


class FallbackProvider(DataProvider):
    """主源（Longbridge）失败时按顺序切备用源（默认 东财 → yfinance），并把降级事件记下来。

    为什么：2027-01-01 Longbridge 全天不可达 → run_daily 只取到 SPY、scan 全挂、track 退出，
    一整天整条链空转。降级不追求等价（备用源只有日线、非官方/可能有延迟），只求
    「今天还有一份带标注的日线数据」而不是「没有数据却写通过」。
    """

    name = "fallback"

    def __init__(self, primary: DataProvider, backups=None, cache_dir: str | None = None):
        if backups is None:
            backups = [EastmoneyProvider(), YFinanceProvider(), TencentProvider()]
        elif not isinstance(backups, (list, tuple)):
            backups = [backups]
        self.primary = primary
        self.backups = list(backups)
        self.degraded = 0
        self.cache_dir = Path(cache_dir) if cache_dir else (
            Path(__file__).resolve().parent.parent / "output" / "cache" / "kline")

    def _cache_path(self, symbol: str, period: str = "day") -> Path:
        return self.cache_dir / f"{str(symbol).replace('.', '_')}_{period}.csv"

    def _write_cache(self, symbol: str, df, period: str = "day") -> None:
        """主源成功时顺手留一份日线缓存：全部备用源也挂掉时至少有「上一份」可读。"""
        try:
            if period not in ("day", "d", "1d") or df is None or len(df) == 0:
                return
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            df.tail(500).to_csv(self._cache_path(symbol, "day"))
        except Exception:  # noqa: BLE001
            pass

    def _read_cache(self, symbol: str, period: str = "day"):
        try:
            fp = self._cache_path(symbol, period if period in ("day", "d", "1d") else "day")
            if not fp.exists():
                return None
            df = pd.read_csv(fp, index_col=0, parse_dates=True)
            if df is None or len(df) == 0 or "close" not in df.columns:
                return None
            return df
        except Exception:  # noqa: BLE001
            return None

    @property
    def backup(self) -> DataProvider:
        """兼容单备用源写法：返回第一个备用源。"""
        return self.backups[0]

    def _note(self, symbol: str, err: Exception, target: DataProvider | None = None) -> None:
        self.degraded += 1
        FALLBACK_EVENTS.append({
            "symbol": str(symbol)[:60],
            "from": getattr(self.primary, "name", "?"),
            "to": getattr(target or self.backup, "name", "?"),
            "error": str(err)[:120],
        })

    def quote(self, symbols):
        syms = list(symbols)
        try:
            return self.primary.quote(syms)
        except DataError as e1:
            errs = []
            # 实时快照优先腾讯（实测最稳、无 key），再轮到东财 / yfinance
            order = sorted(self.backups, key=lambda b: 0 if getattr(b, "name", "") == "tencent" else 1)
            for b in order:
                try:
                    q = b.quote(syms)
                except Exception as e2:  # noqa: BLE001
                    errs.append(f"{getattr(b, 'name', '?')}: {str(e2)[:60]}")
                    continue
                self._note(",".join(syms[:3]), e1, b)
                return q
            raise DataError(f"主源失败（{str(e1)[:80]}）；备用源全部失败（{'；'.join(errs)}）") from e1

    def kline(self, symbol: str, period: str = "day", count: int = 250, **kw):
        try:
            df = self.primary.kline(symbol, period, count, **kw)
            self._write_cache(symbol, df, period)
            return df
        except DataError as e1:
            errs = []
            for b in self.backups:
                try:
                    df = b.kline(symbol, period, count)
                except Exception as e2:  # noqa: BLE001
                    errs.append(f"{getattr(b, 'name', '?')}: {str(e2)[:60]}")
                    continue
                self._note(symbol, e1, b)
                return df
            # 最后一道：本地缓存（主源上次成功时留的日线）——比「没有数据却写通过」强
            cached = self._read_cache(symbol, period)
            if cached is not None and len(cached) > 0:
                self.degraded += 1
                FALLBACK_EVENTS.append({
                    "symbol": str(symbol)[:60], "from": getattr(self.primary, "name", "?"),
                    "to": "本地缓存（可能滞后）", "error": str(e1)[:120],
                })
                return cached.tail(int(count)).copy()
            raise DataError(f"主源失败（{str(e1)[:80]}）；备用源全部失败（{'；'.join(errs)}）；无本地缓存") from e1

    def news(self, symbol: str, count: int = 10) -> list[dict]:
        return self.primary.news(symbol, count)

    def news_detail(self, news_id: str) -> dict:
        return self.primary.news_detail(news_id)

    def depth(self, symbol: str) -> dict:
        return self.primary.depth(symbol)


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
    """获取数据源。优先级：参数 > 环境变量 QUANT_DATA_PROVIDER > longbridge。

    默认主源为 Longbridge，外挂 yfinance 自动降级（`QUANT_FALLBACK=0` 可关闭；
    降级事件见 `fallback_events()`，run_daily 会在报告头标注）。
    """
    global _provider
    name = (name or os.getenv("QUANT_DATA_PROVIDER") or "longbridge").lower()

    if name == "csv":
        data_dir = kwargs.pop("data_dir", None) or os.getenv("QUANT_CSV_DIR", "./data")
        return CSVProvider(data_dir, **kwargs)

    if name == "longbridge" and os.getenv("QUANT_FALLBACK", "1") != "0":
        if _provider is not None and getattr(_provider, "name", "") == "fallback":
            return _provider
        _provider = FallbackProvider(LongbridgeProvider(**kwargs),
                                     [EastmoneyProvider(), YFinanceProvider(), TencentProvider()])
        return _provider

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
