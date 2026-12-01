"""Turn a signal into a concrete, broker-valid trade plan (volume, SL, TP, risk)."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

from ..connectors.base import SymbolSpec, Tick
from ..core.settings import BotSettings, DistanceUnit
from .units import (
    distance_to_money, min_stop_distance, normalize_price, normalize_volume, risk_based_volume, to_price_distance,
)

PRICE_UNITS = (DistanceUnit.POINTS, DistanceUnit.PIPS, DistanceUnit.ATR)


@dataclass
class TradePlan:
    symbol: str
    side: str
    volume: float = 0.0
    entry: float = 0.0
    sl: float = 0.0
    tp: float = 0.0
    sl_distance: float = 0.0
    tp_distance: float = 0.0
    risk_amount: float = 0.0
    reward_amount: float = 0.0
    reward_risk: float = 0.0
    notes: list[str] = field(default_factory=list)
    reject_reason: str = ""

    @property
    def valid(self) -> bool:
        return not self.reject_reason

    def to_dict(self) -> dict:
        d = asdict(self)
        d["valid"] = self.valid
        return d


def stop_levels(side: str, ref_price: float, sl_dist: float, tp_dist: float, spec: SymbolSpec,
                tick: Tick) -> tuple[float, float, list[str]]:
    """SL/TP prices respecting the broker's minimum stop distance (measured from the closing side)."""
    notes = []
    min_d = min_stop_distance(spec, tick.spread_points)
    close_px = tick.bid if side == "BUY" else tick.ask
    sign = 1 if side == "BUY" else -1
    sl = ref_price - sign * sl_dist
    if sign * (close_px - sl) < min_d:
        sl = close_px - sign * min_d
        notes.append("SL widened to broker minimum stop distance")
    tp = 0.0
    if tp_dist > 0:
        tp = ref_price + sign * tp_dist
        if sign * (tp - close_px) < min_d:
            tp = close_px + sign * min_d
            notes.append("TP widened to broker minimum stop distance")
    return normalize_price(sl, spec), (normalize_price(tp, spec) if tp else 0.0), notes


def plan_trade(settings: BotSettings, spec: SymbolSpec, tick: Tick, side: str, balance: float,
               atr: float = 0.0) -> TradePlan:
    t, x, r = settings.trading, settings.exits, settings.risk
    plan = TradePlan(symbol=spec.name, side=side)
    entry = tick.ask if side == "BUY" else tick.bid
    plan.entry = entry
    risk_pct = min(t.risk_per_trade_pct, r.max_risk_per_trade_pct)
    max_risk_amount = balance * r.max_risk_per_trade_pct / 100
    if DistanceUnit.ATR in (x.sl_unit, x.tp_unit if x.tp_enabled else None) and atr <= 0:
        plan.reject_reason = "ATR unavailable for ATR-based SL/TP"
        return plan

    if t.auto_lot and x.sl_unit in PRICE_UNITS:
        sl_dist = to_price_distance(x.sl_value, x.sl_unit, spec, 1.0, balance, atr)
        volume = risk_based_volume(balance, risk_pct, sl_dist, spec, t.max_lot)
    else:
        if t.auto_lot:
            plan.notes.append("Auto lot needs SL in points/pips/ATR - using fixed lot size")
        volume = normalize_volume(min(t.lot_size, t.max_lot), spec)
    if volume <= 0:
        plan.reject_reason = f"Volume below broker minimum {spec.volume_min}"
        return plan

    for _ in range(2):  # second pass after a risk-driven volume reduction
        sl_dist = to_price_distance(x.sl_value, x.sl_unit, spec, volume, balance, atr)
        tp_dist = to_price_distance(x.tp_value, x.tp_unit, spec, volume, balance, atr) if x.tp_enabled else 0.0
        sl, tp, notes = stop_levels(side, entry, sl_dist, tp_dist, spec, tick)
        risk_amount = distance_to_money(abs(entry - sl), spec, volume)
        if risk_amount <= max_risk_amount + 1e-9:
            break
        if x.sl_unit in PRICE_UNITS:
            reduced = risk_based_volume(balance, r.max_risk_per_trade_pct, abs(entry - sl), spec, t.max_lot)
            if reduced <= 0 or reduced >= volume:
                break
            plan.notes.append(f"Volume reduced {volume} -> {reduced} to respect max risk per trade")
            volume = reduced
        else:
            break

    plan.volume, plan.sl, plan.tp = volume, sl, tp
    plan.sl_distance, plan.tp_distance = abs(entry - sl), (abs(tp - entry) if tp else 0.0)
    plan.risk_amount = round(risk_amount, 2)
    plan.reward_amount = round(distance_to_money(plan.tp_distance, spec, volume), 2) if tp else \
        (x.quick_profit_min_net if x.quick_profit_enabled else 0.0)
    plan.reward_risk = round(plan.reward_amount / plan.risk_amount, 2) if plan.risk_amount else 0.0
    plan.notes.extend(notes)
    if plan.sl <= 0:
        plan.reject_reason = "Invalid stop loss"
    elif risk_amount > max_risk_amount + 1e-9:
        plan.reject_reason = (f"Risk {risk_amount:.2f} exceeds max risk per trade {max_risk_amount:.2f} "
                              f"({r.max_risk_per_trade_pct}% of balance)")
    elif r.min_reward_risk > 0 and tp and plan.reward_risk < r.min_reward_risk:
        plan.reject_reason = f"Reward/risk {plan.reward_risk} < minimum {r.min_reward_risk}"
    return plan
