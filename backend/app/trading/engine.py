"""The continuous scalping engine.

Cycle (runs every ``loop_interval_ms``, immediately again after a position closes):

    connect/recover -> account + risk update -> sync positions with broker
    -> manage open positions (quick profit / time exit / break-even / trailing)
    -> per symbol: prices -> indicators -> market context -> strategy votes
       -> signal + confidence -> trade plan (SL/TP/volume) -> risk checks
       -> execute (FULL_AUTO) or queue for approval (MANUAL / SEMI_AUTO)
    -> persist equity/daily stats -> publish dashboard snapshot

All broker calls happen on the engine thread or under the engine lock, so API
commands (close all, approve, stop...) are serialised with the trading loop.
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timezone
from collections import Counter, OrderedDict
from enum import Enum

from ..analysis.market_analyzer import MarketAnalyzer
from ..config import AppConfig
from ..connectors.base import AccountState, BrokerConnector, BrokerPosition, ConnectorError, SymbolSpec
from ..core.events import ActivityLogger, EventBus
from ..core.settings import AccountMode, BotSettings, OperatingMode, apply_preset
from ..market.data_engine import MarketDataEngine
from ..signals.generator import Signal, SignalGenerator
from .execution import OrderExecutor, new_client_id
from .planner import plan_trade
from .position_manager import PositionManager
from .risk_manager import RiskManager, utc_day

log = logging.getLogger(__name__)

LIVE_CONFIRMATION_PHRASE = "ENABLE LIVE TRADING"


SYMBOL_ALIASES = {"XAUUSD": ["GOLD"], "XAGUSD": ["SILVER"], "BTCUSD": ["BITCOIN", "BTCUSDT"],
                  "US30": ["DJ30", "DOW30", "WS30"], "NAS100": ["USTEC", "NDX100"]}


def find_broker_symbol(name: str, available: list[str]) -> str | None:
    """Find the broker's name for a symbol: exact (case-insensitive), then suffix/prefix variants
    such as XAUUSDm, XAUUSD.pro, XAUUSD#, #XAUUSD, then known aliases (GOLD...)."""
    name = name.upper()
    upper = {s.upper(): s for s in available}
    if name in upper:
        return upper[name]
    candidates = [s for u, s in upper.items() if u.startswith(name) or u.endswith(name)]
    for alias in SYMBOL_ALIASES.get(name, []):
        candidates += [s for u, s in upper.items() if u == alias or u.startswith(alias)]
    return min(candidates, key=len) if candidates else None


_CATEGORIES = [
    ("TRADED", "Trade opened"), ("No strategy consensus", "No strategy agreement"),
    ("Confidence", "Confidence below minimum"), ("Spread is", "Spread too wide vs volatility (ATR)"),
    ("Spread", "Spread above limit"), ("Session", "Session not allowed"), ("Market closed", "Market closed"),
    ("Low liquidity", "Low liquidity"), ("Abnormal volatility", "Volatility spike (news filter)"),
    ("Extreme volatility", "Extreme volatility"), ("News blackout", "News blackout window"),
    ("Not enough history", "Not enough history"), ("Trading suspended", "Risk limits suspended trading"),
    ("Max simultaneous", "Max open positions reached"), ("Max positions for", "Position already open on symbol"),
    ("averaging down", "Losing position open (no averaging)"), ("Max trades per day", "Max trades per day"),
    ("margin", "Margin"), ("Bot ", "Bot not running"), ("Already traded", "Already traded this bar"),
    ("risk", "Risk per trade / daily budget"), ("DEMO mode", "DEMO mode with real account"),
]


def categorize(reason: str) -> str:
    low = reason.lower()
    for key, label in _CATEGORIES:
        if key.lower() in low:
            return label
    return reason[:60]


class BotStatus(str, Enum):
    STOPPED = "STOPPED"   # no new trades, no automatic management (broker SL/TP stay active)
    RUNNING = "RUNNING"   # full cycle
    PAUSED = "PAUSED"     # manage open positions, no new trades


class EngineError(Exception):
    pass


class TradingEngine:
    def __init__(self, connector: BrokerConnector, repo, cfg: AppConfig, bus: EventBus | None = None,
                 clock=None):
        self.c, self.repo, self.cfg = connector, repo, cfg
        self.bus = bus or EventBus()
        self.log = ActivityLogger(repo, self.bus)
        self.clock = clock or connector.server_time
        stored = repo.active_config()
        self.settings = BotSettings.model_validate(stored) if stored else BotSettings()
        if not stored:
            repo.save_config(self.settings.model_dump(mode="json"))
        if self.settings.account_mode == AccountMode.LIVE and not cfg.allow_live_trading:
            self.settings.account_mode = AccountMode.DEMO
            repo.save_config(self.settings.model_dump(mode="json"))
        self.data = MarketDataEngine(connector)
        self.analyzer = MarketAnalyzer(self.settings)
        self.signals = SignalGenerator(self.settings)
        self.executor = OrderExecutor(connector, repo, cfg.magic_number, self.log)
        self.risk = RiskManager(self.settings, repo, self.log)
        self.positions = PositionManager(connector, self.executor, repo, self.settings, self.log,
                                         self.settings.account_mode.value, clock=self.clock)
        self.status = BotStatus.STOPPED
        self.connected = False
        self.account: AccountState | None = None
        self.analysis: dict[str, dict] = {}
        self.pending: dict[str, dict] = {}
        self.last_trade_bar: dict[str, int] = {}
        self.last_close_time: dict[str, float] = {}
        self._rejection_logged: dict[str, tuple] = {}
        self._handled_signal: dict[str, tuple] = {}
        self._broker_positions: list[BrokerPosition] = []
        self._bar_cache: dict[str, tuple] = {}     # per-bar analysis + strategy votes
        self._outcomes: dict[str, OrderedDict] = {}  # symbol -> {bar_time: why no trade / TRADED}
        self._settings_version = 0
        self._specs: dict[str, SymbolSpec] = {}
        self._lock = threading.RLock()
        self._thread: threading.Thread | None = None
        self._shutdown = threading.Event()
        self._wake = threading.Event()
        self._next_connect_attempt = 0.0
        self._backoff = 1.0
        self._last_equity_snapshot = 0.0
        self._last_error_log = 0.0
        self._stats_cache: tuple[float, dict] = (0.0, {})
        self.cycle_count = 0
        self.last_cycle_ms = 0.0
        self.started_at: float | None = None
        self.last_error = ""
        self._restore_status()

    # ================================================================ lifecycle
    def _restore_status(self) -> None:
        prev = self.repo.kv_get("bot_status", BotStatus.STOPPED.value)
        if prev in (BotStatus.RUNNING.value, BotStatus.PAUSED.value) and self.cfg.resume_after_restart:
            self.status = BotStatus(prev)
            self.log.warning("engine", f"Restored bot status {prev} after restart")

    def _set_status(self, status: BotStatus) -> None:
        self.status = status
        self.repo.kv_set("bot_status", status.value)

    def start_thread(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._shutdown.clear()
        self._thread = threading.Thread(target=self._run, name="trading-engine", daemon=True)
        self._thread.start()

    def shutdown(self) -> None:
        self._shutdown.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout=10)

    def _run(self) -> None:
        self.log.info("engine", "Trading engine thread started", broker=self.c.name)
        while not self._shutdown.is_set():
            t0 = time.monotonic()
            try:
                self.cycle()
            except Exception as exc:  # noqa: BLE001 - the loop must survive anything
                self.last_error = str(exc)
                if time.time() - self._last_error_log > 30:
                    self._last_error_log = time.time()
                    log.exception("engine cycle failed")
                    self.log.error("engine", f"Cycle error: {exc}")
            elapsed = time.monotonic() - t0
            interval = self.settings.trading.loop_interval_ms / 1000
            self._wake.wait(max(0.02, interval - elapsed))
            self._wake.clear()
        self.log.info("engine", "Trading engine thread stopped")

    def wake(self) -> None:
        self._wake.set()

    # ================================================================ connection
    def _ensure_connection(self) -> bool:
        try:
            ok = self.c.is_connected()
        except Exception:  # noqa: BLE001
            ok = False
        if ok:
            if not self.connected:
                self._on_connected()
            return True
        if self.connected:
            self.connected = False
            self.log.warning("connection", "Broker connection lost; trading halted until reconnection")
        now = time.monotonic()
        if now < self._next_connect_attempt:
            return False
        try:
            ok = self.c.connect()
        except Exception as exc:  # noqa: BLE001
            ok = False
            self.last_error = str(exc)
        if ok:
            self._backoff = 1.0
            self._on_connected()
            return True
        self._next_connect_attempt = now + self._backoff
        self._backoff = min(self._backoff * 2, 30.0)
        return False

    def _on_connected(self) -> None:
        self.connected = True
        acc = self.c.account()
        self.log.info("connection", f"Connected to {self.c.name} ({acc.server if acc else '?'}), "
                                    f"account {acc.login if acc else '?'} {'DEMO' if acc and acc.is_demo else 'REAL'}")
        self._resolve_symbols()
        self._reconcile_pending()

    def _resolve_symbols(self) -> None:
        """Map configured names to the broker's names (e.g. XAUUSD -> XAUUSDm / XAUUSD.pro / GOLD)."""
        try:
            available = self.c.available_symbols()
        except Exception:  # noqa: BLE001
            available = []
        resolved, changed = [], False
        for sym in self.settings.trading.symbols:
            if self.data.spec(sym, max_age_s=0) is not None:
                resolved.append(sym)
                continue
            match = find_broker_symbol(sym, available)
            if match and self.data.spec(match, max_age_s=0) is not None:
                self.log.warning("connection", f"Symbol {sym} is called {match} on this broker - using {match}")
                resolved.append(match)
                changed = True
            else:
                hint = ", ".join(sorted(s for s in available if sym[:3] in s.upper())[:8])
                self.log.warning("connection", f"Symbol {sym} not available on this broker"
                                               + (f" (similar: {hint})" if hint else ""))
                resolved.append(sym)
        if changed:
            s = self.settings.model_copy(deep=True)
            s.trading.symbols = list(dict.fromkeys(resolved))
            self._apply_settings(s)

    def _reconcile_pending(self) -> None:
        """Resolve trades left PENDING by a crash/disconnect during order submission."""
        pending = self.repo.pending_trades()
        if not pending:
            return
        try:
            positions = self.c.positions(self.cfg.magic_number)
        except ConnectorError:
            return
        by_comment = {p.comment: p for p in positions}
        for t in pending:
            if f"SB:{t['client_order_id']}" in by_comment:
                continue  # sync() adopts it
            created = t.get("open_time") or None
            if self.executor.fill_already_closed(t["client_order_id"], time.time() - 7 * 86400):
                self.repo.update_trade(t["client_order_id"], status="CLOSED", close_reason="RECOVERED_CLOSED")
            else:
                self.repo.update_trade(t["client_order_id"], status="FAILED",
                                       meta={**t.get("meta", {}), "error": "not filled (verified after restart)",
                                             "created": created})
            self.log.warning("recovery", f"Resolved pending order {t['client_order_id']} after reconnect")

    # ================================================================ main cycle
    def cycle(self) -> None:
        with self._lock:
            t0 = time.perf_counter()
            self.cycle_count += 1
            if not self._ensure_connection():
                self._publish()
                return
            now = self.clock()
            try:
                self.account = self.c.account()
                if self.account is None:
                    raise ConnectorError("account info unavailable")
                self.risk.update(self.account, now)
                positions = self.c.positions(self.cfg.magic_number)
                self._sync(positions, now)
                symbols = set(self.settings.trading.symbols) | {p.symbol for p in positions}
                self._specs = {s: sp for s in symbols if (sp := self.data.spec(s))}
                automatic = self.status != BotStatus.STOPPED and self.settings.operating_mode != OperatingMode.MANUAL
                actions = self.positions.manage(positions, self._specs, now, automatic)
                if any(a["action"] == "close" and a["success"] for a in actions):
                    positions = self.c.positions(self.cfg.magic_number)
                    self._sync(positions, now)   # free the slot right away
                self._broker_positions = positions
                self._expire_pending(now)
                for sym in self.settings.trading.symbols:
                    self._analyze_symbol(sym, now)
                self._persist_periodic(now)
            except ConnectorError as exc:
                self.last_error = str(exc)
                self.log.warning("connection", f"Broker error: {exc}")
                self.connected = False
            self.last_cycle_ms = (time.perf_counter() - t0) * 1000
            self._publish()

    def _sync(self, positions: list[BrokerPosition], now: float) -> None:
        for rec in self.positions.sync(positions, now):
            self._on_closed(rec)

    def _on_closed(self, rec: dict) -> None:
        self.risk.record_close(rec["net_profit"])
        self.last_close_time[rec["symbol"]] = self.clock()
        self._stats_cache = (0.0, {})
        self._update_daily()
        result = "WIN" if rec["net_profit"] > 0 else "LOSS"
        self.log.info("trade", f"Closed {rec['side']} {rec['volume']} {rec['symbol']} @ {rec['exit_price']} "
                               f"net {rec['net_profit']:+.2f} ({rec['close_reason']}) {result}",
                      ticket=rec["ticket"], net=rec["net_profit"], reason=rec["close_reason"])
        self.bus.publish("trade_closed", rec)
        self.wake()  # immediately look for the next opportunity

    # ================================================================ analysis & entries
    def _analyze_symbol(self, sym: str, now: float) -> None:
        spec = self._specs.get(sym)
        tf = self.settings.trading.timeframe
        if not spec:
            self.analysis[sym] = {"symbol": sym, "error": "Symbol not available"}
            return
        tick = self.data.tick(sym)
        if tick is None:
            self.analysis[sym] = {"symbol": sym, "error": "No quotes"}
            return
        df = self.data.closed_bars(sym, tf, self.settings.trading.analysis_bars, now)
        if df.empty:
            self.analysis[sym] = {"symbol": sym, "error": "No history"}
            return
        bar_time = int(df["time"].iloc[-1])
        cached = self._bar_cache.get(sym)
        if cached is None or cached[0] != (bar_time, tf, self._settings_version):
            base = self.analyzer.analyze_bars(sym, tf, df, spec, now)
            votes = self.signals.compute_votes(df, base)
            cached = ((bar_time, tf, self._settings_version), base, votes)
            self._bar_cache[sym] = cached
        _, base, votes = cached
        ctx = self.analyzer.update_live(base, df, tick, spec, now, self.c.is_market_open(sym))
        ev = self.signals.combine(sym, ctx, votes, bar_time)
        self.analysis[sym] = {
            "symbol": sym, "timeframe": tf, "bid": tick.bid, "ask": tick.ask, "spread_points": tick.spread_points,
            "digits": spec.digits, "context": ctx.to_dict(), "evaluation": ev.to_dict(), "updated": now,
            "indicators": {k: (None if df[k].isna().iloc[-1] else round(float(df[k].iloc[-1]), 6))
                           for k in ("ema_fast", "ema_slow", "ema_trend", "rsi", "macd", "macd_signal",
                                     "macd_hist", "bb_upper", "bb_mid", "bb_lower", "atr", "adx", "vwap")},
        }
        sig = ev.signal
        if sig is None:
            self._note(sym, bar_time, ev.rejected_reason or "No strategy consensus")
            return
        if self.status != BotStatus.RUNNING:
            self._note(sym, bar_time, f"Bot {self.status.value}")
            return
        key = (sig.bar_time, sig.direction)
        if self._handled_signal.get(sym) == key:
            return
        if not self.settings.trading.allow_reentry_same_bar and self.last_trade_bar.get(sym) == sig.bar_time:
            self._note(sym, bar_time, "Already traded this bar")
            return
        cooldown = self.settings.trading.cooldown_after_close_s
        if cooldown and now - self.last_close_time.get(sym, 0) < cooldown:
            return
        if any(p["signal"]["symbol"] == sym for p in self.pending.values()):
            return
        reasons, plan = self._pre_trade(sig, spec, tick)
        if reasons:
            self._note(sym, bar_time, reasons[0])
            if self._rejection_logged.get(sym) != (key, reasons[0]):
                self._rejection_logged[sym] = (key, reasons[0])
                self.repo.save_signal(sig.to_dict(), "REJECTED", "; ".join(reasons))
                self.log.info("signal", f"{sig.direction} {sym} conf {sig.confidence:.0f} rejected: {reasons[0]}")
            return
        self._handled_signal[sym] = key
        self._note(sym, bar_time, "TRADED", final=True)
        if self.settings.operating_mode == OperatingMode.FULL_AUTO:
            self._execute(sig, plan, spec)
        else:
            self.pending[sig.id] = {"signal": sig.to_dict(), "plan": plan.to_dict(), "created": time.time(),
                                    "expires": time.time() + self.settings.trading.approval_timeout_s}
            self.repo.save_signal(sig.to_dict(), "PENDING_APPROVAL")
            self.log.info("signal", f"Approval required: {sig.direction} {sym} conf {sig.confidence:.0f} "
                                    f"({sig.strategy_label})", signal_id=sig.id)
            self.bus.publish("approval_required", self.pending[sig.id])

    def _note(self, sym: str, bar_time: int, reason: str, final: bool = False) -> None:
        """Remember why the latest evaluation of this bar did not trade (for the dashboard)."""
        hist = self._outcomes.setdefault(sym, OrderedDict())
        if hist.get(bar_time) == "TRADED" and not final:
            return
        hist[bar_time] = reason
        hist.move_to_end(bar_time)
        while len(hist) > 500:
            hist.popitem(last=False)

    def diagnostics(self, bars: int = 120) -> dict:
        """Share of the last ``bars`` closed bars per outcome, grouped by cause."""
        out = {}
        for sym, hist in self._outcomes.items():
            recent = list(hist.values())[-bars:]
            counts = Counter(categorize(r) for r in recent)
            total = len(recent) or 1
            out[sym] = {"bars": len(recent), "traded": counts.get("Trade opened", 0),
                        "reasons": [{"reason": k, "count": v, "pct": round(v / total * 100, 1)}
                                    for k, v in counts.most_common()],
                        "last": recent[-1] if recent else ""}
        return out

    def _pre_trade(self, sig: Signal, spec: SymbolSpec, tick):
        acc = self.account
        if acc is None:
            return ["No account information"], None
        if self.settings.account_mode == AccountMode.DEMO and not acc.is_demo:
            return ["Bot is in DEMO mode but the connected account is REAL"], None
        if self.settings.account_mode == AccountMode.LIVE and not self.cfg.allow_live_trading:
            return ["LIVE trading disabled by server configuration"], None
        plan = plan_trade(self.settings, spec, tick, sig.direction, acc.balance, float(sig.context.get("atr") or 0))
        if not plan.valid:
            return [plan.reject_reason], plan
        try:
            margin = self.c.calc_margin(sig.symbol, sig.direction, plan.volume, plan.entry)
        except ConnectorError:
            margin = None
        return self.risk.check_entry(plan, spec, acc, tick, self._broker_positions, margin), plan

    def _execute(self, sig: Signal, plan, spec: SymbolSpec) -> dict:
        cid = new_client_id()
        self.repo.create_trade(
            client_order_id=cid, symbol=sig.symbol, side=sig.direction, volume=plan.volume, sl=plan.sl, tp=plan.tp,
            initial_sl=plan.sl, initial_tp=plan.tp, strategy=sig.strategy_label, confidence=sig.confidence,
            signal_id=sig.id, status="PENDING", account_mode=self.settings.account_mode.value,
            magic=self.cfg.magic_number,
            meta={"reasons": sig.reasons, "regime": sig.regime, "plan_notes": plan.notes,
                  "risk_amount": plan.risk_amount, "reward_risk": plan.reward_risk})
        t0 = time.perf_counter()
        rep = self.executor.open_position(plan, spec, self.settings.trading.deviation_points, cid,
                                          self.positions.known_tickets)
        exec_ms = (time.perf_counter() - t0) * 1000
        if rep.success:
            trade = self.repo.update_trade(
                cid, status="OPEN", ticket=rep.ticket, entry_price=rep.price, volume=rep.volume, sl=rep.sl,
                tp=rep.tp, initial_sl=rep.sl, initial_tp=rep.tp,
                open_time=datetime.fromtimestamp(self.clock(), tz=timezone.utc),
                execution_ms=round(exec_ms, 1))
            self.positions.known[rep.ticket] = trade
            self.risk.record_open()
            self.last_trade_bar[sig.symbol] = sig.bar_time
            self.repo.save_signal(sig.to_dict(), "EXECUTED", f"ticket {rep.ticket}")
            self.log.info("trade", f"Opened {sig.direction} {rep.volume} {sig.symbol} @ {rep.price} SL {rep.sl} "
                                   f"TP {rep.tp or '-'} | {sig.strategy_label} conf {sig.confidence:.0f}"
                                   + (" (recovered after timeout)" if rep.recovered else ""),
                          ticket=rep.ticket, client_id=cid, exec_ms=round(exec_ms, 1))
            self.bus.publish("trade_opened", trade)
            self._stats_cache = (0.0, {})
            return {"success": True, "ticket": rep.ticket, "trade": trade}
        self.repo.update_trade(cid, status="FAILED", meta={"error": rep.message, "retcode": rep.retcode,
                                                           "attempts": rep.attempts, "errors": rep.errors})
        self.repo.save_signal(sig.to_dict(), "FAILED", rep.message)
        self.log.error("execution", f"Order {sig.direction} {sig.symbol} failed: {rep.message} "
                                    f"(retcode {rep.retcode}, {rep.attempts} attempts)", client_id=cid)
        return {"success": False, "message": rep.message}

    def _expire_pending(self, now: float) -> None:
        for sid, item in list(self.pending.items()):
            if time.time() > item["expires"]:
                self.pending.pop(sid)
                self.repo.save_signal(item["signal"], "EXPIRED", "approval timeout")
                self.log.info("signal", f"Signal {sid} expired without approval")

    # ================================================================ persistence
    def _persist_periodic(self, now: float) -> None:
        if self.account and time.time() - self._last_equity_snapshot >= 30:
            self._last_equity_snapshot = time.time()
            a = self.account
            self.repo.add_equity_snapshot(balance=a.balance, equity=a.equity, margin=a.margin,
                                          free_margin=a.free_margin, open_positions=len(self._broker_positions))
            self._update_daily()

    def _day_start(self) -> datetime:
        day = self.risk.state.day or utc_day(self.clock())
        return datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=timezone.utc)

    def today_stats(self) -> dict:
        ts, cached = self._stats_cache
        if cached and time.time() - ts < 10:
            return cached
        stats = self.repo.trade_stats(self._day_start())
        self._stats_cache = (time.time(), stats)
        return stats

    def _update_daily(self) -> None:
        st = self.risk.state
        if not st.day:
            return
        s = self.today_stats()
        self.repo.upsert_daily(st.day, trades=s["total_trades"], wins=s["winning_trades"],
                               losses=s["losing_trades"], gross_profit=s["gross_profit"], gross_loss=s["gross_loss"],
                               commissions=s["commissions"], net_profit=s["net_profit"],
                               start_balance=st.day_start_balance, start_equity=st.day_start_equity,
                               peak_equity=st.peak_equity, max_drawdown_pct=round(self.risk.drawdown_pct, 3))

    # ================================================================ snapshot
    def snapshot(self) -> dict:
        acc = self.account
        stats = self.today_stats()
        return {
            "ts": time.time(), "status": self.status.value, "operating_mode": self.settings.operating_mode.value,
            "account_mode": self.settings.account_mode.value, "broker": self.c.name, "connected": self.connected,
            "live_allowed": self.cfg.allow_live_trading, "account": acc.to_dict() if acc else None,
            "risk": self.risk.metrics(), "today": stats,
            "positions": sorted(self.positions.views.values(), key=lambda v: -v["open_time"]),
            "analysis": self.analysis, "pending": list(self.pending.values()),
            "engine": {"cycles": self.cycle_count, "last_cycle_ms": round(self.last_cycle_ms, 1),
                       "last_error": self.last_error, "started_at": self.started_at,
                       "symbols": self.settings.trading.symbols, "timeframe": self.settings.trading.timeframe},
            "warnings": self.settings.warnings(),
            "diagnostics": self.diagnostics(),
        }

    def _publish(self) -> None:
        if self.bus.subscriber_count:
            self.bus.publish("snapshot", self.snapshot())

    # ================================================================ commands (API)
    def start(self) -> dict:
        with self._lock:
            if not self._ensure_connection():
                raise EngineError("Cannot start: broker not connected")
            acc = self.c.account()
            if self.settings.account_mode == AccountMode.DEMO and acc and not acc.is_demo:
                raise EngineError("Connected account is REAL while the bot is in DEMO mode. "
                                  "Connect a demo account or enable LIVE mode explicitly.")
            if self.settings.account_mode == AccountMode.LIVE and not self.cfg.allow_live_trading:
                raise EngineError("LIVE trading is disabled by server configuration")
            self._set_status(BotStatus.RUNNING)
            self.started_at = time.time()
            msg = "Bot STARTED" + (" (trading suspended by risk limits - reset to trade)" if self.risk.state.suspended else "")
            self.log.info("control", f"{msg} - mode {self.settings.operating_mode.value}, "
                                     f"{self.settings.account_mode.value}")
            self.wake()
            return {"status": self.status.value}

    def pause(self) -> dict:
        with self._lock:
            self._set_status(BotStatus.PAUSED)
            self.log.info("control", "Bot PAUSED - open positions still managed, no new trades")
            return {"status": self.status.value}

    def stop(self) -> dict:
        with self._lock:
            self._set_status(BotStatus.STOPPED)
            for sid, item in list(self.pending.items()):
                self.repo.save_signal(item["signal"], "DECLINED", "bot stopped")
            self.pending.clear()
            self.log.info("control", "Bot STOPPED - no new trades (broker-side SL/TP remain active)")
            return {"status": self.status.value}

    def close_all(self, reason: str = "CLOSE_ALL") -> dict:
        with self._lock:
            self.log.warning("control", f"Closing all bot positions ({reason})")
            results = self.positions.close_all(reason, self.cfg.magic_number)
            try:
                positions = self.c.positions(self.cfg.magic_number)
                self._sync(positions, self.clock())
                self._broker_positions = positions
            except ConnectorError:
                pass
            return {"results": results, "remaining": len(self._broker_positions)}

    def emergency_stop(self) -> dict:
        with self._lock:
            self.stop()
            res = self.close_all("EMERGENCY")
            self.log.warning("control", "EMERGENCY STOP executed")
            return {"status": self.status.value, **res}

    def close_position(self, ticket: int) -> dict:
        with self._lock:
            res = self.positions.close_ticket(ticket, "MANUAL")
            try:
                self._sync(self.c.positions(self.cfg.magic_number), self.clock())
            except ConnectorError:
                pass
            return res

    def approve(self, signal_id: str) -> dict:
        with self._lock:
            item = self.pending.pop(signal_id, None)
            if not item:
                raise EngineError("Signal not found or expired")
            if self.status == BotStatus.STOPPED:
                raise EngineError("Bot is stopped")
            sig = Signal(**item["signal"])
            spec = self.data.spec(sig.symbol, max_age_s=0)
            tick = self.data.tick(sig.symbol)
            if not spec or not tick:
                raise EngineError("Symbol unavailable")
            self._broker_positions = self.c.positions(self.cfg.magic_number)
            reasons, plan = self._pre_trade(sig, spec, tick)
            if reasons:
                self.repo.save_signal(item["signal"], "REJECTED", "; ".join(reasons))
                raise EngineError("Risk check failed: " + "; ".join(reasons))
            self.log.info("control", f"Signal {signal_id} approved by user")
            return self._execute(sig, plan, spec)

    def reject(self, signal_id: str) -> dict:
        with self._lock:
            item = self.pending.pop(signal_id, None)
            if not item:
                raise EngineError("Signal not found or expired")
            self.repo.save_signal(item["signal"], "DECLINED", "declined by user")
            self.log.info("control", f"Signal {signal_id} declined by user")
            return {"declined": signal_id}

    def reset_risk(self) -> dict:
        with self._lock:
            self.risk.resume(self.c.account() if self.connected else None)
            return self.risk.metrics()

    def set_operating_mode(self, mode: OperatingMode) -> dict:
        with self._lock:
            s = self.settings.model_copy(deep=True)
            s.operating_mode = mode
            self._apply_settings(s)
            self.log.info("control", f"Operating mode set to {mode.value}")
            return {"operating_mode": mode.value}

    def set_account_mode(self, mode: AccountMode, confirmation: str = "") -> dict:
        with self._lock:
            if mode == AccountMode.LIVE:
                if not self.cfg.allow_live_trading:
                    raise EngineError("LIVE trading is disabled. Set SCALPBOT_ALLOW_LIVE_TRADING=true on the server.")
                if self.status != BotStatus.STOPPED:
                    raise EngineError("Stop the bot before switching to LIVE")
                if confirmation.strip().upper() != LIVE_CONFIRMATION_PHRASE:
                    raise EngineError(f"Type '{LIVE_CONFIRMATION_PHRASE}' to confirm live trading")
                if self.repo.backtest_count() == 0:
                    raise EngineError("Run at least one backtest before enabling LIVE trading")
            s = self.settings.model_copy(deep=True)
            s.account_mode = mode
            self._apply_settings(s)
            self.positions.account_mode = mode.value
            self.log.warning("control", f"Account mode set to {mode.value}")
            return {"account_mode": mode.value}

    def apply_preset(self, name: str) -> dict:
        with self._lock:
            try:
                new = apply_preset(self.settings, name)
            except ValueError as exc:
                raise EngineError(str(exc)) from exc
            self._apply_settings(new)
            self.log.info("config", f"Trading profile '{name}' applied")
            return self.settings.model_dump(mode="json")

    def update_settings(self, new: BotSettings) -> dict:
        with self._lock:
            new = new.model_copy(deep=True)
            new.account_mode = self.settings.account_mode  # changed only through set_account_mode
            self._apply_settings(new)
            self.log.info("config", "Settings updated")
            return self.settings.model_dump(mode="json")

    def _apply_settings(self, s: BotSettings) -> None:
        self.settings = s
        self.analyzer.settings = s
        self.signals = SignalGenerator(s)
        self.risk.settings = s
        self.positions.settings = s
        self._settings_version += 1
        self.repo.save_config(s.model_dump(mode="json"))
        self.wake()
