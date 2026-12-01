import pytest

from app.connectors.base import AccountState, BrokerPosition, SymbolSpec, Tick
from app.core.settings import BotSettings, DistanceUnit
from app.trading.planner import plan_trade
from app.trading.risk_manager import RiskManager
from tests.conftest import MONDAY_NOON

SPEC = SymbolSpec("EURUSD", 5, 1e-5, 1e-5, 1.0, 100_000, 0.01, 100, 0.01, stops_level=10)
TICK = Tick("EURUSD", 1.1, 1.10010, 0, 1e-5)


def acc(balance=10_000, equity=None, margin=0.0, demo=True):
    equity = balance if equity is None else equity
    return AccountState(1, balance, equity, margin, equity - margin, 0, "USD", 100, demo)


def pos(symbol="EURUSD", profit=0.0, ticket=1):
    return BrokerPosition(ticket, symbol, "BUY", 0.01, 1.1, 1.1, 1.09, 0, profit, 0, MONDAY_NOON, 1, "")


@pytest.fixture
def setup(repo):
    s = BotSettings()
    s.exits.sl_unit, s.exits.sl_value = DistanceUnit.PIPS, 10
    s.exits.tp_unit, s.exits.tp_value = DistanceUnit.PIPS, 10
    rm = RiskManager(s, repo)
    rm.update(acc(), MONDAY_NOON)
    return s, rm


def test_clean_entry_passes(setup):
    s, rm = setup
    plan = plan_trade(s, SPEC, TICK, "BUY", 10_000)
    assert rm.check_entry(plan, SPEC, acc(), TICK, [], 11.0) == []


def test_daily_loss_suspends_and_lifts_next_day(setup):
    s, rm = setup
    s.risk.max_daily_loss = 100
    rm.update(acc(equity=9_890), MONDAY_NOON + 60)
    assert rm.state.suspended and rm.state.suspend_kind == "DAILY_LOSS"
    plan = plan_trade(s, SPEC, TICK, "BUY", 10_000)
    assert any("suspended" in r for r in rm.check_entry(plan, SPEC, acc(), TICK, [], 11.0))
    rm.update(acc(balance=9_890), MONDAY_NOON + 86400)
    assert not rm.state.suspended


def test_drawdown_suspension_requires_manual_reset(setup):
    s, rm = setup
    s.risk.max_drawdown_pct = 5
    s.risk.max_daily_loss = 10_000
    s.risk.max_daily_loss_pct = 100
    rm.update(acc(equity=9_400), MONDAY_NOON + 60)
    assert rm.state.suspend_kind == "DRAWDOWN"
    rm.update(acc(balance=9_400), MONDAY_NOON + 86400)
    assert rm.state.suspended  # not auto-cleared
    rm.resume(acc(balance=9_400))
    assert not rm.state.suspended


def test_consecutive_losses(setup):
    s, rm = setup
    s.risk.max_consecutive_losses = 3
    for _ in range(2):
        rm.record_close(-1)
    rm.record_close(0.5)
    assert rm.state.consecutive_losses == 0
    for _ in range(3):
        rm.record_close(-1)
    assert rm.state.suspend_kind == "CONSECUTIVE_LOSSES"


def test_position_limits_and_no_averaging_down(setup):
    s, rm = setup
    plan = plan_trade(s, SPEC, TICK, "BUY", 10_000)
    s.trading.max_positions = 2
    reasons = rm.check_entry(plan, SPEC, acc(), TICK, [pos("XAUUSD", ticket=1), pos("GBPUSD", ticket=2)], 11)
    assert any("Max simultaneous" in r for r in reasons)
    reasons = rm.check_entry(plan, SPEC, acc(), TICK, [pos("EURUSD", profit=-3)], 11)
    assert any("averaging down" in r for r in reasons)
    assert any("Max positions for EURUSD" in r for r in reasons)


def test_spread_margin_and_trade_count(setup):
    s, rm = setup
    plan = plan_trade(s, SPEC, TICK, "BUY", 10_000)
    wide = Tick("EURUSD", 1.1, 1.1 + 80e-5, 0, 1e-5)
    assert any("Spread" in r for r in rm.check_entry(plan, SPEC, acc(), wide, [], 11))
    assert any("Insufficient margin" in r for r in rm.check_entry(plan, SPEC, acc(balance=5), TICK, [], 11))
    assert any("Margin level" in r for r in rm.check_entry(plan, SPEC, acc(margin=4000), TICK, [], 11))
    assert any("margin" in r.lower() for r in rm.check_entry(plan, SPEC, acc(), TICK, [], None))
    s.trading.max_trades_per_day = 2
    rm.record_open()
    rm.record_open()
    assert rm.state.suspend_kind == "MAX_TRADES"


def test_no_martingale_volume_independent_of_losses(setup):
    s, rm = setup
    v0 = plan_trade(s, SPEC, TICK, "BUY", 10_000).volume
    for _ in range(4):
        rm.record_close(-5)
    assert plan_trade(s, SPEC, TICK, "BUY", 10_000).volume == v0


def test_state_persists(repo, setup):
    s, rm = setup
    rm.record_close(-1)
    rm2 = RiskManager(s, repo)
    assert rm2.state.consecutive_losses == 1 and rm2.state.day == rm.state.day


def test_spread_limit_matches_broker_variants():
    from app.core.settings import RiskSettings
    r = RiskSettings()
    assert r.max_spread_for("XAUUSD", 2) == 60
    assert r.max_spread_for("XAUUSDm", 2) == 60          # suffix variant uses the XAUUSD override
    assert r.max_spread_for("XAUUSDm", 3) == 600         # broker quotes an extra digit
    assert r.max_spread_for("EURUSDm", 5) == 40
    assert r.max_spread_for("EURUSD.pro", 6) == 400


def test_symbol_case_preserved():
    s = BotSettings()
    s.trading = type(s.trading)(symbols=["XAUUSDm", "xauusdm", "EURUSD.pro"])
    assert s.trading.symbols == ["XAUUSDm", "EURUSD.pro"]
