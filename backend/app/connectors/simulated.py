"""Built-in simulated broker.

A self-contained paper-trading backend that behaves like an MT5 demo account:
live bid/ask with variable spread, regime-switching price paths (trends, ranges,
volatility clusters), broker-side SL/TP, per-lot commissions, margin checks,
minimum stop distances, volume steps, market hours and deal history.

It exists so the full platform can run (and be tested) on any OS without a
MetaTrader 5 terminal. It also supports failure injection (timeouts, requotes,
disconnects) to exercise the reliability code paths.
"""
from __future__ import annotations

import math
import threading
import time as _time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from .base import (
    RETCODE_DONE, RETCODE_INVALID, RETCODE_INVALID_STOPS, RETCODE_INVALID_VOLUME,
    RETCODE_MARKET_CLOSED, RETCODE_NO_CHANGES, RETCODE_NO_MONEY, RETCODE_REJECT, RETCODE_REQUOTE,
    RETCODE_TEXT, TIMEFRAME_SECONDS, AccountState, BrokerConnector, BrokerPosition, ConnectorError,
    ConnectorTimeout, DealRecord, OrderResult, SymbolSpec, Tick,
)

SECONDS_PER_YEAR = 365 * 24 * 3600


@dataclass
class SimSymbol:
    name: str
    digits: int
    contract: float
    price: float
    spread_points: float
    stops_level: int
    vol_annual: float
    commission_per_lot_side: float
    margin_leverage: float = 100.0
    quote_is_account: bool = True      # False for USDJPY-style quotes (profit in quote ccy)
    always_open: bool = False          # crypto trades 24/7
    volume_min: float = 0.01
    volume_max: float = 100.0
    volume_step: float = 0.01
    description: str = ""

    @property
    def point(self) -> float:
        return 10 ** -self.digits


DEFAULT_SYMBOLS: dict[str, SimSymbol] = {
    "EURUSD": SimSymbol("EURUSD", 5, 100_000, 1.08500, 8, 10, 0.20, 3.5, description="Euro vs US Dollar"),
    "GBPUSD": SimSymbol("GBPUSD", 5, 100_000, 1.27000, 12, 10, 0.22, 3.5, description="Pound vs US Dollar"),
    "USDJPY": SimSymbol("USDJPY", 3, 100_000, 150.000, 10, 10, 0.22, 3.5, quote_is_account=False,
                        description="US Dollar vs Yen"),
    "XAUUSD": SimSymbol("XAUUSD", 2, 100, 2650.00, 25, 20, 0.30, 3.5, description="Gold vs US Dollar"),
    "BTCUSD": SimSymbol("BTCUSD", 2, 1, 95000.00, 1500, 100, 0.80, 0.0, margin_leverage=10,
                        always_open=True, description="Bitcoin vs US Dollar"),
}


@dataclass
class _SymState:
    mid: float
    spread: float
    vol_mult: float = 1.0
    drift: float = 0.0
    regime_until: float = 0.0
    bars: list = field(default_factory=list)  # [t, o, h, l, c, tick_volume, spread]
    last_tick_time: float = 0.0


class SimClock:
    """Manual clock for deterministic tests."""

    def __init__(self, start: float | None = None):
        self.t = start if start is not None else _time.time()

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds


class SimulatedBroker(BrokerConnector):
    name = "sim"

    def __init__(self, symbols: dict[str, SimSymbol] | None = None, seed: int | None = None,
                 balance: float = 10_000.0, leverage: int = 100, clock: Callable[[], float] | None = None,
                 history_minutes: int = 6000, tick_interval: float = 0.5, respect_market_hours: bool = False):
        self._lock = threading.RLock()
        self._rng = np.random.default_rng(seed)
        self._clock = clock or _time.time
        self.symbols = dict(symbols or DEFAULT_SYMBOLS)
        self.balance = balance
        self.leverage = leverage
        self.tick_interval = tick_interval
        self.respect_market_hours = respect_market_hours
        self._connected = False
        self._positions: dict[int, dict] = {}
        self._deals: list[DealRecord] = []
        self._next_id = 100_000
        self.fail_queue: list[str] = []      # failure injection, consumed by trade operations
        self.order_send_calls = 0
        self._state: dict[str, _SymState] = {}
        self._last_advance = self._clock()
        self._init_history(history_minutes)

    # ------------------------------------------------------------------ internals
    def _now(self) -> float:
        return self._clock()

    def _id(self) -> int:
        self._next_id += 1
        return self._next_id

    def _sigma(self, s: SimSymbol) -> float:
        return s.vol_annual / math.sqrt(SECONDS_PER_YEAR)

    def _new_regime(self, st: _SymState, s: SimSymbol, now: float) -> None:
        r = self._rng.random()
        sig = self._sigma(s)
        if r < 0.35:
            st.drift = 0.0                                   # range
        else:
            direction = 1 if self._rng.random() < 0.5 else -1
            st.drift = direction * sig * self._rng.uniform(0.02, 0.06)   # trend
        st.regime_until = now + self._rng.uniform(15 * 60, 90 * 60)

    def _init_history(self, minutes: int) -> None:
        now = self._now()
        start = (math.floor(now / 60) - minutes) * 60
        for name, s in self.symbols.items():
            st = _SymState(mid=s.price, spread=s.spread_points)
            self._new_regime(st, s, start)
            self._state[name] = st
            self._simulate(name, start, now, dt=2.0)
        self._last_advance = now

    def _market_open_at(self, s: SimSymbol, t: float) -> bool:
        if s.always_open or not self.respect_market_hours:
            return True
        d = datetime.fromtimestamp(t, tz=timezone.utc)
        wd, h = d.weekday(), d.hour
        if wd == 5:
            return False
        if wd == 4 and h >= 21:
            return False
        if wd == 6 and h < 21:
            return False
        return True

    def _simulate(self, name: str, t0: float, t1: float, dt: float) -> None:
        """Advance one symbol from t0 to t1, appending M1 bars and checking SL/TP."""
        s, st = self.symbols[name], self._state[name]
        sig = self._sigma(s)
        t = t0
        while t < t1 - 1e-9:
            chunk_end = min(t1, (math.floor(t / 60) + 1) * 60)  # never cross a minute boundary
            n = max(1, int(round((chunk_end - t) / dt)))
            if not self._market_open_at(s, t):
                t = chunk_end
                continue
            if t >= st.regime_until:
                self._new_regime(st, s, t)
            # volatility clustering (mean reverting multiplier)
            st.vol_mult = float(np.clip(st.vol_mult + 0.08 * (1 - st.vol_mult) + self._rng.normal(0, 0.06), 0.4, 3.0))
            step = (chunk_end - t) / n
            z = self._rng.standard_normal(n)
            rets = st.drift * step + sig * st.vol_mult * math.sqrt(step) * z
            path = st.mid * np.exp(np.cumsum(rets))
            spread_pts = s.spread_points * (1 + 0.5 * max(0.0, st.vol_mult - 1)) * self._rng.uniform(0.85, 1.35)
            st.spread = spread_pts
            half = spread_pts * s.point / 2
            times = t + step * np.arange(1, n + 1)
            self._check_stops(name, path - half, path + half, times)
            minute = math.floor(t / 60) * 60
            hi, lo = float(path.max()), float(path.min())
            if st.bars and st.bars[-1][0] == minute:
                b = st.bars[-1]
                b[2] = max(b[2], hi)
                b[3] = min(b[3], lo)
                b[4] = float(path[-1])
                b[5] += n
                b[6] = spread_pts
            else:
                st.bars.append([minute, st.mid, max(hi, st.mid), min(lo, st.mid), float(path[-1]), n, spread_pts])
                if len(st.bars) > 20_000:
                    del st.bars[:5000]
            st.mid = float(path[-1])
            st.last_tick_time = chunk_end
            t = chunk_end

    def _advance(self) -> None:
        now = self._now()
        if now <= self._last_advance:
            return
        for name in self.symbols:
            self._simulate(name, self._last_advance, now, dt=self.tick_interval)
        self._last_advance = now

    def _bid_ask(self, name: str) -> tuple[float, float]:
        s, st = self.symbols[name], self._state[name]
        half = st.spread * s.point / 2
        return round(st.mid - half, s.digits), round(st.mid + half, s.digits)

    def _profit(self, name: str, side: str, volume: float, open_price: float, close_price: float) -> float:
        s = self.symbols[name]
        diff = (close_price - open_price) if side == "BUY" else (open_price - close_price)
        raw = diff * s.contract * volume
        if not s.quote_is_account:
            raw /= close_price
        return round(raw, 2)

    def _check_stops(self, name: str, bids: np.ndarray, asks: np.ndarray, times: np.ndarray) -> None:
        for ticket, p in list(self._positions.items()):
            if p["symbol"] != name:
                continue
            if p["side"] == "BUY":
                px = bids
                sl_hit = np.nonzero(px <= p["sl"])[0] if p["sl"] > 0 else np.array([], int)
                tp_hit = np.nonzero(px >= p["tp"])[0] if p["tp"] > 0 else np.array([], int)
            else:
                px = asks
                sl_hit = np.nonzero(px >= p["sl"])[0] if p["sl"] > 0 else np.array([], int)
                tp_hit = np.nonzero(px <= p["tp"])[0] if p["tp"] > 0 else np.array([], int)
            first_sl = sl_hit[0] if len(sl_hit) else None
            first_tp = tp_hit[0] if len(tp_hit) else None
            if first_sl is None and first_tp is None:
                continue
            if first_tp is None or (first_sl is not None and first_sl <= first_tp):
                idx, reason = first_sl, "SL"
            else:
                idx, reason = first_tp, "TP"
            price = round(float(px[idx]), self.symbols[name].digits)
            self._close_internal(ticket, price, float(times[idx]), reason, p["magic"], "")

    def _close_internal(self, ticket: int, price: float, t: float, reason: str, magic: int, comment: str) -> DealRecord:
        p = self._positions.pop(ticket)
        s = self.symbols[p["symbol"]]
        profit = self._profit(p["symbol"], p["side"], p["volume"], p["price_open"], price)
        commission = -round(s.commission_per_lot_side * p["volume"], 2)
        self.balance += profit + commission + p["swap"]
        deal = DealRecord(
            ticket=self._id(), order=self._id(), position_id=ticket, symbol=p["symbol"],
            side="SELL" if p["side"] == "BUY" else "BUY", entry="OUT", volume=p["volume"], price=price,
            profit=profit, commission=commission, swap=p["swap"], fee=0.0, time=t, reason=reason,
            magic=magic, comment=comment,
        )
        self._deals.append(deal)
        return deal

    def _floating(self) -> float:
        total = 0.0
        for p in self._positions.values():
            bid, ask = self._bid_ask(p["symbol"])
            px = bid if p["side"] == "BUY" else ask
            total += self._profit(p["symbol"], p["side"], p["volume"], p["price_open"], px) + p["swap"]
        return total

    def _used_margin(self) -> float:
        return sum(self._margin(p["symbol"], p["volume"], p["price_open"]) for p in self._positions.values())

    def _margin(self, name: str, volume: float, price: float) -> float:
        s = self.symbols[name]
        notional = volume * s.contract * (price if s.quote_is_account else 1.0)
        return round(notional / min(s.margin_leverage, self.leverage), 2)

    def _consume_failure(self) -> str | None:
        return self.fail_queue.pop(0) if self.fail_queue else None

    def _require_connection(self) -> None:
        if not self._connected:
            raise ConnectorError("simulated terminal not connected")

    # ------------------------------------------------------------------ public API
    def connect(self) -> bool:
        with self._lock:
            self._connected = True
            return True

    def disconnect(self) -> None:
        with self._lock:
            self._connected = False

    def is_connected(self) -> bool:
        return self._connected

    def set_price(self, symbol: str, mid: float, spread_points: float | None = None) -> None:
        """Test helper: move the market instantly (checks SL/TP)."""
        with self._lock:
            self._advance()
            st = self._state[symbol]
            st.mid = mid
            if spread_points is not None:
                st.spread = spread_points
            s = self.symbols[symbol]
            half = st.spread * s.point / 2
            now = self._now()
            self._check_stops(symbol, np.array([mid - half]), np.array([mid + half]), np.array([now]))
            if st.bars:
                b = st.bars[-1]
                b[2], b[3], b[4] = max(b[2], mid), min(b[3], mid), mid

    def account(self) -> AccountState | None:
        with self._lock:
            self._require_connection()
            self._advance()
            equity = self.balance + self._floating()
            margin = self._used_margin()
            return AccountState(
                login=5_000_001, balance=round(self.balance, 2), equity=round(equity, 2), margin=margin,
                free_margin=round(equity - margin, 2), margin_level=round(equity / margin * 100, 2) if margin else 0.0,
                currency="USD", leverage=self.leverage, is_demo=True, server="ScalpBot-Simulator",
                company="Simulated Broker", trade_allowed=True,
            )

    def available_symbols(self) -> list[str]:
        return list(self.symbols)

    def symbol_spec(self, symbol: str) -> SymbolSpec | None:
        with self._lock:
            s = self.symbols.get(symbol)
            if not s:
                return None
            self._advance()
            st = self._state[symbol]
            tick_size = s.point
            tick_value = s.contract * tick_size
            if not s.quote_is_account:
                tick_value /= st.mid
            return SymbolSpec(
                name=s.name, digits=s.digits, point=s.point, trade_tick_size=tick_size,
                trade_tick_value=tick_value, contract_size=s.contract, volume_min=s.volume_min,
                volume_max=s.volume_max, volume_step=s.volume_step, stops_level=s.stops_level,
                freeze_level=0, filling_mode=3, trade_allowed=True, currency_profit="USD",
                spread=int(round(st.spread)), description=s.description,
            )

    def tick(self, symbol: str) -> Tick | None:
        with self._lock:
            self._require_connection()
            if symbol not in self.symbols:
                return None
            self._advance()
            bid, ask = self._bid_ask(symbol)
            return Tick(symbol, bid, ask, self._state[symbol].last_tick_time, self.symbols[symbol].point)

    def rates(self, symbol: str, timeframe: str, count: int) -> pd.DataFrame:
        with self._lock:
            self._require_connection()
            self._advance()
            bars = self._state[symbol].bars
            tf = TIMEFRAME_SECONDS[timeframe]
            m1 = pd.DataFrame(bars[-(count * (tf // 60) + tf // 60):],
                              columns=["time", "open", "high", "low", "close", "tick_volume", "spread"])
        if tf == 60:
            df = m1
        else:
            m1["bucket"] = (m1["time"] // tf) * tf
            df = m1.groupby("bucket", as_index=False).agg(
                open=("open", "first"), high=("high", "max"), low=("low", "min"), close=("close", "last"),
                tick_volume=("tick_volume", "sum"), spread=("spread", "last"),
            ).rename(columns={"bucket": "time"})
        digits = self.symbols[symbol].digits
        for c in ("open", "high", "low", "close"):
            df[c] = df[c].round(digits)
        df["time"] = df["time"].astype("int64")
        return df.tail(count).reset_index(drop=True)

    def positions(self, magic: int | None = None) -> list[BrokerPosition]:
        with self._lock:
            self._require_connection()
            self._advance()
            out = []
            for ticket, p in self._positions.items():
                if magic is not None and p["magic"] != magic:
                    continue
                bid, ask = self._bid_ask(p["symbol"])
                cur = bid if p["side"] == "BUY" else ask
                out.append(BrokerPosition(
                    ticket=ticket, symbol=p["symbol"], side=p["side"], volume=p["volume"],
                    price_open=p["price_open"], price_current=cur, sl=p["sl"], tp=p["tp"],
                    profit=self._profit(p["symbol"], p["side"], p["volume"], p["price_open"], cur),
                    swap=p["swap"], time=p["time"], magic=p["magic"], comment=p["comment"],
                    commission=p["commission"],
                ))
            return out

    def deals(self, date_from: datetime, date_to: datetime, position_id: int | None = None) -> list[DealRecord]:
        with self._lock:
            self._require_connection()
            self._advance()
            if position_id is not None:  # like MT5 history_deals_get(position=...), ignores dates
                return [d for d in self._deals if d.position_id == position_id]
            f, t = date_from.timestamp(), date_to.timestamp()
            return [d for d in self._deals if f <= d.time <= t]

    def _validate_volume(self, s: SimSymbol, volume: float) -> bool:
        steps = round(volume / s.volume_step, 6)
        return s.volume_min <= volume <= s.volume_max and abs(steps - round(steps)) < 1e-6

    def market_order(self, symbol: str, side: str, volume: float, sl: float, tp: float,
                     deviation: int, magic: int, comment: str) -> OrderResult:
        with self._lock:
            t0 = _time.perf_counter()
            self.order_send_calls += 1
            failure = self._consume_failure()
            if failure == "disconnect":
                self._connected = False
                raise ConnectorError("connection lost")
            if failure == "timeout_before_fill":
                raise ConnectorTimeout("order_send timed out")
            self._require_connection()
            self._advance()
            s = self.symbols.get(symbol)
            if not s:
                return OrderResult(False, RETCODE_INVALID, "unknown symbol")
            if failure == "requote":
                return OrderResult(False, RETCODE_REQUOTE, RETCODE_TEXT[RETCODE_REQUOTE])
            if failure == "reject":
                return OrderResult(False, RETCODE_REJECT, RETCODE_TEXT[RETCODE_REJECT])
            if not self._market_open_at(s, self._now()):
                return OrderResult(False, RETCODE_MARKET_CLOSED, RETCODE_TEXT[RETCODE_MARKET_CLOSED])
            if not self._validate_volume(s, volume):
                return OrderResult(False, RETCODE_INVALID_VOLUME, RETCODE_TEXT[RETCODE_INVALID_VOLUME])
            bid, ask = self._bid_ask(symbol)
            price = ask if side == "BUY" else bid
            min_dist = s.stops_level * s.point
            ref = bid if side == "BUY" else ask
            for level, is_sl in ((sl, True), (tp, False)):
                if level <= 0:
                    continue
                wrong_side = (level >= ref) if (side == "BUY") == is_sl else (level <= ref)
                if wrong_side or abs(ref - level) < min_dist - 1e-12:
                    return OrderResult(False, RETCODE_INVALID_STOPS, RETCODE_TEXT[RETCODE_INVALID_STOPS])
            margin = self._margin(symbol, volume, price)
            equity = self.balance + self._floating()
            if margin > equity - self._used_margin():
                return OrderResult(False, RETCODE_NO_MONEY, RETCODE_TEXT[RETCODE_NO_MONEY])
            ticket = self._id()
            commission = -round(s.commission_per_lot_side * volume, 2)
            self.balance += commission
            now = self._now()
            self._positions[ticket] = dict(symbol=symbol, side=side, volume=volume, price_open=price, sl=sl, tp=tp,
                                           swap=0.0, time=now, magic=magic, comment=comment[:31], commission=commission)
            deal = DealRecord(ticket=self._id(), order=ticket, position_id=ticket, symbol=symbol, side=side,
                              entry="IN", volume=volume, price=price, profit=0.0, commission=commission, swap=0.0,
                              fee=0.0, time=now, reason="EXPERT", magic=magic, comment=comment[:31])
            self._deals.append(deal)
            if failure == "timeout_after_fill":
                raise ConnectorTimeout("order_send timed out (order was actually filled)")
            return OrderResult(True, RETCODE_DONE, "Done", order=ticket, deal=deal.ticket, position_ticket=ticket,
                               price=price, volume=volume, latency_ms=(_time.perf_counter() - t0) * 1000)

    def close_position(self, ticket: int, deviation: int, magic: int, comment: str,
                       volume: float | None = None) -> OrderResult:
        with self._lock:
            failure = self._consume_failure()
            if failure == "disconnect":
                self._connected = False
                raise ConnectorError("connection lost")
            if failure == "timeout_before_fill":
                raise ConnectorTimeout("close timed out")
            self._require_connection()
            self._advance()
            p = self._positions.get(ticket)
            if not p:
                return OrderResult(False, RETCODE_INVALID, "position not found")
            if failure == "requote":
                return OrderResult(False, RETCODE_REQUOTE, RETCODE_TEXT[RETCODE_REQUOTE])
            if not self._market_open_at(self.symbols[p["symbol"]], self._now()):
                return OrderResult(False, RETCODE_MARKET_CLOSED, RETCODE_TEXT[RETCODE_MARKET_CLOSED])
            bid, ask = self._bid_ask(p["symbol"])
            price = bid if p["side"] == "BUY" else ask
            deal = self._close_internal(ticket, price, self._now(), "EXPERT", magic, comment[:31])
            if failure == "timeout_after_fill":
                raise ConnectorTimeout("close timed out (position was actually closed)")
            return OrderResult(True, RETCODE_DONE, "Done", order=deal.order, deal=deal.ticket, position_ticket=ticket,
                               price=price, volume=deal.volume)

    def modify_position(self, ticket: int, sl: float, tp: float) -> OrderResult:
        with self._lock:
            self._require_connection()
            self._advance()
            p = self._positions.get(ticket)
            if not p:
                return OrderResult(False, RETCODE_INVALID, "position not found")
            s = self.symbols[p["symbol"]]
            if abs(p["sl"] - sl) < s.point / 2 and abs(p["tp"] - tp) < s.point / 2:
                return OrderResult(False, RETCODE_NO_CHANGES, RETCODE_TEXT[RETCODE_NO_CHANGES])
            bid, ask = self._bid_ask(p["symbol"])
            ref = bid if p["side"] == "BUY" else ask
            min_dist = s.stops_level * s.point
            if sl > 0:
                bad = sl >= ref if p["side"] == "BUY" else sl <= ref
                if bad or abs(ref - sl) < min_dist - 1e-12:
                    return OrderResult(False, RETCODE_INVALID_STOPS, RETCODE_TEXT[RETCODE_INVALID_STOPS])
            if tp > 0:
                bad = tp <= ref if p["side"] == "BUY" else tp >= ref
                if bad or abs(ref - tp) < min_dist - 1e-12:
                    return OrderResult(False, RETCODE_INVALID_STOPS, RETCODE_TEXT[RETCODE_INVALID_STOPS])
            p["sl"], p["tp"] = sl, tp
            return OrderResult(True, RETCODE_DONE, "Done", position_ticket=ticket)

    def calc_margin(self, symbol: str, side: str, volume: float, price: float) -> float | None:
        with self._lock:
            if symbol not in self.symbols:
                return None
            return self._margin(symbol, volume, price)

    def is_market_open(self, symbol: str) -> bool:
        s = self.symbols.get(symbol)
        return bool(s) and self._market_open_at(s, self._now())

    def server_time(self) -> float:
        return self._now()

    # test helper
    def force_disconnect(self) -> None:
        self._connected = False

