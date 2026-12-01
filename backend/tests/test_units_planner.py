import pytest

from app.connectors.base import SymbolSpec, Tick
from app.core.settings import BotSettings, DistanceUnit
from app.trading import units
from app.trading.planner import plan_trade

EURUSD = SymbolSpec("EURUSD", 5, 1e-5, 1e-5, 1.0, 100_000, 0.01, 100, 0.01, stops_level=10)
XAUUSD = SymbolSpec("XAUUSD", 2, 0.01, 0.01, 1.0, 100, 0.01, 100, 0.01, stops_level=20)


def test_pip_sizes():
    assert EURUSD.pip == pytest.approx(0.0001)
    assert XAUUSD.pip == pytest.approx(0.1)
    jpy = SymbolSpec("USDJPY", 3, 0.001, 0.001, 0.67, 100_000, 0.01, 100, 0.01)
    assert jpy.pip == pytest.approx(0.01)


@pytest.mark.parametrize("value,unit,expected", [
    (100, DistanceUnit.POINTS, 0.001),
    (10, DistanceUnit.PIPS, 0.001),
    (1.0, DistanceUnit.CURRENCY, 0.001),        # 0.01 lot EURUSD: $0.10/pip -> $1 = 10 pips
    (0.01, DistanceUnit.BALANCE_PERCENT, 0.001),  # 0.01% of 10k = $1
    (2.0, DistanceUnit.ATR, 0.0006),
])
def test_distance_conversions(value, unit, expected):
    assert units.to_price_distance(value, unit, EURUSD, 0.01, 10_000, atr=0.0003) == pytest.approx(expected)


def test_volume_normalisation():
    assert units.normalize_volume(0.037, EURUSD) == 0.03
    assert units.normalize_volume(0.004, EURUSD) == 0.0
    assert units.normalize_volume(500, EURUSD) == 100


def test_risk_based_volume_never_exceeds_cap():
    # 1% of 10k = $100 risk, SL 10 pips -> $10/pip -> 1.0 lot, capped at 0.5
    assert units.risk_based_volume(10_000, 1.0, 0.001, EURUSD, 0.5) == 0.5
    assert units.risk_based_volume(10_000, 0.1, 0.001, EURUSD, 5) == 0.1


def pip_settings():
    s = BotSettings()
    s.exits.tp_unit, s.exits.tp_value = DistanceUnit.PIPS, 15
    return s


def tick(bid, spread_pts=10, spec=EURUSD):
    return Tick(spec.name, bid, round(bid + spread_pts * spec.point, spec.digits), 0, spec.point)


def test_plan_buy_levels_and_risk():
    s = BotSettings()
    s.exits.sl_unit, s.exits.sl_value = DistanceUnit.PIPS, 10
    s.exits.tp_unit, s.exits.tp_value = DistanceUnit.PIPS, 15
    p = plan_trade(s, EURUSD, tick(1.10000), "BUY", 10_000)
    assert p.valid
    assert p.entry == pytest.approx(1.10010)
    assert p.sl == pytest.approx(1.09910) and p.tp == pytest.approx(1.10160)
    assert p.risk_amount == pytest.approx(1.0)  # 10 pips * $0.10


def test_plan_respects_min_stop_distance():
    s = pip_settings()
    s.exits.sl_unit, s.exits.sl_value = DistanceUnit.POINTS, 3   # far below stops level 10
    p = plan_trade(s, EURUSD, tick(1.10000), "SELL", 10_000)
    assert p.valid
    assert p.sl - 1.10010 >= 10 * EURUSD.point - 1e-12
    assert any("minimum stop" in n for n in p.notes)


def test_plan_rejects_excess_risk_with_money_sl():
    s = pip_settings()
    s.exits.sl_unit, s.exits.sl_value = DistanceUnit.CURRENCY, 500   # > 1% of 10k
    p = plan_trade(s, EURUSD, tick(1.1), "BUY", 10_000)
    assert not p.valid and "exceeds max risk" in p.reject_reason


def test_plan_reduces_volume_to_respect_risk():
    s = pip_settings()
    s.trading.lot_size, s.trading.max_lot = 5.0, 10.0
    s.exits.sl_unit, s.exits.sl_value = DistanceUnit.PIPS, 50
    p = plan_trade(s, EURUSD, tick(1.1), "BUY", 10_000)
    assert p.valid and p.volume == pytest.approx(0.2)  # $100 / ($10/pip * 50 pips)


def test_auto_lot_atr():
    s = BotSettings()
    s.trading.auto_lot, s.trading.risk_per_trade_pct = True, 0.5
    p = plan_trade(s, EURUSD, tick(1.1), "BUY", 10_000, atr=0.0010)  # SL 1.5 ATR = 15 pips
    assert p.valid and p.volume == pytest.approx(0.33)
    assert plan_trade(s, EURUSD, tick(1.1), "BUY", 10_000, atr=0).reject_reason
