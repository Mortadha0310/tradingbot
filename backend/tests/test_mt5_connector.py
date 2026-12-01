"""Exercises MT5Connector against a fake MetaTrader5 module (the real package is Windows-only)."""
import time
from types import SimpleNamespace as NS

import numpy as np
import pytest

from app.connectors.base import ConnectorTimeout
from app.connectors.mt5_connector import MT5Connector

OFFSET = 7200  # broker server runs at UTC+2


class FakeMT5:
    TIMEFRAME_M1, TIMEFRAME_M5, TIMEFRAME_M15, TIMEFRAME_M30, TIMEFRAME_H1, TIMEFRAME_H4, TIMEFRAME_D1 = range(7)
    ACCOUNT_TRADE_MODE_DEMO, ACCOUNT_TRADE_MODE_REAL = 0, 2
    SYMBOL_TRADE_MODE_DISABLED, SYMBOL_TRADE_MODE_FULL = 0, 4
    POSITION_TYPE_BUY, POSITION_TYPE_SELL = 0, 1
    ORDER_TYPE_BUY, ORDER_TYPE_SELL = 0, 1
    DEAL_TYPE_BUY, DEAL_TYPE_SELL, DEAL_TYPE_BALANCE = 0, 1, 2
    DEAL_ENTRY_IN, DEAL_ENTRY_OUT = 0, 1
    TRADE_ACTION_DEAL, TRADE_ACTION_SLTP = 1, 6
    ORDER_FILLING_FOK, ORDER_FILLING_IOC, ORDER_FILLING_RETURN = 0, 1, 2
    ORDER_TIME_GTC = 0

    def __init__(self):
        self.requests = []
        self.order_send_result = "ok"
        self.server_now = time.time() + OFFSET
        self.tick_msc = int(self.server_now * 1000)

    def initialize(self, *a, **k):
        return True

    def shutdown(self):
        pass

    def last_error(self):
        return (1, "Success")

    def terminal_info(self):
        return NS(connected=True)

    def account_info(self):
        return NS(login=123, balance=1000.0, equity=1010.0, margin=50.0, margin_free=960.0, margin_level=2020.0,
                  currency="USD", leverage=500, trade_mode=self.ACCOUNT_TRADE_MODE_DEMO, server="Demo-Server",
                  company="Broker", trade_allowed=True, trade_expert=True)

    def symbol_select(self, s, enable):
        return s != "BAD"

    def symbols_get(self):
        return [NS(name="EURUSD", visible=True), NS(name="XAUUSD", visible=True)]

    def symbol_info(self, s):
        return NS(name=s, digits=5, point=1e-5, trade_tick_size=1e-5, trade_tick_value=1.0, trade_contract_size=1e5,
                  volume_min=0.01, volume_max=50, volume_step=0.01, trade_stops_level=15, trade_freeze_level=0,
                  filling_mode=2, trade_mode=self.SYMBOL_TRADE_MODE_FULL, currency_profit="USD", spread=12,
                  description="Euro")

    def symbol_info_tick(self, s):
        return NS(bid=1.1, ask=1.10012, time=int(self.tick_msc / 1000), time_msc=self.tick_msc)

    def copy_rates_from_pos(self, s, tf, start, count):
        t0 = int(self.server_now // 60 * 60) - 60 * (count - 1)
        dtype = [("time", "i8"), ("open", "f8"), ("high", "f8"), ("low", "f8"), ("close", "f8"),
                 ("tick_volume", "i8"), ("spread", "i4"), ("real_volume", "i8")]
        return np.array([(t0 + 60 * i, 1.1, 1.1001, 1.0999, 1.1, 10, 12, 0) for i in range(count)], dtype=dtype)

    def positions_get(self, **kw):
        p = NS(ticket=555, symbol="EURUSD", type=self.POSITION_TYPE_SELL, volume=0.02, price_open=1.101,
               price_current=1.10012, sl=1.102, tp=1.099, profit=1.76, swap=-0.1, time=int(self.server_now) - 60,
               magic=9, comment="SB:abc")
        if "ticket" in kw:
            return (p,) if kw["ticket"] == 555 else ()
        return (p,)

    def history_deals_get(self, *a, **kw):
        base = dict(order=1, symbol="EURUSD", volume=0.02, swap=0, fee=0, magic=9, comment="SB:abc")
        return (NS(ticket=1, position_id=555, type=self.DEAL_TYPE_SELL, entry=self.DEAL_ENTRY_IN, price=1.101,
                   profit=0, commission=-0.14, time=int(self.server_now) - 60, reason=3, **base),
                NS(ticket=2, position_id=0, type=self.DEAL_TYPE_BALANCE, entry=0, price=0, profit=1000,
                   commission=0, time=0, reason=0, **base))

    def order_send(self, request):
        self.requests.append(request)
        if self.order_send_result == "none":
            return None
        return NS(retcode=10009, comment="Request executed", order=777, deal=0, price=request.get("price", 0),
                  volume=request.get("volume", 0), request_id=1)

    def order_calc_margin(self, otype, symbol, volume, price):
        return 22.0


@pytest.fixture
def mt5():
    fake = FakeMT5()
    c = MT5Connector(mt5_module=fake)
    assert c.connect()
    return fake, c


def test_account_and_symbol(mt5):
    fake, c = mt5
    a = c.account()
    assert a.is_demo and a.free_margin == 960.0 and a.trade_allowed
    spec = c.symbol_spec("EURUSD")
    assert spec.stops_level == 15 and spec.pip == pytest.approx(1e-4)
    assert c.symbol_spec("BAD") is None
    assert c.calc_margin("EURUSD", "BUY", 0.1, 1.1) == 22.0


def test_server_time_is_normalised_to_utc(mt5):
    fake, c = mt5
    assert c.server_offset == OFFSET
    tick = c.tick("EURUSD")
    assert abs(tick.time - time.time()) < 5
    df = c.rates("EURUSD", "M1", 10)
    assert abs(df["time"].iloc[-1] - time.time()) < 120
    assert abs(c.positions()[0].time - (time.time() - 60)) < 5


def test_positions_and_deals_mapping(mt5):
    fake, c = mt5
    p = c.positions(magic=9)[0]
    assert p.side == "SELL" and p.volume == 0.02 and p.comment == "SB:abc"
    assert c.positions(magic=1) == []
    deals = c.deals(*_range(), position_id=555)
    assert len(deals) == 1 and deals[0].entry == "IN" and deals[0].reason == "EXPERT"  # balance op filtered
    assert c.position_entry_commission(p) == pytest.approx(-0.14)


def _range():
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    return now - timedelta(days=1), now


def test_market_order_request(mt5):
    fake, c = mt5
    res = c.market_order("EURUSD", "BUY", 0.05, 1.099, 1.102, 20, 9, "SB:" + "x" * 40)
    assert res.success
    req = fake.requests[-1]
    assert req["type"] == fake.ORDER_TYPE_BUY and req["price"] == 1.10012
    assert req["type_filling"] == fake.ORDER_FILLING_IOC and len(req["comment"]) == 31
    assert req["magic"] == 9 and req["deviation"] == 20


def test_close_and_modify_requests(mt5):
    fake, c = mt5
    assert c.close_position(555, 10, 9, "SB:close").success
    req = fake.requests[-1]
    assert req["position"] == 555 and req["type"] == fake.ORDER_TYPE_BUY and req["price"] == 1.10012
    assert c.modify_position(555, 1.1015, 1.099).success
    assert fake.requests[-1]["action"] == fake.TRADE_ACTION_SLTP
    assert not c.close_position(1, 10, 9, "x").success


def test_order_send_none_means_unknown_outcome(mt5):
    fake, c = mt5
    fake.order_send_result = "none"
    with pytest.raises(ConnectorTimeout):
        c.market_order("EURUSD", "SELL", 0.01, 0, 0, 20, 9, "SB:x")


def test_market_closed_when_quotes_stale(mt5):
    fake, c = mt5
    assert c.is_market_open("EURUSD")
    c.stale_quote_seconds = 0
    assert not c.is_market_open("EURUSD")  # same quote, no update since last check
    fake.tick_msc += 1000
    assert c.is_market_open("EURUSD")
