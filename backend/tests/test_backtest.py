import pytest

from app.backtest.backtester import Backtester, BtTrade, compute_metrics
from app.core.settings import BotSettings


def test_metrics_math():
    trades = []
    for net in (2.0, -1.0, 3.0, -1.0, -1.0):
        t = BtTrade("BUY", 0, 1.0, 0.01, 0.9, 1.1, 0.9, "x", 50)
        t.net, t.commission, t.exit_time, t.reason = net, -0.07, 60, "TP" if net > 0 else "SL"
        trades.append(t)
    curve, eq = [{"time": 0, "equity": 100.0}], 100.0
    for t in trades:
        eq += t.net
        curve.append({"time": 0, "equity": eq})
    m = compute_metrics(trades, 100.0, curve)
    assert m["total_trades"] == 5 and m["win_rate"] == 40.0
    assert m["profit_factor"] == pytest.approx(5 / 3, rel=1e-3)
    assert m["net_profit"] == 2.0 and m["max_consecutive_losses"] == 2
    assert m["avg_win"] == 2.5 and m["avg_loss"] == -1.0
    assert m["max_drawdown"] == pytest.approx(2.0)
    assert m["total_commissions"] == pytest.approx(-0.35)
    assert m["exit_reasons"] == {"TP": 2, "SL": 3}


@pytest.fixture
def history(broker):
    return broker.symbol_spec("EURUSD"), broker.rates("EURUSD", "M1", 1200)


def test_backtest_runs_and_is_deterministic(history):
    spec, raw = history
    bt = Backtester(BotSettings(), spec)
    pre = bt.precompute(raw)
    a, b = bt.run(pre=pre), bt.run(pre=pre)
    assert a.metrics == b.metrics
    m = a.metrics
    assert m["total_trades"] == m["winning_trades"] + m["losing_trades"]
    assert m["final_balance"] == pytest.approx(10_000 + m["net_profit"], abs=0.01)
    if m["total_trades"]:
        assert m["total_commissions"] < 0
        for t in a.trades:
            assert t["exit_time"] >= t["entry_time"]
            assert t["reason"] in {"QUICK_PROFIT", "TAKE_PROFIT", "STOP_LOSS", "TRAILING_STOP", "TIME_EXIT",
                                   "END_OF_DATA"}


def test_quick_profit_trades_are_net_positive(history):
    spec, raw = history
    s = BotSettings()
    bt = Backtester(s, spec)
    res = bt.run(raw)
    for t in res.trades:
        if t["reason"] == "QUICK_PROFIT":
            assert t["net"] >= s.exits.quick_profit_min_net - 1e-6


def test_strategy_comparison(history):
    spec, raw = history
    results = Backtester(BotSettings(), spec).compare(raw, ["ema_cross", "macd"])
    assert [r.label for r in results] == ["current configuration", "ema_cross", "macd"]


def test_higher_costs_never_improve_results(history):
    spec, raw = history
    cheap = Backtester(BotSettings(), spec, commission_per_lot_side=0).run(raw).metrics
    costly = Backtester(BotSettings(), spec, commission_per_lot_side=10, slippage_points=3).run(raw).metrics
    assert costly["net_profit"] <= cheap["net_profit"] + 1e-9
