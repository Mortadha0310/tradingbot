"""Unit conversion and broker-constraint normalisation.

TP / SL can be expressed in points, pips, account currency or % of balance.
All are converted to a *price distance* for a given volume.
"""
from __future__ import annotations

import math

from ..connectors.base import SymbolSpec
from ..core.settings import DistanceUnit


def value_per_price_unit(spec: SymbolSpec, volume: float) -> float:
    """Account-currency P/L for a 1.0 price move at ``volume`` lots."""
    if spec.trade_tick_size <= 0:
        return 0.0
    return spec.trade_tick_value / spec.trade_tick_size * volume


def money_to_distance(amount: float, spec: SymbolSpec, volume: float) -> float:
    vpu = value_per_price_unit(spec, volume)
    return amount / vpu if vpu > 0 else 0.0


def distance_to_money(distance: float, spec: SymbolSpec, volume: float) -> float:
    return distance * value_per_price_unit(spec, volume)


def to_price_distance(value: float, unit: DistanceUnit, spec: SymbolSpec, volume: float, balance: float,
                      atr: float = 0.0) -> float:
    if value <= 0:
        return 0.0
    if unit == DistanceUnit.POINTS:
        return value * spec.point
    if unit == DistanceUnit.PIPS:
        return value * spec.pip
    if unit == DistanceUnit.CURRENCY:
        return money_to_distance(value, spec, volume)
    if unit == DistanceUnit.BALANCE_PERCENT:
        return money_to_distance(balance * value / 100.0, spec, volume)
    if unit == DistanceUnit.ATR:
        return value * atr if atr > 0 else 0.0
    raise ValueError(f"unsupported unit {unit}")


def min_stop_distance(spec: SymbolSpec, spread_points: float = 0.0) -> float:
    """Broker minimum SL/TP distance plus a 2-point safety margin."""
    return (max(spec.stops_level, spec.freeze_level) + 2) * spec.point if (spec.stops_level or spec.freeze_level) \
        else max(spread_points, 1) * spec.point


def normalize_volume(volume: float, spec: SymbolSpec) -> float:
    """Floor to the volume step and clamp to the broker range. Returns 0 if below minimum."""
    step = spec.volume_step or 0.01
    v = math.floor(volume / step + 1e-9) * step
    v = min(v, spec.volume_max)
    decimals = max(0, -int(math.floor(math.log10(step)))) if step < 1 else 0
    v = round(v, decimals)
    return v if v >= spec.volume_min - 1e-12 else 0.0


def normalize_price(price: float, spec: SymbolSpec) -> float:
    ts = spec.trade_tick_size or spec.point
    return round(round(price / ts) * ts, spec.digits)


def risk_based_volume(balance: float, risk_pct: float, sl_distance: float, spec: SymbolSpec, max_lot: float) -> float:
    """Lot size such that hitting the SL loses ``risk_pct`` % of balance (never martingale)."""
    if sl_distance <= 0:
        return 0.0
    loss_per_lot = distance_to_money(sl_distance, spec, 1.0)
    if loss_per_lot <= 0:
        return 0.0
    raw = balance * risk_pct / 100.0 / loss_per_lot
    return normalize_volume(min(raw, max_lot), spec)
