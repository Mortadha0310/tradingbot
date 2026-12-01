"""Bar-by-bar historical backtester.

Uses the *same* market analyzer, strategies, signal combiner, trade planner and
exit rules as the live engine. Conventions (conservative):
* signals are computed on bar close; entries fill at the next bar's open
* bar prices are BID; ASK = BID + spread
* if SL and a profit exit are both touched inside one bar, the SL is assumed first
* commissions are charged per lot per side; optional slippage on every fill
* a daily-loss or consecutive-loss breach halts trading for the rest of that day
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from ..analysis.indicators import compute_all
from ..analysis.market_analyzer import MarketAnalyzer, MarketContext
from ..connectors.base import TIMEFRAME_SECONDS, SymbolSpec, Tick
from ..core.settings import BotSettings, StrategyMode
from ..signals.generator import SignalGenerator
from ..strategies.library import STRATEGY_CLASSES, Vote
from ..trading import rules
from ..trading.planner import plan_trade
from ..trading.units import value_per_price_unit

WARMUP_BARS = 100
WINDOW = 300


@dataclass
class BtTrade:
    side: str
    entry_time: int
    entry_price: float
    volume: float
    sl: float
    tp: float
    initial_sl: float
    strategy: str
    confidence: float
    commission: float = 0.0
    exit_time: int = 0
    exit_price: float = 0.0
    profit: float = 0.0
    net: float = 0.0
    reason: str = ""

    def to_dict(self) -> dict:
        return {k: (round(v, 6) if isinstance(v, float) else v) for k, v in self.__dict__.items()}


@dataclass
class Precomputed:
    df: pd.DataFrame
    contexts: list[MarketContext | None]
    votes: list[dict[str, Vote] | None]


@dataclass
class BacktestResult:
    metrics: dict
    trades: list[dict]
    equity_curve: list[dict]
    label: str = ""
    params: dict = field(default_factory=dict)


class Backtester:
    def __init__(self, settings: BotSettings, spec: SymbolSpec, initial_balance: float = 10_000.0,
                 commission_per_lot_side: float = 3.5, spread_points: float | None = None,
                 slippage_points: float = 0.0):
        self.settings = settings
        self.spec = spec
        self.balance0 = initial_balance
        self.comm = commission_per_lot_side
        self.spread_override = spread_points
        self.slip = slippage_points * spec.point

    # ------------------------------------------------------------------ precompute
    def precompute(self, raw: pd.DataFrame) -> Precomputed:
        """Indicators, market context and every strategy's vote for each bar (computed once,
        reused across strategy comparisons)."""
        df = compute_all(raw.reset_index(drop=True))
        analyzer = MarketAnalyzer(self.settings)
        gen = SignalGenerator(self.settings)
        tf = TIMEFRAME_SECONDS[self.settings.trading.timeframe]
        contexts: list[MarketContext | None] = [None] * len(df)
        votes: list[dict | None] = [None] * len(df)
        names = list(STRATEGY_CLASSES)
        for i in range(WARMUP_BARS, len(df) - 1):
            win = df.iloc[max(0, i - WINDOW + 1):i + 1]
            row = df.iloc[i]
            spread = self._spread(row)
            tick = Tick(self.spec.name, float(row["close"]), float(row["close"]) + spread * self.spec.point,
                        float(row["time"]) + tf, self.spec.point)
            ctx = analyzer.analyze(self.spec.name, self.settings.trading.timeframe, win, tick, self.spec,
                                   float(row["time"]) + tf)
            contexts[i] = ctx
            votes[i] = gen.compute_votes(win, ctx, names)
        return Precomputed(df, contexts, votes)

    def _spread(self, row) -> float:
        if self.spread_override is not None:
            return self.spread_override
        sp = row.get("spread", 0) if hasattr(row, "get") else 0
        return float(sp) if sp and not pd.isna(sp) and sp > 0 else float(self.spec.spread or 10)

    # ------------------------------------------------------------------ run
    def run(self, raw: pd.DataFrame | None = None, pre: Precomputed | None = None,
            settings: BotSettings | None = None, label: str = "") -> BacktestResult:
        settings = settings or self.settings
        pre = pre or self.precompute(raw)
        df = pre.df
        gen = SignalGenerator(settings)
        x, r, tset = settings.exits, settings.risk, settings.trading
        spec, pt = self.spec, self.spec.point
        tf = TIMEFRAME_SECONDS[tset.timeframe]
        balance = self.balance0
        peak = balance
        trades: list[BtTrade] = []
        curve = [{"time": int(df["time"].iloc[0]), "equity": balance}]
        pos: BtTrade | None = None
        halted_day = None
        day, day_start_bal, consec = None, balance, 0
        o, h, low, c, t = (df[k].to_numpy() for k in ("open", "high", "low", "close", "time"))
        pending_signal = None

        def close_trade(tr: BtTrade, price: float, when: int, reason: str) -> None:
            nonlocal balance, consec
            vpu = value_per_price_unit(spec, tr.volume)
            diff = (price - tr.entry_price) if tr.side == "BUY" else (tr.entry_price - price)
            tr.exit_price, tr.exit_time, tr.reason = price, when, reason
            tr.profit = diff * vpu
            tr.commission = -2 * self.comm * tr.volume
            tr.net = tr.profit + tr.commission
            balance += tr.net
            consec = 0 if tr.net > 0 else consec + 1
            trades.append(tr)
            curve.append({"time": when, "equity": round(balance, 2)})

        for i in range(WARMUP_BARS, len(df)):
            bar_day = int(t[i]) // 86400
            if bar_day != day:
                day, day_start_bal = bar_day, balance
                if halted_day is not None and halted_day != bar_day:
                    halted_day, consec = None, 0
            spread = self._spread(df.iloc[i]) * pt

            # 1) fill a pending entry at this bar's open
            if pending_signal is not None and pos is None and halted_day is None:
                sig = pending_signal
                bid = o[i] - (self.slip if sig.direction == "SELL" else 0)
                tick = Tick(spec.name, bid, o[i] + spread + (self.slip if sig.direction == "BUY" else 0), t[i], pt)
                plan = plan_trade(settings, spec, tick, sig.direction, balance, float(sig.context.get("atr") or 0))
                if plan.valid and tick.spread_points <= r.max_spread_for(spec.name, spec.digits):
                    pos = BtTrade(sig.direction, int(t[i]), plan.entry, plan.volume, plan.sl, plan.tp, plan.sl,
                                  sig.strategy_label, sig.confidence)
            pending_signal = None

            # 2) manage an open position inside this bar
            if pos is not None:
                vpu = value_per_price_unit(spec, pos.volume)
                cost = 2 * self.comm * pos.volume
                qp_dist = (x.quick_profit_min_net + x.quick_profit_buffer + cost) / vpu if x.quick_profit_enabled else None
                if pos.side == "BUY":
                    sl_hit = low[i] <= pos.sl
                    exits = [(pos.tp, "TAKE_PROFIT")] if pos.tp else []
                    if qp_dist is not None:
                        exits.append((pos.entry_price + qp_dist, "QUICK_PROFIT"))
                    exits = [(lv, rs) for lv, rs in exits if h[i] >= lv]
                    best = min(exits, key=lambda e: e[0]) if exits else None
                else:
                    sl_hit = h[i] + spread >= pos.sl
                    exits = [(pos.tp, "TAKE_PROFIT")] if pos.tp else []
                    if qp_dist is not None:
                        exits.append((pos.entry_price - qp_dist, "QUICK_PROFIT"))
                    exits = [(lv, rs) for lv, rs in exits if low[i] + spread <= lv]
                    best = max(exits, key=lambda e: e[0]) if exits else None
                if sl_hit:
                    gap = o[i] if (pos.side == "BUY" and o[i] < pos.sl) else (o[i] + spread if pos.side == "SELL" and o[i] + spread > pos.sl else pos.sl)
                    fill = gap - self.slip if pos.side == "BUY" else gap + self.slip
                    reason = "STOP_LOSS" if abs(pos.sl - pos.initial_sl) < 1e-12 else "TRAILING_STOP"
                    close_trade(pos, fill, int(t[i]), reason)
                    pos = None
                elif best is not None:
                    close_trade(pos, best[0] - (self.slip if pos.side == "BUY" else -self.slip), int(t[i]), best[1])
                    pos = None
                elif x.time_exit_enabled and rules.time_exit_due(pos.entry_time, t[i] + tf, x.max_trade_duration_min):
                    px = c[i] if pos.side == "BUY" else c[i] + spread
                    close_trade(pos, px, int(t[i]) + tf, "TIME_EXIT")
                    pos = None
                else:  # update protective stops at bar close
                    px = c[i] if pos.side == "BUY" else c[i] + spread
                    new_sl = None
                    if x.breakeven_enabled:
                        new_sl = rules.breakeven_sl(pos.side, pos.entry_price, px, pos.sl,
                                                    x.breakeven_trigger_points * pt, x.breakeven_offset_points * pt)
                    if x.trailing_enabled:
                        tr = rules.trailing_sl(pos.side, pos.entry_price, px, new_sl or pos.sl,
                                               x.trailing_start_points * pt, x.trailing_distance_points * pt,
                                               x.trailing_step_points * pt)
                        new_sl = tr if tr is not None else new_sl
                    if new_sl is not None:
                        pos.sl = new_sl

            # 3) risk halts
            if balance - day_start_bal <= -min(r.max_daily_loss, day_start_bal * r.max_daily_loss_pct / 100) \
                    or consec >= r.max_consecutive_losses:
                halted_day = bar_day
            peak = max(peak, balance)

            # 4) new signal at this bar's close
            if pos is None and halted_day is None and i < len(df) - 1 and pre.contexts[i] is not None:
                ctx = pre.contexts[i]
                ev = gen.combine(spec.name, ctx, pre.votes[i], int(t[i]))
                if ev.signal is not None:
                    pending_signal = ev.signal

        if pos is not None:
            last = len(df) - 1
            close_trade(pos, c[last] if pos.side == "BUY" else c[last] + self._spread(df.iloc[last]) * pt,
                        int(t[last]), "END_OF_DATA")
        metrics = compute_metrics(trades, self.balance0, curve)
        metrics.update(bars=len(df), start=int(t[0]), end=int(t[-1]))
        return BacktestResult(metrics, [tr.to_dict() for tr in trades], curve, label,
                              settings.model_dump(mode="json"))

    # ------------------------------------------------------------------ comparison
    def compare(self, raw: pd.DataFrame, strategies: list[str] | None = None) -> list[BacktestResult]:
        """Run every strategy alone (SINGLE mode) plus the current configuration."""
        pre = self.precompute(raw)
        results = [self.run(pre=pre, label="current configuration")]
        for name in strategies or list(STRATEGY_CLASSES):
            s = self.settings.model_copy(deep=True)
            s.strategy.mode = StrategyMode.SINGLE
            s.strategy.single_strategy = name
            results.append(self.run(pre=pre, settings=s, label=name))
        return results


def compute_metrics(trades: list[BtTrade], initial_balance: float, curve: list[dict]) -> dict:
    nets = np.array([tr.net for tr in trades]) if trades else np.array([])
    wins, losses = nets[nets > 0], nets[nets <= 0]
    gp, gl = float(wins.sum()) if len(wins) else 0.0, float(-losses.sum()) if len(losses) else 0.0
    eq = np.array([p["equity"] for p in curve])
    peaks = np.maximum.accumulate(eq) if len(eq) else eq
    dd_abs = float((peaks - eq).max()) if len(eq) else 0.0
    dd_pct = float(((peaks - eq) / peaks).max() * 100) if len(eq) else 0.0

    def streak(cond) -> int:
        best = cur = 0
        for v in nets:
            cur = cur + 1 if cond(v) else 0
            best = max(best, cur)
        return best

    reasons: dict[str, int] = {}
    for tr in trades:
        reasons[tr.reason] = reasons.get(tr.reason, 0) + 1
    durations = [tr.exit_time - tr.entry_time for tr in trades]
    net = float(nets.sum()) if len(nets) else 0.0
    sharpe = float(nets.mean() / nets.std() * math.sqrt(len(nets))) if len(nets) > 1 and nets.std() > 0 else 0.0
    return {
        "total_trades": len(trades), "winning_trades": int(len(wins)), "losing_trades": int(len(losses)),
        "win_rate": round(len(wins) / len(trades) * 100, 2) if trades else 0.0,
        "gross_profit": round(gp, 2), "gross_loss": round(gl, 2), "net_profit": round(net, 2),
        "return_pct": round(net / initial_balance * 100, 3),
        "profit_factor": round(gp / gl, 3) if gl > 0 else (None if gp == 0 else 999.0),
        "avg_win": round(float(wins.mean()), 2) if len(wins) else 0.0,
        "avg_loss": round(float(losses.mean()), 2) if len(losses) else 0.0,
        "largest_win": round(float(wins.max()), 2) if len(wins) else 0.0,
        "largest_loss": round(float(losses.min()), 2) if len(losses) else 0.0,
        "expectancy": round(net / len(trades), 3) if trades else 0.0,
        "total_commissions": round(sum(tr.commission for tr in trades), 2),
        "max_drawdown": round(dd_abs, 2), "max_drawdown_pct": round(dd_pct, 3),
        "max_consecutive_losses": streak(lambda v: v <= 0), "max_consecutive_wins": streak(lambda v: v > 0),
        "avg_duration_s": round(float(np.mean(durations)), 1) if durations else 0.0,
        "sharpe_per_trade": round(sharpe, 3), "exit_reasons": reasons,
        "final_balance": round(initial_balance + net, 2),
    }
