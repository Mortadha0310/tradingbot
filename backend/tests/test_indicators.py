import numpy as np
import pandas as pd
import pytest

from app.analysis import indicators as ind
from tests.conftest import make_df


def test_ema_matches_recursive_definition():
    s = pd.Series(np.linspace(1, 2, 50) + np.sin(np.arange(50)))
    e = ind.ema(s, 9)
    alpha = 2 / 10
    manual = [s.iloc[0]]
    for v in s.iloc[1:]:
        manual.append(alpha * v + (1 - alpha) * manual[-1])
    assert e.iloc[-1] == pytest.approx(manual[-1])
    assert e.iloc[:8].isna().all()


def test_rsi_bounds_and_extremes():
    up = pd.Series(np.arange(1, 60, dtype=float))
    assert ind.rsi(up, 14).iloc[-1] == pytest.approx(100.0)
    down = pd.Series(np.arange(60, 1, -1, dtype=float))
    assert ind.rsi(down, 14).iloc[-1] == pytest.approx(0.0)
    rnd = pd.Series(np.cumsum(np.random.default_rng(1).normal(size=300)) + 100)
    r = ind.rsi(rnd).dropna()
    assert ((r >= 0) & (r <= 100)).all()


def test_bollinger_and_atr():
    df = make_df(np.full(40, 1.1), wick=0.001)
    upper, mid, lower = ind.bollinger(df["close"], 20, 2)
    assert upper.iloc[-1] == pytest.approx(1.1) and lower.iloc[-1] == pytest.approx(1.1)
    assert ind.atr(df, 14).iloc[-1] == pytest.approx(0.002)


def test_macd_sign_follows_trend():
    df = make_df(np.linspace(1.0, 1.1, 120))
    line, sig, hist = ind.macd(df["close"])
    assert line.iloc[-1] > 0


def test_vwap_resets_each_day():
    df = make_df(np.full(10, 1.0), start=86400 * 100 - 300)
    df.loc[5:, ["open", "high", "low", "close"]] = 2.0
    v = ind.vwap(df)
    assert v.iloc[5] == pytest.approx(2.0)  # new UTC day starts at index 5


def test_swing_points_and_clusters():
    closes = [1, 2, 3, 4, 3, 2, 1, 2, 3, 4, 3, 2, 1]
    df = make_df(closes, wick=0)
    df["high"], df["low"] = df["close"], df["close"]
    highs, lows = ind.swing_points(df, 2, 2)
    assert [i for i, _ in highs] == [3, 9]
    assert ind.cluster_levels([1.0, 1.0001, 2.0], 0.001) == [(pytest.approx(1.00005), 2), (2.0, 1)]


def test_compute_all_has_columns():
    df = ind.compute_all(make_df(np.linspace(1, 1.01, 120)))
    for col in ("ema_fast", "ema_slow", "rsi", "macd_hist", "bb_upper", "atr", "adx", "vwap", "dc_high"):
        assert col in df
