"""Risk management: hard limits checked before every trade and continuously while running.

Design rules (enforced structurally, not configurable):
* no martingale - volume never depends on previous losses
* volume is capped by ``max_lot`` and by max risk per trade
* no averaging down - no new position on a symbol that has a losing position
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone

from ..connectors.base import AccountState, BrokerPosition, SymbolSpec, Tick
from ..core.settings import BotSettings
from .planner import TradePlan

AUTO_CLEARING = {"DAILY_LOSS", "MAX_TRADES"}   # lifted automatically at the next trading day


@dataclass
class RiskState:
    day: str = ""
    day_start_balance: float = 0.0
    day_start_equity: float = 0.0
    peak_equity: float = 0.0
    trades_today: int = 0
    wins_today: int = 0
    losses_today: int = 0
    realized_today: float = 0.0
    consecutive_losses: int = 0
    suspended: bool = False
    suspend_kind: str = ""
    suspend_reason: str = ""
    suspended_at: float = 0.0


def utc_day(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")


class RiskManager:
    KV_KEY = "risk_state"

    def __init__(self, settings: BotSettings, repo, log=None):
        self.settings, self.repo, self.log = settings, repo, log
        raw = repo.kv_get(self.KV_KEY) if repo else None
        self.state = RiskState(**raw) if raw else RiskState()
        self.daily_pnl = 0.0
        self.drawdown_pct = 0.0

    def _save(self) -> None:
        if self.repo:
            self.repo.kv_set(self.KV_KEY, asdict(self.state))

    def _emit(self, level: str, msg: str, **data) -> None:
        if self.log:
            self.log(level, "risk", msg, **data)

    # ------------------------------------------------------------ lifecycle
    def roll_day(self, now: float, account: AccountState) -> bool:
        day = utc_day(now)
        if self.state.day == day:
            return False
        st = self.state
        st.day, st.day_start_balance, st.day_start_equity = day, account.balance, account.equity
        st.trades_today = st.wins_today = st.losses_today = 0
        st.realized_today = 0.0
        if st.peak_equity <= 0:
            st.peak_equity = account.equity
        if st.suspended and st.suspend_kind in AUTO_CLEARING:
            self._emit("INFO", f"New trading day {day}: daily suspension lifted")
            st.suspended, st.suspend_kind, st.suspend_reason = False, "", ""
        self._save()
        return True

    def suspend(self, kind: str, reason: str) -> None:
        if self.state.suspended:
            return
        self.state.suspended, self.state.suspend_kind, self.state.suspend_reason = True, kind, reason
        self.state.suspended_at = datetime.now(timezone.utc).timestamp()
        self._save()
        self._emit("WARNING", f"Trading suspended: {reason}", kind=kind)

    def resume(self, account: AccountState | None = None) -> None:
        st = self.state
        st.suspended, st.suspend_kind, st.suspend_reason = False, "", ""
        st.consecutive_losses = 0
        if account:
            st.peak_equity = account.equity  # restart drawdown measurement from current equity
            st.day_start_equity = min(st.day_start_equity, account.equity) if st.day_start_equity else account.equity
        self._save()
        self._emit("INFO", "Risk limits reset by user; trading may resume")

    def daily_loss_limit(self) -> float:
        r = self.settings.risk
        pct_limit = self.state.day_start_balance * r.max_daily_loss_pct / 100 if self.state.day_start_balance else r.max_daily_loss
        return min(r.max_daily_loss, pct_limit)

    def update(self, account: AccountState, now: float) -> None:
        """Called every engine cycle with fresh account data."""
        self.roll_day(now, account)
        st = self.state
        if account.equity > st.peak_equity:
            st.peak_equity = account.equity
        self.daily_pnl = account.equity - st.day_start_equity
        self.drawdown_pct = (st.peak_equity - account.equity) / st.peak_equity * 100 if st.peak_equity else 0.0
        limit = self.daily_loss_limit()
        if -self.daily_pnl >= limit:
            self.suspend("DAILY_LOSS", f"Daily loss {self.daily_pnl:.2f} reached limit -{limit:.2f}")
        if self.drawdown_pct >= self.settings.risk.max_drawdown_pct:
            self.suspend("DRAWDOWN", f"Drawdown {self.drawdown_pct:.2f}% reached max "
                                     f"{self.settings.risk.max_drawdown_pct}%")

    def record_open(self) -> None:
        self.state.trades_today += 1
        if self.state.trades_today >= self.settings.trading.max_trades_per_day:
            self.suspend("MAX_TRADES", f"Max trades per day ({self.settings.trading.max_trades_per_day}) reached")
        self._save()

    def record_close(self, net_profit: float) -> None:
        st = self.state
        st.realized_today += net_profit
        if net_profit > 0:
            st.wins_today += 1
            st.consecutive_losses = 0
        else:
            st.losses_today += 1
            st.consecutive_losses += 1
            if st.consecutive_losses >= self.settings.risk.max_consecutive_losses:
                self.suspend("CONSECUTIVE_LOSSES", f"{st.consecutive_losses} consecutive losses")
        self._save()

    # ------------------------------------------------------------ pre-trade check
    def check_entry(self, plan: TradePlan, spec: SymbolSpec, account: AccountState, tick: Tick,
                    bot_positions: list[BrokerPosition], margin_required: float | None) -> list[str]:
        t, r = self.settings.trading, self.settings.risk
        reasons: list[str] = []
        st = self.state
        if st.suspended:
            reasons.append(f"Trading suspended: {st.suspend_reason}")
        if not account.trade_allowed:
            reasons.append("Trading not allowed on this account / AutoTrading disabled")
        if not spec.trade_allowed:
            reasons.append(f"Trading disabled for {spec.name}")
        if st.trades_today >= t.max_trades_per_day:
            reasons.append(f"Max trades per day reached ({t.max_trades_per_day})")
        if len(bot_positions) >= t.max_positions:
            reasons.append(f"Max simultaneous positions reached ({t.max_positions})")
        same = [p for p in bot_positions if p.symbol == plan.symbol]
        if len(same) >= t.max_positions_per_symbol:
            reasons.append(f"Max positions for {plan.symbol} reached ({t.max_positions_per_symbol})")
        if any(p.profit + p.swap < 0 for p in same):
            reasons.append("No averaging down: a losing position is open on this symbol")
        max_spread = r.max_spread_for(plan.symbol, spec.digits)
        if tick.spread_points > max_spread:
            reasons.append(f"Spread {tick.spread_points:.0f} pts > max {max_spread:.0f}")
        if plan.volume > t.max_lot + 1e-9:
            reasons.append(f"Volume {plan.volume} exceeds max lot {t.max_lot}")
        max_risk = account.balance * r.max_risk_per_trade_pct / 100
        if plan.risk_amount > max_risk + 1e-6:
            reasons.append(f"Trade risk {plan.risk_amount:.2f} > max {max_risk:.2f}")
        remaining = self.daily_loss_limit() + min(0.0, self.daily_pnl)
        floating_risk = plan.risk_amount
        if floating_risk > remaining:
            reasons.append(f"Trade risk {floating_risk:.2f} exceeds remaining daily loss budget {remaining:.2f}")
        if margin_required is None:
            reasons.append("Unable to compute required margin")
        else:
            if margin_required > account.free_margin:
                reasons.append(f"Insufficient margin: need {margin_required:.2f}, free {account.free_margin:.2f}")
            projected = account.equity / (account.margin + margin_required) * 100 if (account.margin + margin_required) else 0
            if r.min_margin_level_pct and projected < r.min_margin_level_pct:
                reasons.append(f"Margin level after trade {projected:.0f}% < minimum {r.min_margin_level_pct:.0f}%")
        return reasons

    def metrics(self) -> dict:
        d = asdict(self.state)
        d.update(daily_pnl=round(self.daily_pnl, 2), drawdown_pct=round(self.drawdown_pct, 3),
                 daily_loss_limit=round(self.daily_loss_limit(), 2))
        return d
