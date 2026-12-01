"""Vectorised technical indicators (pandas / NumPy).

Implemented natively (no TA-Lib C dependency) so they behave identically on every
platform; each function is covered by unit tests against reference formulas.
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def ema(s: pd.Series, period: int) -> pd.Series:
    return s.ewm(span=period, adjust=False, min_periods=period).mean()


def sma(s: pd.Series, period: int) -> pd.Series:
    return s.rolling(period, min_periods=period).mean()


def rsi(close: pd.Series, period: int = 14) -> pd.Series:
    """Wilder's RSI."""
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    avg_loss = loss.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    out = 100 - 100 / (1 + rs)
    out = out.where(avg_loss != 0, 100.0)
    return out.where(avg_gain.notna())


def macd(close: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9) -> tuple[pd.Series, pd.Series, pd.Series]:
    line = ema(close, fast) - ema(close, slow)
    sig = line.ewm(span=signal, adjust=False, min_periods=signal).mean()
    return line, sig, line - sig


def bollinger(close: pd.Series, period: int = 20, std: float = 2.0) -> tuple[pd.Series, pd.Series, pd.Series]:
    mid = sma(close, period)
    dev = close.rolling(period, min_periods=period).std(ddof=0)
    return mid + std * dev, mid, mid - std * dev


def true_range(df: pd.DataFrame) -> pd.Series:
    prev = df["close"].shift(1)
    return pd.concat([df["high"] - df["low"], (df["high"] - prev).abs(), (df["low"] - prev).abs()], axis=1).max(axis=1)


def atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    return true_range(df).ewm(alpha=1 / period, adjust=False, min_periods=period).mean()


def adx(df: pd.DataFrame, period: int = 14) -> tuple[pd.Series, pd.Series, pd.Series]:
    up = df["high"].diff()
    down = -df["low"].diff()
    plus_dm = pd.Series(np.where((up > down) & (up > 0), up, 0.0), index=df.index)
    minus_dm = pd.Series(np.where((down > up) & (down > 0), down, 0.0), index=df.index)
    tr = atr(df, period)
    plus_di = 100 * plus_dm.ewm(alpha=1 / period, adjust=False, min_periods=period).mean() / tr
    minus_di = 100 * minus_dm.ewm(alpha=1 / period, adjust=False, min_periods=period).mean() / tr
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    return dx.ewm(alpha=1 / period, adjust=False, min_periods=period).mean(), plus_di, minus_di


def vwap(df: pd.DataFrame) -> pd.Series:
    """Session VWAP anchored at each UTC day, weighted by tick volume."""
    tp = (df["high"] + df["low"] + df["close"]) / 3
    vol = df["tick_volume"].astype(float).clip(lower=1)
    day = (df["time"] // 86400).astype("int64")
    pv = (tp * vol).groupby(day).cumsum()
    vv = vol.groupby(day).cumsum()
    return pv / vv


def roc(close: pd.Series, period: int = 5) -> pd.Series:
    return close.pct_change(period) * 100


def donchian(df: pd.DataFrame, period: int = 20) -> tuple[pd.Series, pd.Series]:
    """Highest high / lowest low of the *previous* ``period`` bars (excludes current)."""
    return df["high"].shift(1).rolling(period).max(), df["low"].shift(1).rolling(period).min()


def swing_points(df: pd.DataFrame, left: int = 3, right: int = 3) -> tuple[list[tuple[int, float]], list[tuple[int, float]]]:
    """Fractal pivots: a high greater than ``left`` bars before and ``right`` bars after."""
    highs, lows = df["high"].to_numpy(), df["low"].to_numpy()
    sh, sl = [], []
    for i in range(left, len(df) - right):
        win_h = highs[i - left:i + right + 1]
        win_l = lows[i - left:i + right + 1]
        if highs[i] == win_h.max() and (win_h == highs[i]).sum() == 1:
            sh.append((i, float(highs[i])))
        if lows[i] == win_l.min() and (win_l == lows[i]).sum() == 1:
            sl.append((i, float(lows[i])))
    return sh, sl


def cluster_levels(levels: list[float], tolerance: float) -> list[tuple[float, int]]:
    """Merge nearby price levels; returns (level, touches) sorted by price."""
    out: list[list[float]] = []
    for lv in sorted(levels):
        if out and abs(lv - out[-1][0] / out[-1][1]) <= tolerance:
            out[-1][0] += lv
            out[-1][1] += 1
        else:
            out.append([lv, 1])
    return [(s / n, int(n)) for s, n in out]


DEFAULT_PARAMS = {
    "ema_fast": 9, "ema_slow": 21, "ema_trend": 50, "rsi": 14, "macd_fast": 12, "macd_slow": 26,
    "macd_signal": 9, "bb_period": 20, "bb_std": 2.0, "atr": 14, "adx": 14, "roc": 5, "donchian": 20,
}


def compute_all(df: pd.DataFrame, params: dict | None = None) -> pd.DataFrame:
    p = {**DEFAULT_PARAMS, **(params or {})}
    out = df.copy()
    c = out["close"]
    out["ema_fast"] = ema(c, int(p["ema_fast"]))
    out["ema_slow"] = ema(c, int(p["ema_slow"]))
    out["ema_trend"] = ema(c, int(p["ema_trend"]))
    out["rsi"] = rsi(c, int(p["rsi"]))
    out["macd"], out["macd_signal"], out["macd_hist"] = macd(c, int(p["macd_fast"]), int(p["macd_slow"]), int(p["macd_signal"]))
    out["bb_upper"], out["bb_mid"], out["bb_lower"] = bollinger(c, int(p["bb_period"]), float(p["bb_std"]))
    out["bb_width"] = (out["bb_upper"] - out["bb_lower"]) / out["bb_mid"]
    out["atr"] = atr(out, int(p["atr"]))
    out["adx"], out["plus_di"], out["minus_di"] = adx(out, int(p["adx"]))
    out["vwap"] = vwap(out)
    out["roc"] = roc(c, int(p["roc"]))
    out["dc_high"], out["dc_low"] = donchian(out, int(p["donchian"]))
    return out
