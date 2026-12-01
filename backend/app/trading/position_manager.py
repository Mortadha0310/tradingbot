"""Position manager: synchronises bot state with the broker and manages open trades
(quick net-profit closing, time exit, break-even, trailing stop)."""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

from ..connectors.base import BrokerConnector, BrokerPosition, ConnectorError, SymbolSpec
from ..core.settings import BotSettings
from . import rules
from .execution import COMMENT_PREFIX, OrderExecutor

MAX_HISTORY_WAIT_CYCLES = 15


class PositionManager:
    def __init__(self, connector: BrokerConnector, executor: OrderExecutor, repo, settings: BotSettings,
                 log=None, account_mode: str = "DEMO", clock=None):
        self.c, self.ex, self.repo, self.settings, self.log = connector, executor, repo, settings, log
        self.clock = clock or connector.server_time
        self.account_mode = account_mode
        self.known: dict[int, dict] = {}
        self.views: dict[int, dict] = {}
        self._missing_cycles: dict[int, int] = {}
        self._last_seen: dict[int, BrokerPosition] = {}
        self.reload()

    def _emit(self, level: str, msg: str, **data) -> None:
        if self.log:
            self.log(level, "positions", msg, **data)

    def reload(self) -> None:
        """Restore open trade information from the database (after a restart)."""
        self.known = {t["ticket"]: t for t in self.repo.open_trades() if t["ticket"]}

    @property
    def known_tickets(self) -> set[int]:
        return set(self.known)

    # ------------------------------------------------------------ synchronisation
    def sync(self, positions: list[BrokerPosition], now: float) -> list[dict]:
        """Reconcile broker positions with the trade journal. Returns trades closed since last sync."""
        live = {p.ticket: p for p in positions}
        for ticket, p in live.items():
            self._last_seen[ticket] = p
            self._missing_cycles.pop(ticket, None)
            if ticket not in self.known:
                self._adopt(p)
            else:
                t = self.known[ticket]
                if abs((t.get("sl") or 0) - p.sl) > 1e-12 or abs((t.get("tp") or 0) - p.tp) > 1e-12:
                    self.known[ticket] = self.repo.update_trade(t["client_order_id"], sl=p.sl, tp=p.tp) or t

        closed = []
        for ticket in [t for t in self.known if t not in live]:
            rec = self._finalize_closed(ticket, now)
            if rec:
                closed.append(rec)
        for ticket in list(self.views):
            if ticket not in live:
                self.views.pop(ticket, None)
        return closed

    def _adopt(self, p: BrokerPosition) -> None:
        cid = p.comment[len(COMMENT_PREFIX):] if p.comment.startswith(COMMENT_PREFIX) else None
        trade = self.repo.trade_by_client_id(cid) if cid else None
        if trade is None:
            trade = self.repo.trade_by_ticket(p.ticket)
        fields = dict(ticket=p.ticket, status="OPEN", entry_price=p.price_open, sl=p.sl, tp=p.tp,
                      open_time=datetime.fromtimestamp(p.time, tz=timezone.utc), volume=p.volume)
        if trade:
            if trade["status"] != "OPEN":
                self._emit("WARNING", f"Recovered position #{p.ticket} ({p.symbol}) from broker",
                           client_id=trade["client_order_id"])
            self.known[p.ticket] = self.repo.update_trade(trade["client_order_id"], **fields)
        else:
            cid = cid or f"ext-{p.ticket}"
            self.known[p.ticket] = self.repo.create_trade(
                client_order_id=cid, symbol=p.symbol, side=p.side, initial_sl=p.sl, initial_tp=p.tp,
                strategy="recovered", magic=p.magic, account_mode=self.account_mode, meta={"adopted": True}, **fields)
            self._emit("WARNING", f"Adopted unknown bot position #{p.ticket} {p.side} {p.symbol}")

    def _finalize_closed(self, ticket: int, now: float) -> dict | None:
        t = self.known[ticket]
        try:
            ref = datetime.fromtimestamp(self.clock(), tz=timezone.utc)
            deals = self.c.deals(ref - timedelta(days=7), ref + timedelta(days=1), position_id=ticket)
        except ConnectorError:
            return None
        out = [d for d in deals if d.entry == "OUT"]
        cycles = self._missing_cycles.get(ticket, 0) + 1
        self._missing_cycles[ticket] = cycles
        if not out and cycles < MAX_HISTORY_WAIT_CYCLES:
            return None  # history not yet propagated - wait
        reason = self.ex.pop_close_reason(ticket)
        if out:
            vol = sum(d.volume for d in out) or 1
            exit_price = sum(d.price * d.volume for d in out) / vol
            profit = sum(d.profit for d in out)
            swap = sum(d.swap for d in deals)
            commission = sum(d.commission + d.fee for d in deals)
            close_time = datetime.fromtimestamp(max(d.time for d in out), tz=timezone.utc)
            if not reason:
                reason = {"SL": "STOP_LOSS", "TP": "TAKE_PROFIT", "STOP_OUT": "STOP_OUT"}.get(out[-1].reason, "EXTERNAL")
            if reason == "STOP_LOSS" and t.get("initial_sl") and abs(out[-1].price - t["initial_sl"]) > 1e-9 \
                    and ((t["side"] == "BUY" and out[-1].price >= t["entry_price"]) or
                         (t["side"] == "SELL" and out[-1].price <= t["entry_price"])):
                reason = "TRAILING_STOP"
        else:
            last = self._last_seen.get(ticket)
            exit_price = last.price_current if last else t.get("entry_price")
            profit = last.profit if last else 0.0
            swap = last.swap if last else 0.0
            commission = 2 * (last.commission if last else 0.0)
            close_time = datetime.fromtimestamp(now, tz=timezone.utc)
            reason = reason or "UNKNOWN"
        net = profit + swap + commission
        rec = self.repo.update_trade(t["client_order_id"], status="CLOSED", exit_price=exit_price,
                                     close_time=close_time, profit=round(profit, 2), swap=round(swap, 2),
                                     commission=round(commission, 2), net_profit=round(net, 2), close_reason=reason)
        self.known.pop(ticket, None)
        self._missing_cycles.pop(ticket, None)
        self._last_seen.pop(ticket, None)
        return rec

    # ------------------------------------------------------------ management
    def net_profit(self, p: BrokerPosition) -> tuple[float, float]:
        try:
            entry_comm = self.c.position_entry_commission(p)
        except ConnectorError:
            entry_comm = p.commission
        return rules.net_profit(p.profit, p.swap, entry_comm, self.settings.exits.include_exit_commission), entry_comm

    def manage(self, positions: list[BrokerPosition], specs: dict[str, SymbolSpec], now: float,
               automatic: bool) -> list[dict]:
        """Apply exit rules. Returns list of actions performed."""
        x = self.settings.exits
        actions = []
        for p in positions:
            spec = specs.get(p.symbol)
            trade = self.known.get(p.ticket, {})
            net, entry_comm = self.net_profit(p)
            status = "CLOSING" if self.ex.is_closing(p.ticket) else "OPEN"
            if trade.get("initial_sl") and p.sl and abs(p.sl - trade["initial_sl"]) > 1e-9:
                status = "PROTECTED" if status == "OPEN" else status
            self.views[p.ticket] = {
                "ticket": p.ticket, "symbol": p.symbol, "side": p.side, "volume": p.volume,
                "entry_price": p.price_open, "current_price": p.price_current, "sl": p.sl, "tp": p.tp,
                "profit": round(p.profit, 2), "swap": round(p.swap, 2), "commission": round(entry_comm, 2),
                "net_profit": round(net, 2), "open_time": p.time, "duration_s": max(0.0, now - p.time),
                "strategy": trade.get("strategy", "-"), "confidence": trade.get("confidence", 0),
                "client_order_id": trade.get("client_order_id"), "status": status,
                "quick_target": x.quick_profit_min_net if x.quick_profit_enabled else None,
            }
            if not automatic or not spec or self.ex.is_closing(p.ticket):
                continue
            dev = self.settings.trading.deviation_points
            if x.quick_profit_enabled and rules.quick_profit_reached(net, x.quick_profit_min_net, x.quick_profit_buffer):
                res = self.ex.close(p, "QUICK_PROFIT", dev)
                actions.append({"ticket": p.ticket, "action": "close", "reason": "QUICK_PROFIT", "net": net,
                                "success": res.success, "message": res.message})
                continue
            if x.time_exit_enabled and rules.time_exit_due(p.time, now, x.max_trade_duration_min):
                res = self.ex.close(p, "TIME_EXIT", dev)
                actions.append({"ticket": p.ticket, "action": "close", "reason": "TIME_EXIT", "net": net,
                                "success": res.success, "message": res.message})
                continue
            new_sl, why = None, ""
            pt = spec.point
            if x.breakeven_enabled:
                be = rules.breakeven_sl(p.side, p.price_open, p.price_current, p.sl,
                                        x.breakeven_trigger_points * pt, x.breakeven_offset_points * pt)
                if be is not None:
                    new_sl, why = be, "BREAKEVEN"
            if x.trailing_enabled:
                tr = rules.trailing_sl(p.side, p.price_open, p.price_current, new_sl or p.sl,
                                       x.trailing_start_points * pt, x.trailing_distance_points * pt,
                                       x.trailing_step_points * pt)
                if tr is not None:
                    new_sl, why = tr, "TRAILING"
            if new_sl is not None:
                min_d = (max(spec.stops_level, spec.freeze_level) + 1) * pt
                # keep the new SL at a legal distance from the current price
                if p.side == "BUY":
                    new_sl = min(new_sl, p.price_current - min_d)
                    if p.sl and new_sl <= p.sl:
                        continue
                else:
                    new_sl = max(new_sl, p.price_current + min_d)
                    if p.sl and new_sl >= p.sl:
                        continue
                res = self.ex.modify(p, new_sl, p.tp, spec, why)
                if res.success:
                    actions.append({"ticket": p.ticket, "action": "modify", "reason": why, "sl": new_sl})
                    self._emit("INFO", f"{why}: SL of #{p.ticket} moved to {new_sl:.{spec.digits}f}")
        return actions

    def close_ticket(self, ticket: int, reason: str) -> dict:
        try:
            pos = next((p for p in self.c.positions() if p.ticket == ticket), None)
        except ConnectorError as exc:
            return {"ticket": ticket, "success": False, "message": str(exc)}
        if not pos:
            return {"ticket": ticket, "success": False, "message": "position not found"}
        res = self.ex.close(pos, reason, self.settings.trading.deviation_points)
        return {"ticket": ticket, "success": res.success, "message": res.message}

    def close_all(self, reason: str, magic: int | None) -> list[dict]:
        out = []
        for _ in range(3):  # re-scan: new fills or failed closes
            try:
                positions = self.c.positions(magic)
            except ConnectorError as exc:
                out.append({"success": False, "message": str(exc)})
                time.sleep(0.5)
                continue
            if not positions:
                break
            for p in positions:
                res = self.ex.close(p, reason, self.settings.trading.deviation_points)
                out.append({"ticket": p.ticket, "symbol": p.symbol, "success": res.success, "message": res.message})
        return out
