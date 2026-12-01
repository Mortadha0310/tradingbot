import numpy as np
import pytest

from app.analysis.indicators import compute_all
from app.analysis.market_analyzer import MarketAnalyzer, MarketContext, active_sessions
from app.connectors.base import SymbolSpec, Tick
from app.core.settings import BotSettings, NewsWindow, StrategyMode
from app.signals.generator import SignalGenerator
from app.strategies.library import STRATEGY_CLASSES, EmaCross, ShortMomentum, Vote
from tests.conftest import MONDAY_NOON, make_df

SPEC = SymbolSpec("EURUSD", 5, 1e-5, 1e-5, 1.0, 100_000, 0.01, 100, 0.01, stops_level=10)


def ctx(**kw):
    base = dict(symbol="EURUSD", timeframe="M1", time=MONDAY_NOON, price=1.1, atr=0.0005, quality_score=80,
                sessions=["LONDON"])
    base.update(kw)
    return MarketContext(**base)


def v_shape(n_down=80, n_up=8):
    down = np.linspace(1.1050, 1.1000, n_down)
    up = np.linspace(1.1000, 1.1000 + 0.0004 * n_up, n_up + 1)[1:]
    return compute_all(make_df(np.concatenate([down, up]), wick=0.00005))


def test_registry_has_nine_strategies():
    assert len(STRATEGY_CLASSES) == 9


def test_ema_cross_detects_bullish_cross():
    df = v_shape()
    # find the bar where EMA9 crosses above EMA21 and evaluate there
    diff = (df["ema_fast"] - df["ema_slow"]).to_numpy()
    idx = next(i for i in range(60, len(df)) if diff[i - 1] <= 0 < diff[i])
    vote = EmaCross().evaluate(df.iloc[:idx + 1], ctx(atr=float(df["atr"].iloc[idx])))
    assert vote.direction == 1 and vote.strength > 0


def test_momentum_mirror():
    df = compute_all(make_df(np.concatenate([np.full(60, 1.1), 1.1 + 0.0004 * np.arange(1, 5)]), wick=0.00002))
    assert ShortMomentum().evaluate(df, ctx(atr=0.0003)).direction == 1
    df2 = compute_all(make_df(np.concatenate([np.full(60, 1.1), 1.1 - 0.0004 * np.arange(1, 5)]), wick=0.00002))
    assert ShortMomentum().evaluate(df2, ctx(atr=0.0003)).direction == -1


def test_every_strategy_runs_on_random_data():
    rng = np.random.default_rng(3)
    df = compute_all(make_df(1.1 + np.cumsum(rng.normal(0, 0.0002, 400)), wick=0.0001))
    c = MarketAnalyzer(BotSettings()).analyze("EURUSD", "M1", df, Tick("EURUSD", 1.1, 1.10008, 0, 1e-5), SPEC,
                                              MONDAY_NOON)
    for cls in STRATEGY_CLASSES.values():
        for i in range(150, 400, 25):
            v = cls().evaluate(df.iloc[:i], c)
            assert v.direction in (-1, 0, 1) and 0 <= v.strength <= 1


def gen(mode, **kw):
    s = BotSettings()
    s.strategy.mode = mode
    s.strategy.min_confidence = kw.pop("min_conf", 0)
    for k, v in kw.items():
        setattr(s.strategy, k, v)
    return SignalGenerator(s)


def test_confirmation_requires_agreement_and_no_opposition():
    g = gen(StrategyMode.CONFIRMATION, enabled=["ema_cross", "macd", "momentum"], min_confirmations=2)
    c = ctx(trend="UP")
    ev = g.combine("EURUSD", c, {"ema_cross": Vote(1, .8, "a"), "macd": Vote(1, .7, "b"), "momentum": Vote()}, 1)
    assert ev.signal and ev.signal.direction == "BUY" and ev.signal.strategies == ["ema_cross", "macd"]
    ev = g.combine("EURUSD", c, {"ema_cross": Vote(1, .8, "a"), "macd": Vote(1, .7, "b"),
                                 "momentum": Vote(-1, .5, "c")}, 1)
    assert ev.signal is None


def test_single_and_combined_modes():
    g = gen(StrategyMode.SINGLE, single_strategy="macd")
    assert g.combine("EURUSD", ctx(), {"macd": Vote(-1, .6, "x")}, 1).signal.direction == "SELL"
    g = gen(StrategyMode.COMBINED, enabled=["ema_cross", "macd", "vwap"])
    ev = g.combine("EURUSD", ctx(), {"ema_cross": Vote(1, .9, ""), "macd": Vote(1, .6, ""),
                                     "vwap": Vote(-1, .3, "")}, 1)
    assert ev.signal.direction == "BUY"


def test_auto_mode_uses_regime_playbook():
    g = gen(StrategyMode.AUTO)
    assert "bollinger" in g.active_strategies(ctx(regime="RANGING"))
    assert "ema_cross" in g.active_strategies(ctx(regime="TRENDING"))


def test_confidence_threshold_and_blockers():
    g = gen(StrategyMode.CONFIRMATION, enabled=["ema_cross", "macd"], min_confirmations=2, min_conf=99)
    ev = g.combine("EURUSD", ctx(), {"ema_cross": Vote(1, .5, ""), "macd": Vote(1, .5, "")}, 1)
    assert ev.signal is None and "Confidence" in ev.rejected_reason
    g = gen(StrategyMode.CONFIRMATION, enabled=["ema_cross", "macd"], min_confirmations=2)
    ev = g.combine("EURUSD", ctx(blockers=["Market closed"]), {"ema_cross": Vote(1, .5, ""), "macd": Vote(1, .5, "")}, 1)
    assert ev.signal is None and "Market closed" in ev.rejected_reason


def test_confidence_higher_with_trend_alignment():
    g = gen(StrategyMode.CONFIRMATION, enabled=["ema_cross", "macd"], min_confirmations=2)
    votes = {"ema_cross": Vote(1, .7, ""), "macd": Vote(1, .7, "")}
    aligned = g.combine("EURUSD", ctx(trend="UP"), votes, 1).confidence
    against = g.combine("EURUSD", ctx(trend="DOWN"), votes, 1).confidence
    assert aligned > against
    assert 0 <= against <= 100


def test_sessions():
    assert active_sessions(MONDAY_NOON) == ["LONDON", "NEW_YORK"]
    assert active_sessions(MONDAY_NOON - 9 * 3600) == ["ASIA"]   # 03:00 UTC
    assert active_sessions(MONDAY_NOON + 10 * 3600) == ["OFF_HOURS"]  # 22:00 UTC


def _analysis_df():
    rng = np.random.default_rng(5)
    return compute_all(make_df(1.1 + np.cumsum(rng.normal(0, 0.0002, 300)), wick=0.0001))


def test_analyzer_spread_and_session_blockers():
    s = BotSettings()
    a = MarketAnalyzer(s)
    df = _analysis_df()
    wide = Tick("EURUSD", 1.1, 1.1 + 100e-5, 0, 1e-5)
    c = a.analyze("EURUSD", "M1", df, wide, SPEC, MONDAY_NOON)
    assert any("Spread" in b for b in c.blockers) and not c.tradable
    s.filters.allowed_sessions = ["ASIA"]
    c = a.analyze("EURUSD", "M1", df, Tick("EURUSD", 1.1, 1.10005, 0, 1e-5), SPEC, MONDAY_NOON)
    assert any("Session" in b for b in c.blockers)


def test_analyzer_news_blackout_and_market_closed():
    from datetime import datetime, timezone
    s = BotSettings()
    s.filters.news_blackouts = [NewsWindow(start=datetime.fromtimestamp(MONDAY_NOON - 60, tz=timezone.utc),
                                           end=datetime.fromtimestamp(MONDAY_NOON + 600, tz=timezone.utc),
                                           label="NFP")]
    c = MarketAnalyzer(s).analyze("EURUSD", "M1", _analysis_df(), Tick("EURUSD", 1.1, 1.10005, 0, 1e-5), SPEC,
                                  MONDAY_NOON, market_open=False)
    assert c.news_risk and "News blackout: NFP" in c.blockers and "Market closed" in c.blockers
    assert 0 <= c.quality_score <= 100


def test_analyzer_insufficient_history():
    c = MarketAnalyzer(BotSettings()).analyze("EURUSD", "M1", compute_all(make_df(np.full(20, 1.1))), None, SPEC,
                                              MONDAY_NOON)
    assert not c.tradable
