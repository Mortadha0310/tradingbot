"""MetaTrader 5 connector (official ``MetaTrader5`` Python package).

Notes on MT5 behaviour handled here:
* The package talks to a locally running terminal over IPC; it is Windows-only and
  NOT thread-safe, so every call goes through a single re-entrant lock.
* ``order_send`` can return ``None`` (IPC failure / timeout). The outcome is then
  unknown and is reported as ``ConnectorTimeout`` so the executor verifies the
  account state before any retry (prevents duplicate orders).
* Filling mode must match the symbol's allowed modes (FOK / IOC / RETURN).
* Position commission is not exposed on positions; it is read from entry deals.
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timedelta, timezone

import pandas as pd

from .base import (
    RETCODE_CONNECTION, RETCODE_INVALID, RETCODE_TEXT, SUCCESS_RETCODES, AccountState,
    BrokerConnector, BrokerPosition, ConnectorError, ConnectorTimeout, DealRecord, OrderResult, SymbolSpec, Tick,
)

log = logging.getLogger(__name__)

DEAL_REASONS = {0: "CLIENT", 1: "MOBILE", 2: "WEB", 3: "EXPERT", 4: "SL", 5: "TP", 6: "STOP_OUT",
                7: "ROLLOVER", 8: "VMARGIN", 9: "SPLIT"}


class MT5Connector(BrokerConnector):
    name = "mt5"

    def __init__(self, path: str | None = None, login: int | None = None, password: str | None = None,
                 server: str | None = None, timeout_ms: int = 10_000, mt5_module=None):
        if mt5_module is None:
            try:
                import MetaTrader5 as mt5_module  # type: ignore
            except ImportError as exc:  # pragma: no cover - depends on platform
                raise ConnectorError(
                    "MetaTrader5 package not available. It requires Windows and `pip install MetaTrader5`."
                ) from exc
        self.mt5 = mt5_module
        self.path, self.login, self.password, self.server = path, login, password, server
        self.timeout_ms = timeout_ms
        self._lock = threading.RLock()
        self._connected = False
        self._selected: set[str] = set()
        self._commission_cache: dict[int, float] = {}
        self._quote_seen: dict[str, tuple[int, float]] = {}
        self.stale_quote_seconds = 300
        # MT5 returns timestamps in trade-server time (often UTC+2/+3). All times leaving
        # this connector are converted to real UTC epoch seconds using this offset.
        self.server_offset = 0.0
        self._offset_checked = 0.0
        self._tf = {
            "M1": self.mt5.TIMEFRAME_M1, "M5": self.mt5.TIMEFRAME_M5, "M15": self.mt5.TIMEFRAME_M15,
            "M30": self.mt5.TIMEFRAME_M30, "H1": self.mt5.TIMEFRAME_H1, "H4": self.mt5.TIMEFRAME_H4,
            "D1": self.mt5.TIMEFRAME_D1,
        }

    # ---------------------------------------------------------------- connection
    def connect(self) -> bool:
        with self._lock:
            kwargs = {"timeout": self.timeout_ms}
            if self.login:
                kwargs.update(login=int(self.login), password=self.password or "", server=self.server or "")
            ok = self.mt5.initialize(self.path, **kwargs) if self.path else self.mt5.initialize(**kwargs)
            if not ok:
                log.error("MT5 initialize failed: %s", self.mt5.last_error())
                self._connected = False
                return False
            info = self.mt5.terminal_info()
            self._connected = bool(info and info.connected)
            self._selected.clear()
            self._offset_checked = 0.0
            if self._connected:
                self._update_offset()
            if not self._connected:
                log.warning("MT5 terminal started but not connected to the trade server")
            return self._connected

    def disconnect(self) -> None:
        with self._lock:
            try:
                self.mt5.shutdown()
            finally:
                self._connected = False

    def is_connected(self) -> bool:
        with self._lock:
            try:
                info = self.mt5.terminal_info()
            except Exception:  # noqa: BLE001
                info = None
            self._connected = bool(info and info.connected)
            return self._connected

    def _update_offset(self) -> None:
        if time.time() - self._offset_checked < 600:
            return
        self._offset_checked = time.time()
        newest = 0.0
        for sym in list(self._selected) or ["EURUSD"]:
            t = self._call(self.mt5.symbol_info_tick, sym)
            if t is not None:
                newest = max(newest, float(t.time))
        if not newest:
            return
        diff = newest - time.time()
        rounded = round(diff / 1800) * 1800
        if abs(diff - rounded) < 180:  # only trust fresh quotes
            self.server_offset = float(rounded)

    def _utc(self, server_ts: float) -> float:
        return float(server_ts) - self.server_offset

    def server_time(self) -> float:
        """UTC epoch seconds (all connector output is normalised to UTC)."""
        return time.time()

    def _call(self, fn, *args, **kwargs):
        with self._lock:
            try:
                return fn(*args, **kwargs)
            except Exception as exc:  # noqa: BLE001 - IPC errors surface as generic exceptions
                self._connected = False
                raise ConnectorError(str(exc)) from exc

    # ---------------------------------------------------------------- account / symbols
    def account(self) -> AccountState | None:
        a = self._call(self.mt5.account_info)
        if a is None:
            return None
        return AccountState(
            login=a.login, balance=a.balance, equity=a.equity, margin=a.margin, free_margin=a.margin_free,
            margin_level=a.margin_level or 0.0, currency=a.currency, leverage=a.leverage,
            is_demo=a.trade_mode == self.mt5.ACCOUNT_TRADE_MODE_DEMO, server=a.server, company=a.company,
            trade_allowed=bool(a.trade_allowed and a.trade_expert),
        )

    def _ensure_selected(self, symbol: str) -> bool:
        if symbol in self._selected:
            return True
        if self._call(self.mt5.symbol_select, symbol, True):
            self._selected.add(symbol)
            return True
        return False

    def available_symbols(self) -> list[str]:
        syms = self._call(self.mt5.symbols_get) or []
        return [s.name for s in syms if getattr(s, "visible", True)]

    def symbol_spec(self, symbol: str) -> SymbolSpec | None:
        if not self._ensure_selected(symbol):
            return None
        s = self._call(self.mt5.symbol_info, symbol)
        if s is None:
            return None
        return SymbolSpec(
            name=s.name, digits=s.digits, point=s.point, trade_tick_size=s.trade_tick_size or s.point,
            trade_tick_value=s.trade_tick_value, contract_size=s.trade_contract_size, volume_min=s.volume_min,
            volume_max=s.volume_max, volume_step=s.volume_step, stops_level=s.trade_stops_level,
            freeze_level=s.trade_freeze_level, filling_mode=s.filling_mode,
            trade_allowed=s.trade_mode != self.mt5.SYMBOL_TRADE_MODE_DISABLED,
            currency_profit=s.currency_profit, spread=s.spread, description=getattr(s, "description", ""),
        )

    def tick(self, symbol: str) -> Tick | None:
        if not self._ensure_selected(symbol):
            return None
        t = self._call(self.mt5.symbol_info_tick, symbol)
        if t is None:
            return None
        info = self._call(self.mt5.symbol_info, symbol)
        self._update_offset()
        ts = float(t.time_msc) / 1000 if getattr(t, "time_msc", 0) else float(t.time)
        return Tick(symbol, t.bid, t.ask, self._utc(ts), info.point if info else 0.0)

    def rates(self, symbol: str, timeframe: str, count: int) -> pd.DataFrame:
        self._ensure_selected(symbol)
        data = self._call(self.mt5.copy_rates_from_pos, symbol, self._tf[timeframe], 0, count)
        if data is None or len(data) == 0:
            return pd.DataFrame(columns=["time", "open", "high", "low", "close", "tick_volume", "spread"])
        df = pd.DataFrame(data)
        df["time"] = (df["time"].astype("int64") - int(self.server_offset)).astype("int64")
        return df[["time", "open", "high", "low", "close", "tick_volume", "spread"]]

    # ---------------------------------------------------------------- positions / history
    def positions(self, magic: int | None = None) -> list[BrokerPosition]:
        raw = self._call(self.mt5.positions_get)
        if raw is None:
            err = self.mt5.last_error()
            if err and err[0] not in (1, 0):  # 1 = RES_S_OK with empty result
                raise ConnectorError(f"positions_get failed: {err}")
            raw = ()
        out = []
        for p in raw:
            if magic is not None and p.magic != magic:
                continue
            out.append(BrokerPosition(
                ticket=p.ticket, symbol=p.symbol, side="BUY" if p.type == self.mt5.POSITION_TYPE_BUY else "SELL",
                volume=p.volume, price_open=p.price_open, price_current=p.price_current, sl=p.sl, tp=p.tp,
                profit=p.profit, swap=p.swap, time=self._utc(p.time), magic=p.magic, comment=p.comment,
                commission=self._commission_cache.get(p.ticket, 0.0),
            ))
        return out

    def deals(self, date_from: datetime, date_to: datetime, position_id: int | None = None) -> list[DealRecord]:
        if position_id is not None:
            raw = self._call(self.mt5.history_deals_get, position=position_id)
        else:
            pad = timedelta(seconds=abs(self.server_offset) + 3600)
            raw = self._call(self.mt5.history_deals_get, date_from - pad, date_to + pad)
        out = []
        for d in raw or ():
            if d.type not in (self.mt5.DEAL_TYPE_BUY, self.mt5.DEAL_TYPE_SELL):
                continue  # balance / credit operations
            out.append(DealRecord(
                ticket=d.ticket, order=d.order, position_id=d.position_id, symbol=d.symbol,
                side="BUY" if d.type == self.mt5.DEAL_TYPE_BUY else "SELL",
                entry="IN" if d.entry == self.mt5.DEAL_ENTRY_IN else "OUT", volume=d.volume, price=d.price,
                profit=d.profit, commission=d.commission, swap=d.swap, fee=getattr(d, "fee", 0.0),
                time=self._utc(d.time), reason=DEAL_REASONS.get(d.reason, str(d.reason)), magic=d.magic,
                comment=d.comment,
            ))
        return out

    def position_entry_commission(self, position: BrokerPosition) -> float:
        if position.ticket in self._commission_cache:
            return self._commission_cache[position.ticket]
        deals = self.deals(datetime.now(timezone.utc) - timedelta(days=30), datetime.now(timezone.utc),
                           position_id=position.ticket)
        commission = sum(d.commission + d.fee for d in deals if d.entry == "IN")
        self._commission_cache[position.ticket] = commission
        return commission

    # ---------------------------------------------------------------- trading
    def _filling(self, symbol: str) -> int:
        info = self._call(self.mt5.symbol_info, symbol)
        mode = info.filling_mode if info else 0
        if mode & 1:
            return self.mt5.ORDER_FILLING_FOK
        if mode & 2:
            return self.mt5.ORDER_FILLING_IOC
        return self.mt5.ORDER_FILLING_RETURN

    def _send(self, request: dict) -> OrderResult:
        t0 = time.perf_counter()
        with self._lock:
            try:
                res = self.mt5.order_send(request)
            except Exception as exc:  # noqa: BLE001
                raise ConnectorTimeout(f"order_send raised: {exc}") from exc
            latency = (time.perf_counter() - t0) * 1000
            if res is None:
                raise ConnectorTimeout(f"order_send returned None: {self.mt5.last_error()}")
        ok = res.retcode in SUCCESS_RETCODES
        return OrderResult(
            success=ok, retcode=res.retcode, message=res.comment or RETCODE_TEXT.get(res.retcode, ""),
            order=res.order, deal=res.deal, position_ticket=getattr(res, "order", 0), price=res.price,
            volume=res.volume, latency_ms=latency, raw={"request_id": getattr(res, "request_id", 0)},
        )

    def market_order(self, symbol: str, side: str, volume: float, sl: float, tp: float,
                     deviation: int, magic: int, comment: str) -> OrderResult:
        tick = self.tick(symbol)
        if tick is None:
            return OrderResult(False, RETCODE_CONNECTION, "no tick")
        request = {
            "action": self.mt5.TRADE_ACTION_DEAL, "symbol": symbol, "volume": float(volume),
            "type": self.mt5.ORDER_TYPE_BUY if side == "BUY" else self.mt5.ORDER_TYPE_SELL,
            "price": tick.ask if side == "BUY" else tick.bid, "sl": float(sl), "tp": float(tp),
            "deviation": int(deviation), "magic": int(magic), "comment": comment[:31],
            "type_time": self.mt5.ORDER_TIME_GTC, "type_filling": self._filling(symbol),
        }
        result = self._send(request)
        if result.success and result.deal:
            # the position id of a netting/hedging market fill equals the order ticket
            deals = self._call(self.mt5.history_deals_get, ticket=result.deal) or ()
            for d in deals:
                result.position_ticket = d.position_id
                self._commission_cache[d.position_id] = d.commission + getattr(d, "fee", 0.0)
        return result

    def close_position(self, ticket: int, deviation: int, magic: int, comment: str,
                       volume: float | None = None) -> OrderResult:
        found = self._call(self.mt5.positions_get, ticket=ticket)
        if not found:
            return OrderResult(False, RETCODE_INVALID, "position not found")
        p = found[0]
        tick = self.tick(p.symbol)
        if tick is None:
            return OrderResult(False, RETCODE_CONNECTION, "no tick")
        is_buy = p.type == self.mt5.POSITION_TYPE_BUY
        request = {
            "action": self.mt5.TRADE_ACTION_DEAL, "symbol": p.symbol, "volume": float(volume or p.volume),
            "type": self.mt5.ORDER_TYPE_SELL if is_buy else self.mt5.ORDER_TYPE_BUY, "position": ticket,
            "price": tick.bid if is_buy else tick.ask, "deviation": int(deviation), "magic": int(magic),
            "comment": comment[:31], "type_time": self.mt5.ORDER_TIME_GTC, "type_filling": self._filling(p.symbol),
        }
        result = self._send(request)
        result.position_ticket = ticket
        return result

    def modify_position(self, ticket: int, sl: float, tp: float) -> OrderResult:
        found = self._call(self.mt5.positions_get, ticket=ticket)
        if not found:
            return OrderResult(False, RETCODE_INVALID, "position not found")
        request = {"action": self.mt5.TRADE_ACTION_SLTP, "symbol": found[0].symbol, "position": ticket,
                   "sl": float(sl), "tp": float(tp)}
        result = self._send(request)
        result.position_ticket = ticket
        return result

    def calc_margin(self, symbol: str, side: str, volume: float, price: float) -> float | None:
        otype = self.mt5.ORDER_TYPE_BUY if side == "BUY" else self.mt5.ORDER_TYPE_SELL
        return self._call(self.mt5.order_calc_margin, otype, symbol, float(volume), float(price))

    def is_market_open(self, symbol: str) -> bool:
        """Market considered closed when trading is disabled or quotes stop updating.

        MT5 tick timestamps are in *server* time (often UTC+2/3), so staleness is
        measured with the local wall clock between quote changes instead.
        """
        info = self._call(self.mt5.symbol_info, symbol)
        if info is None or info.trade_mode == self.mt5.SYMBOL_TRADE_MODE_DISABLED:
            return False
        t = self._call(self.mt5.symbol_info_tick, symbol)
        if t is None:
            return False
        now = time.time()
        last = self._quote_seen.get(symbol)
        if last is None or last[0] != t.time_msc:
            self._quote_seen[symbol] = (t.time_msc, now)
            return True
        return (now - last[1]) < self.stale_quote_seconds


__all__ = ["MT5Connector"]
