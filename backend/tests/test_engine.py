import pytest

from app.config import AppConfig
from app.connectors.base import AccountState
from app.connectors.simulated import SimulatedBroker
from app.core.settings import AccountMode, BotSettings, OperatingMode, StrategyMode
from app.trading.engine import BotStatus, EngineError, TradingEngine
from app.trading.execution import comment_for


def active_settings(mode=OperatingMode.FULL_AUTO):
    s = BotSettings(operating_mode=mode)
    s.trading.symbols = ["EURUSD", "XAUUSD"]
    s.strategy.mode = StrategyMode.CONFIRMATION
    s.strategy.enabled = ["ema_cross", "rsi_momentum", "macd", "vwap", "momentum", "price_action"]
    s.strategy.min_confirmations = 1
    s.strategy.min_confidence = 40
    s.filters.avoid_low_liquidity = False
    s.filters.news_volatility_filter = False
    s.filters.allowed_sessions = ["ASIA", "LONDON", "NEW_YORK", "OFF_HOURS"]
    s.risk.max_spread_atr_ratio = 5
    s.risk.max_consecutive_losses = 100
    s.trading.max_positions = 2
    return s


def make_engine(broker, repo, clock, mode=OperatingMode.FULL_AUTO, **cfg_kw):
    cfg = AppConfig(autostart_engine=False, magic_number=4242, **cfg_kw)
    e = TradingEngine(broker, repo, cfg, clock=clock)
    e.update_settings(active_settings(mode))
    return e


def run(engine, clock, seconds, step=1.0):
    max_open = 0
    for _ in range(int(seconds / step)):
        clock.advance(step)
        engine.cycle()
        max_open = max(max_open, len(engine._broker_positions))
    return max_open


def test_continuous_trading_cycle(broker, repo, clock):
    e = make_engine(broker, repo, clock)
    e.start()
    max_open = run(e, clock, 3 * 3600, step=2)
    closed, n = repo.trades(status="CLOSED", limit=1000)
    assert n >= 5, "bot must keep trading after closing positions"
    assert max_open <= e.settings.trading.max_positions
    assert {t["close_reason"] for t in closed} <= {"QUICK_PROFIT", "STOP_LOSS", "TAKE_PROFIT", "TIME_EXIT",
                                                    "TRAILING_STOP"}
    # continuous: a new trade opened after an earlier one closed
    times = sorted((t["open_time"], t["close_time"]) for t in closed)
    assert any(times[i + 1][0] >= times[i][1] for i in range(len(times) - 1))
    assert all(t["status"] != "PENDING" for t in repo.trades(limit=1000)[0])
    assert repo.logs(category="trade")


def test_stop_prevents_new_trades_and_management(broker, repo, clock):
    e = make_engine(broker, repo, clock)
    e.start()
    run(e, clock, 1800, step=2)
    e.stop()
    before = repo.trades(limit=1)[1]
    run(e, clock, 1800, step=2)
    opened_after = [t for t in repo.trades(limit=1000)[0] if t["status"] in ("OPEN", "CLOSED")]
    assert repo.trades(limit=1)[1] == before
    assert e.status == BotStatus.STOPPED and len(opened_after) <= before


def test_pause_manages_but_does_not_open(broker, repo, clock):
    e = make_engine(broker, repo, clock)
    e.pause()
    run(e, clock, 1200, step=2)
    assert repo.trades(limit=1)[1] == 0
    assert e.analysis["EURUSD"]["context"]["symbol"] == "EURUSD"


def test_manual_mode_requires_approval(broker, repo, clock):
    e = make_engine(broker, repo, clock, mode=OperatingMode.MANUAL)
    e.start()
    for _ in range(3000):
        clock.advance(2)
        e.cycle()
        if e.pending:
            break
    assert e.pending, "a signal should be waiting for approval"
    assert repo.trades(limit=1)[1] == 0
    sid = next(iter(e.pending))
    res = e.approve(sid)
    assert res["success"] and len(broker.positions(4242)) == 1
    with pytest.raises(EngineError):
        e.approve(sid)  # cannot be approved twice


def test_reject_signal(broker, repo, clock):
    e = make_engine(broker, repo, clock, mode=OperatingMode.SEMI_AUTO)
    e.start()
    while not e.pending:
        clock.advance(2)
        e.cycle()
    sid = next(iter(e.pending))
    e.reject(sid)
    assert not e.pending and repo.signals(status="DECLINED")


def test_close_all_and_emergency_stop(broker, repo, clock):
    e = make_engine(broker, repo, clock)
    e.settings.exits.quick_profit_enabled = False
    e.settings.exits.time_exit_enabled = False
    broker.market_order("EURUSD", "BUY", 0.01, 0, 0, 20, 4242, comment_for("a"))
    broker.market_order("XAUUSD", "SELL", 0.01, 0, 0, 20, 4242, comment_for("b"))
    broker.market_order("EURUSD", "BUY", 0.01, 0, 0, 20, 999, "manual trade")  # not ours: untouched
    e.start()
    e.cycle()
    res = e.emergency_stop()
    assert res["remaining"] == 0 and e.status == BotStatus.STOPPED
    assert len(broker.positions()) == 1 and broker.positions()[0].magic == 999
    reasons = {t["close_reason"] for t in repo.trades(status="CLOSED")[0]}
    assert reasons == {"EMERGENCY"}


def test_restart_restores_state(broker, repo, clock):
    e = make_engine(broker, repo, clock)
    e.settings.exits.quick_profit_enabled = False
    e.start()
    while not broker.positions(4242):
        clock.advance(2)
        e.cycle()
    ticket = broker.positions(4242)[0].ticket
    # "crash" and restart with the same database and broker
    e2 = TradingEngine(broker, repo, AppConfig(autostart_engine=False, resume_after_restart=True, magic_number=4242), clock=clock)
    assert e2.status == BotStatus.RUNNING
    assert ticket in e2.positions.known
    e2.cycle()
    assert e2.positions.views[ticket]["client_order_id"]


def test_pending_orders_reconciled_after_crash(broker, repo, clock):
    repo.create_trade(client_order_id="filled1", symbol="EURUSD", side="BUY", volume=0.01, status="PENDING")
    repo.create_trade(client_order_id="lost1", symbol="EURUSD", side="BUY", volume=0.01, status="PENDING")
    broker.market_order("EURUSD", "BUY", 0.01, 0, 0, 20, 4242, comment_for("filled1"))
    e = make_engine(broker, repo, clock)
    e.cycle()
    assert repo.trade_by_client_id("filled1")["status"] == "OPEN"
    assert repo.trade_by_client_id("lost1")["status"] == "FAILED"


def test_reconnects_after_disconnect(broker, repo, clock):
    e = make_engine(broker, repo, clock)
    e.cycle()
    broker.force_disconnect()
    e.cycle()
    assert e.connected  # reconnected within the same cycle (first retry is immediate)
    assert any("lost" in l["message"].lower() for l in repo.logs(category="connection"))


def test_demo_mode_refuses_real_account(repo, clock):
    class RealBroker(SimulatedBroker):
        def account(self):
            a = super().account()
            return AccountState(**{**a.to_dict(), "is_demo": False})

    b = RealBroker(seed=1, clock=clock, history_minutes=300)
    e = make_engine(b, repo, clock)
    with pytest.raises(EngineError, match="REAL"):
        e.start()


def test_live_mode_gating(broker, repo, clock):
    e = make_engine(broker, repo, clock)
    with pytest.raises(EngineError, match="disabled"):
        e.set_account_mode(AccountMode.LIVE, "ENABLE LIVE TRADING")
    e = make_engine(broker, repo, clock, allow_live_trading=True)
    with pytest.raises(EngineError, match="Type"):
        e.set_account_mode(AccountMode.LIVE, "yes")
    with pytest.raises(EngineError, match="backtest"):
        e.set_account_mode(AccountMode.LIVE, "ENABLE LIVE TRADING")
    repo.save_backtest(symbol="EURUSD", timeframe="M1", metrics={})
    assert e.set_account_mode(AccountMode.LIVE, "enable live trading")["account_mode"] == "LIVE"
    # settings updates can never silently flip the account mode
    e.update_settings(BotSettings())
    assert e.settings.account_mode == AccountMode.LIVE
    e.set_account_mode(AccountMode.DEMO)
    assert e.settings.account_mode == AccountMode.DEMO


def test_defaults_are_demo(broker, repo, clock):
    e = TradingEngine(broker, repo, AppConfig(autostart_engine=False), clock=clock)
    assert e.settings.account_mode == AccountMode.DEMO and e.status == BotStatus.STOPPED


def test_snapshot_shape(broker, repo, clock):
    e = make_engine(broker, repo, clock)
    e.cycle()
    snap = e.snapshot()
    for key in ("status", "account", "risk", "today", "positions", "analysis", "pending", "engine"):
        assert key in snap
    assert snap["account"]["is_demo"] is True


def test_find_broker_symbol_variants():
    from app.trading.engine import find_broker_symbol
    assert find_broker_symbol("XAUUSD", ["EURUSDm", "XAUUSDm", "XAUUSDm.pro"]) == "XAUUSDm"
    assert find_broker_symbol("eurusd", ["EURUSD.pro"]) == "EURUSD.pro"
    assert find_broker_symbol("XAUUSD", ["GOLD", "SILVER"]) == "GOLD"
    assert find_broker_symbol("EURUSD", ["EURUSD"]) == "EURUSD"
    assert find_broker_symbol("XAUUSD", ["EURUSD"]) is None


def test_engine_maps_suffixed_symbols(repo, clock):
    from app.connectors.simulated import DEFAULT_SYMBOLS
    from dataclasses import replace
    syms = {f"{k}m": replace(v, name=f"{k}m") for k, v in DEFAULT_SYMBOLS.items()}
    b = SimulatedBroker(symbols=syms, seed=2, clock=clock, history_minutes=300)
    e = TradingEngine(b, repo, AppConfig(autostart_engine=False), clock=clock)
    e.cycle()
    assert e.settings.trading.symbols == ["EURUSDm", "XAUUSDm"]


def test_presets_change_selectivity_only(broker, repo, clock):
    from app.core.settings import apply_preset
    base = BotSettings()
    base.trading.symbols = ["XAUUSD"]
    base.trading.lot_size = 0.05
    actif = apply_preset(base, "actif")
    assert actif.strategy.min_confirmations == 1 and actif.strategy.min_confidence == 40
    assert actif.trading.symbols == ["XAUUSD"] and actif.trading.lot_size == 0.05   # kept
    assert actif.risk.max_daily_loss == base.risk.max_daily_loss                  # risk limits kept
    prudent = apply_preset(actif, "prudent")
    assert prudent.strategy.min_confirmations == 2 and not prudent.trading.allow_reentry_same_bar
    e = make_engine(broker, repo, clock)
    e.apply_preset("equilibre")
    assert e.settings.strategy.min_confidence == 50
    with pytest.raises(EngineError):
        e.apply_preset("yolo")


def test_actif_profile_trades_more_and_diagnostics(broker, repo, clock):
    e = make_engine(broker, repo, clock)
    e.apply_preset("actif")
    e.start()
    run(e, clock, 3600, step=2)
    diag = e.diagnostics()
    assert set(diag) == {"EURUSD", "XAUUSD"}
    for d in diag.values():
        assert d["bars"] > 0 and abs(sum(r["pct"] for r in d["reasons"]) - 100) < 1
    assert sum(d["traded"] for d in diag.values()) >= 1
    assert "diagnostics" in e.snapshot()
