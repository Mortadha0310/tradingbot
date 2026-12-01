"""Order execution with idempotency.

Duplicate-order protection:
1. Every entry gets a unique client order id embedded in the MT5 comment
   (``SB:<id>``) plus the bot's magic number, and is persisted as PENDING
   *before* the request is sent.
2. When the outcome is unknown (timeout / IPC failure / connection drop) the
   executor never blindly resends. It first searches open positions and recent
   deals for the client id (and, as fallback, a matching symbol/side/volume fill
   after the request time). Only when the broker confirms nothing was filled is a
   retry allowed.
3. Close requests are de-duplicated per ticket; a failed close is re-verified
   (the position may already be gone).
"""
from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from ..connectors.base import (
    RETCODE_CONNECTION, RETCODE_ERROR, RETCODE_MARKET_CLOSED, RETCODE_NO_CHANGES, RETCODE_NO_MONEY, RETCODE_TEXT,
    RETCODE_TIMEOUT, RETCODE_UNKNOWN, BrokerConnector, BrokerPosition, ConnectorError, ConnectorTimeout, OrderResult,
    SymbolSpec,
)
from .planner import TradePlan, stop_levels
from .units import normalize_price

COMMENT_PREFIX = "SB:"
# retcodes after which the server may still have executed the request
UNCERTAIN_RETCODES = {RETCODE_TIMEOUT, RETCODE_CONNECTION, RETCODE_ERROR, RETCODE_UNKNOWN}


def new_client_id() -> str:
    return uuid.uuid4().hex[:14]


def comment_for(client_id: str) -> str:
    return f"{COMMENT_PREFIX}{client_id}"


@dataclass
class ExecutionReport:
    success: bool
    client_order_id: str
    ticket: int = 0
    price: float = 0.0
    volume: float = 0.0
    sl: float = 0.0
    tp: float = 0.0
    attempts: int = 0
    retcode: int = 0
    message: str = ""
    recovered: bool = False          # fill confirmed via verification after an unknown outcome
    latency_ms: float = 0.0
    errors: list[str] = field(default_factory=list)


class OrderExecutor:
    def __init__(self, connector: BrokerConnector, repo, magic: int, log=None, max_attempts: int = 3,
                 verify_delay_s: float = 0.4):
        self.c, self.repo, self.magic, self.log = connector, repo, magic, log
        self.max_attempts = max_attempts
        self.verify_delay_s = verify_delay_s
        self._closing: dict[int, float] = {}
        self._close_reasons: dict[int, str] = {}
        self._symbol_locks: dict[str, threading.Lock] = {}
        self._lock = threading.Lock()

    def _emit(self, level: str, msg: str, **data) -> None:
        if self.log:
            self.log(level, "execution", msg, **data)

    def _record(self, cid: str, action: str, attempt: int, result: OrderResult | None, request: dict,
                message: str = "", ticket: int | None = None) -> None:
        if not self.repo:
            return
        self.repo.log_order_event(
            client_order_id=cid, action=action, attempt=attempt,
            ticket=ticket or (result.position_ticket if result else None),
            retcode=result.retcode if result else RETCODE_UNKNOWN, success=bool(result and result.success),
            message=message or (result.message if result else "unknown outcome"), request=request,
            latency_ms=result.latency_ms if result else 0.0,
        )

    def symbol_lock(self, symbol: str) -> threading.Lock:
        with self._lock:
            return self._symbol_locks.setdefault(symbol, threading.Lock())

    # ------------------------------------------------------------ verification
    def find_fill(self, client_id: str, symbol: str, side: str, volume: float, since: float,
                  known_tickets: set[int]) -> BrokerPosition | None:
        comment = comment_for(client_id)
        try:
            positions = self.c.positions(self.magic)
        except ConnectorError:
            return None
        for p in positions:
            if p.comment == comment:
                return p
        # Fallback: some brokers rewrite comments. Match an unknown position of ours opened after the request.
        for p in positions:
            if (p.ticket not in known_tickets and p.symbol == symbol and p.side == side
                    and abs(p.volume - volume) < 1e-9 and p.time >= since - 5 and not p.comment.startswith(COMMENT_PREFIX)):
                return p
        return None

    def fill_already_closed(self, client_id: str, since: float) -> bool:
        """The order filled and the position was closed (e.g. SL) before we verified."""
        try:
            deals = self.c.deals(datetime.fromtimestamp(since - 60, tz=timezone.utc),
                                 datetime.fromtimestamp(self.c.server_time(), tz=timezone.utc) + timedelta(hours=1))
        except ConnectorError:
            return False
        return any(d.entry == "IN" and d.comment == comment_for(client_id) for d in deals)

    # ------------------------------------------------------------ open
    def open_position(self, plan: TradePlan, spec: SymbolSpec, deviation: int, client_id: str,
                      known_tickets: set[int]) -> ExecutionReport:
        """Send a market order for ``plan``. Stops are re-anchored to the fresh price on each attempt."""
        rep = ExecutionReport(False, client_id)
        lock = self.symbol_lock(plan.symbol)
        if not lock.acquire(blocking=False):
            rep.message = "Another order for this symbol is in flight"
            return rep
        try:
            t_start = self.c.server_time()
            for attempt in range(1, self.max_attempts + 1):
                rep.attempts = attempt
                tick = self.c.tick(plan.symbol)
                if tick is None:
                    rep.message = "No price available"
                    break
                entry = tick.ask if plan.side == "BUY" else tick.bid
                sl, tp, _ = stop_levels(plan.side, entry, plan.sl_distance, plan.tp_distance, spec, tick)
                request = {"symbol": plan.symbol, "side": plan.side, "volume": plan.volume, "price": entry,
                           "sl": sl, "tp": tp, "deviation": deviation, "magic": self.magic}
                result: OrderResult | None = None
                outcome_unknown = False
                try:
                    result = self.c.market_order(plan.symbol, plan.side, plan.volume, sl, tp, deviation,
                                                 self.magic, comment_for(client_id))
                except ConnectorTimeout as exc:
                    outcome_unknown = True
                    rep.errors.append(f"attempt {attempt}: {exc}")
                except ConnectorError as exc:
                    outcome_unknown = True   # connection dropped mid-request: treat as unknown
                    rep.errors.append(f"attempt {attempt}: {exc}")
                self._record(client_id, "OPEN", attempt, result, request,
                             message="" if result else "outcome unknown - verifying")

                if result and result.success:
                    rep.success, rep.ticket = True, result.position_ticket or result.order
                    rep.price, rep.volume, rep.sl, rep.tp = result.price or entry, result.volume or plan.volume, sl, tp
                    rep.retcode, rep.message, rep.latency_ms = result.retcode, result.message, result.latency_ms
                    return rep

                uncertain = outcome_unknown or (result is not None and result.retcode in UNCERTAIN_RETCODES)
                if uncertain or (result and result.retryable):
                    # Never resend before proving the previous request did not fill.
                    found = None
                    for _ in range(3 if uncertain else 0):
                        time.sleep(self.verify_delay_s)
                        if not self.c.is_connected():
                            try:
                                self.c.connect()
                            except ConnectorError:
                                continue
                        found = self.find_fill(client_id, plan.symbol, plan.side, plan.volume, t_start, known_tickets)
                        if found:
                            break
                    if found:
                        rep.success, rep.recovered, rep.ticket = True, True, found.ticket
                        rep.price, rep.volume, rep.sl, rep.tp = found.price_open, found.volume, found.sl, found.tp
                        rep.retcode, rep.message = 0, "Fill confirmed by verification after unknown outcome"
                        self._emit("WARNING", "Order outcome was unknown; fill found on verification (no duplicate sent)",
                                   client_id=client_id, ticket=found.ticket)
                        return rep
                    if outcome_unknown and self.fill_already_closed(client_id, t_start):
                        rep.message = "Order filled and already closed; not resending"
                        rep.success = False
                        return rep
                    if outcome_unknown and not self.c.is_connected():
                        rep.message = "Connection lost; outcome unverifiable - not resending"
                        break
                    rep.retcode = result.retcode if result else RETCODE_UNKNOWN
                    rep.message = result.message if result else "Unknown outcome, verified not filled"
                    continue  # verified not filled -> safe to retry
                # non-retryable failure
                rep.retcode = result.retcode if result else RETCODE_UNKNOWN
                rep.message = result.message if result else "failed"
                if rep.retcode == RETCODE_NO_MONEY:
                    rep.message = "Insufficient margin"
                elif rep.retcode == RETCODE_MARKET_CLOSED:
                    rep.message = "Market closed"
                break
            return rep
        finally:
            lock.release()

    # ------------------------------------------------------------ close
    def is_closing(self, ticket: int) -> bool:
        ts = self._closing.get(ticket)
        return ts is not None and time.time() - ts < 30

    def pop_close_reason(self, ticket: int) -> str | None:
        return self._close_reasons.pop(ticket, None)

    def close(self, position: BrokerPosition, reason: str, deviation: int) -> OrderResult:
        ticket = position.ticket
        with self._lock:
            if self.is_closing(ticket):
                return OrderResult(False, RETCODE_NO_CHANGES, "close already in progress")
            self._closing[ticket] = time.time()
        cid = f"close-{ticket}"
        try:
            for attempt in range(1, self.max_attempts + 1):
                result = None
                try:
                    result = self.c.close_position(ticket, deviation, self.magic, f"SB:close:{reason[:10]}")
                except ConnectorError as exc:
                    self._record(cid, "CLOSE", attempt, None, {"ticket": ticket, "reason": reason}, str(exc), ticket)
                    time.sleep(self.verify_delay_s)
                    if not self._position_exists(ticket):
                        self._close_reasons[ticket] = reason
                        return OrderResult(True, 0, "Close confirmed by verification", position_ticket=ticket)
                    continue
                self._record(cid, "CLOSE", attempt, result, {"ticket": ticket, "reason": reason}, ticket=ticket)
                if result.success:
                    self._close_reasons[ticket] = reason
                    return result
                if not self._position_exists(ticket):
                    self._close_reasons.setdefault(ticket, reason)
                    return OrderResult(True, 0, "Position already closed", position_ticket=ticket)
                if not result.retryable:
                    self._emit("ERROR", f"Close failed for #{ticket}: {result.message}", retcode=result.retcode)
                    return result
            return OrderResult(False, RETCODE_UNKNOWN, "close failed after retries", position_ticket=ticket)
        finally:
            with self._lock:
                self._closing.pop(ticket, None)

    def _position_exists(self, ticket: int) -> bool:
        try:
            return any(p.ticket == ticket for p in self.c.positions())
        except ConnectorError:
            return True  # unknown -> assume it still exists (safe side)

    # ------------------------------------------------------------ modify
    def modify(self, position: BrokerPosition, sl: float, tp: float, spec: SymbolSpec, why: str) -> OrderResult:
        sl = normalize_price(sl, spec) if sl else 0.0
        tp = normalize_price(tp, spec) if tp else 0.0
        if abs(sl - position.sl) < spec.point / 2 and abs(tp - position.tp) < spec.point / 2:
            return OrderResult(False, RETCODE_NO_CHANGES, RETCODE_TEXT[RETCODE_NO_CHANGES])
        # respect freeze level: no modification when price is too close to current stops
        if spec.freeze_level:
            fz = spec.freeze_level * spec.point
            for lvl in (position.sl, position.tp):
                if lvl and abs(position.price_current - lvl) <= fz:
                    return OrderResult(False, RETCODE_NO_CHANGES, "within freeze level")
        try:
            result = self.c.modify_position(position.ticket, sl, tp)
        except ConnectorError as exc:
            result = OrderResult(False, RETCODE_UNKNOWN, str(exc))
        self._record(f"modify-{position.ticket}", "MODIFY", 1, result,
                     {"ticket": position.ticket, "sl": sl, "tp": tp, "why": why}, ticket=position.ticket)
        return result
