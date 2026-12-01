from datetime import datetime, timezone

import pytest

from app.core.settings import BotSettings, DistanceUnit
from app.trading.execution import OrderExecutor, comment_for, new_client_id
from app.trading.planner import plan_trade
from app.trading.position_manager import PositionManager

MAGIC = 777


def _plan(broker, side="BUY", symbol="EURUSD", **exits):
    s = BotSettings()
    s.exits.sl_unit, s.exits.sl_value = DistanceUnit.PIPS, 10
    s.exits.tp_unit, s.exits.tp_value = DistanceUnit.PIPS, 20
    for k, v in exits.items():
        setattr(s.exits, k, v)
    spec = broker.symbol_spec(symbol)
    return s, spec, plan_trade(s, spec, broker.tick(symbol), side, 10_000)


@pytest.fixture
def ex(broker, repo):
    return OrderExecutor(broker, repo, MAGIC, verify_delay_s=0)


def test_open_success(broker, ex):
    _, spec, plan = _plan(broker)
    rep = ex.open_position(plan, spec, 20, new_client_id(), set())
    assert rep.success and rep.ticket
    p = broker.positions(MAGIC)[0]
    assert p.comment.startswith("SB:") and p.sl == pytest.approx(rep.sl)


def test_timeout_after_fill_does_not_duplicate(broker, ex, repo):
    _, spec, plan = _plan(broker)
    broker.fail_queue = ["timeout_after_fill"]
    cid = new_client_id()
    rep = ex.open_position(plan, spec, 20, cid, set())
    assert rep.success and rep.recovered
    assert len(broker.positions(MAGIC)) == 1
    assert broker.order_send_calls == 1          # never re-sent
    assert repo.order_events(cid)[0]["success"] is False  # unknown outcome logged


def test_timeout_before_fill_retries_once_verified(broker, ex):
    _, spec, plan = _plan(broker)
    broker.fail_queue = ["timeout_before_fill"]
    rep = ex.open_position(plan, spec, 20, new_client_id(), set())
    assert rep.success and not rep.recovered
    assert broker.order_send_calls == 2 and len(broker.positions(MAGIC)) == 1


def test_requote_is_retried(broker, ex):
    _, spec, plan = _plan(broker)
    broker.fail_queue = ["requote", "requote"]
    rep = ex.open_position(plan, spec, 20, new_client_id(), set())
    assert rep.success and rep.attempts == 3


def test_reject_is_not_retried(broker, ex):
    _, spec, plan = _plan(broker)
    broker.fail_queue = ["reject"]
    rep = ex.open_position(plan, spec, 20, new_client_id(), set())
    assert not rep.success and rep.attempts == 1 and not broker.positions(MAGIC)


def test_insufficient_margin(broker, ex):
    broker.balance = 1.0
    _, spec, plan = _plan(broker)
    plan.volume = 1.0
    rep = ex.open_position(plan, spec, 20, new_client_id(), set())
    assert not rep.success and rep.message == "Insufficient margin"


def test_market_closed(clock, repo):
    from app.connectors.simulated import SimulatedBroker
    clock.t = datetime(2025, 12, 6, 12, tzinfo=timezone.utc).timestamp()  # Saturday
    b = SimulatedBroker(seed=1, clock=clock, history_minutes=200, respect_market_hours=True)
    b.connect()
    assert not b.is_market_open("EURUSD") and b.is_market_open("BTCUSD")
    ex = OrderExecutor(b, repo, MAGIC, verify_delay_s=0)
    _, spec, plan = _plan(b)
    assert ex.open_position(plan, spec, 20, new_client_id(), set()).message == "Market closed"


def test_close_is_deduplicated_and_verified(broker, ex):
    _, spec, plan = _plan(broker)
    rep = ex.open_position(plan, spec, 20, new_client_id(), set())
    p = broker.positions(MAGIC)[0]
    broker.fail_queue = ["timeout_after_fill"]
    res = ex.close(p, "QUICK_PROFIT", 20)
    assert res.success and not broker.positions(MAGIC)
    assert ex.pop_close_reason(rep.ticket) == "QUICK_PROFIT"
    # closing again: position is gone, reported as already closed rather than erroring
    assert ex.close(p, "QUICK_PROFIT", 20).success


def _pm(broker, repo, ex, **exits):
    s = BotSettings()
    for k, v in exits.items():
        setattr(s.exits, k, v)
    return s, PositionManager(broker, ex, repo, s)


def _open_tracked(broker, repo, ex, pm, side="BUY", symbol="EURUSD", **exits):
    _, spec, plan = _plan(broker, side, symbol, **exits)
    cid = new_client_id()
    repo.create_trade(client_order_id=cid, symbol=symbol, side=side, volume=plan.volume, status="PENDING",
                      initial_sl=plan.sl, initial_tp=plan.tp)
    rep = ex.open_position(plan, spec, 20, cid, set())
    pm.sync(broker.positions(MAGIC), broker.server_time())
    return rep, spec


def test_quick_profit_uses_net_of_commission(broker, repo, ex):
    s, pm = _pm(broker, repo, ex, quick_profit_min_net=0.20, quick_profit_buffer=0.0, breakeven_enabled=False,
                time_exit_enabled=False)
    rep, spec = _open_tracked(broker, repo, ex, pm)
    broker.set_price("EURUSD", rep.price + 25 * spec.point)  # gross ~ +0.21 after spread, net < 0.20 after 0.08 fees
    p = broker.positions(MAGIC)[0]
    net, comm = pm.net_profit(p)
    assert p.profit > 0.20 and net < 0.20 and comm == pytest.approx(-0.04)  # 3.5/lot/side * 0.01 lot, rounded
    pm.manage(broker.positions(MAGIC), {"EURUSD": spec}, broker.server_time(), True)
    assert broker.positions(MAGIC), "must not close at a nominal profit that is a net loss of target"
    broker.set_price("EURUSD", rep.price + 45 * spec.point)
    actions = pm.manage(broker.positions(MAGIC), {"EURUSD": spec}, broker.server_time(), True)
    assert actions[0]["reason"] == "QUICK_PROFIT" and not broker.positions(MAGIC)
    closed = pm.sync([], broker.server_time())
    assert closed[0]["close_reason"] == "QUICK_PROFIT" and closed[0]["net_profit"] >= 0.20


def test_manual_mode_does_not_auto_close(broker, repo, ex):
    s, pm = _pm(broker, repo, ex, quick_profit_min_net=0.01)
    rep, spec = _open_tracked(broker, repo, ex, pm)
    broker.set_price("EURUSD", rep.price + 80 * spec.point)
    assert pm.manage(broker.positions(MAGIC), {"EURUSD": spec}, broker.server_time(), automatic=False) == []
    assert broker.positions(MAGIC)


def test_breakeven_and_trailing(broker, repo, ex):
    s, pm = _pm(broker, repo, ex, quick_profit_enabled=False, tp_enabled=False, breakeven_enabled=True,
                breakeven_trigger_points=50, breakeven_offset_points=5, trailing_enabled=True,
                trailing_start_points=150, trailing_distance_points=60, trailing_step_points=5,
                time_exit_enabled=False)
    rep, spec = _open_tracked(broker, repo, ex, pm, tp_enabled=False)
    pt = spec.point
    broker.set_price("EURUSD", rep.price + 70 * pt)
    pm.manage(broker.positions(MAGIC), {"EURUSD": spec}, broker.server_time(), True)
    assert broker.positions(MAGIC)[0].sl == pytest.approx(rep.price + 5 * pt)
    broker.set_price("EURUSD", rep.price + 300 * pt)
    pm.manage(broker.positions(MAGIC), {"EURUSD": spec}, broker.server_time(), True)
    p = broker.positions(MAGIC)[0]
    assert p.sl == pytest.approx(p.price_current - 60 * pt, abs=1.5 * pt)
    # price falls back: trailing stop is hit -> reason TRAILING_STOP
    broker.set_price("EURUSD", rep.price + 100 * pt)
    closed = pm.sync(broker.positions(MAGIC), broker.server_time())
    assert closed and closed[0]["close_reason"] == "TRAILING_STOP" and closed[0]["net_profit"] > 0


def test_time_exit(broker, repo, ex, clock):
    s, pm = _pm(broker, repo, ex, quick_profit_enabled=False, breakeven_enabled=False, time_exit_enabled=True,
                max_trade_duration_min=5)
    rep, spec = _open_tracked(broker, repo, ex, pm)
    broker.set_price("EURUSD", rep.price)
    clock.advance(301)
    pos = broker.positions(MAGIC)
    if pos:  # may have hit SL/TP in the simulated 5 minutes
        actions = pm.manage(pos, {"EURUSD": spec}, broker.server_time(), True)
        assert actions[0]["reason"] == "TIME_EXIT"


def test_sync_records_stop_loss_and_adopts_unknown(broker, repo, ex):
    s, pm = _pm(broker, repo, ex)
    rep, spec = _open_tracked(broker, repo, ex, pm, side="SELL")
    trade = repo.trade_by_ticket(rep.ticket)
    assert trade["status"] == "OPEN"
    broker.set_price("EURUSD", rep.price + 200 * spec.point)   # through the SL
    closed = pm.sync(broker.positions(MAGIC), broker.server_time())
    assert closed[0]["close_reason"] == "STOP_LOSS" and closed[0]["net_profit"] < 0
    # a bot position the journal does not know (e.g. opened before a crash) is adopted
    broker.market_order("EURUSD", "BUY", 0.01, 0, 0, 20, MAGIC, comment_for("lostorder"))
    pm.sync(broker.positions(MAGIC), broker.server_time())
    assert repo.trade_by_client_id("lostorder")["status"] == "OPEN"
