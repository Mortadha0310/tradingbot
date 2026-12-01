"""Pure exit-management rules shared by the live position manager and the backtester."""
from __future__ import annotations


def net_profit(profit: float, swap: float, entry_commission: float, include_exit_commission: bool = True) -> float:
    """Net P/L if closed now. ``profit`` already includes the spread (valued at the
    closing side of the quote); commissions are negative numbers."""
    exit_commission = entry_commission if include_exit_commission else 0.0
    return profit + swap + entry_commission + exit_commission


def quick_profit_reached(net: float, min_net: float, buffer: float = 0.0) -> bool:
    return net >= min_net + buffer


def favorable_distance(side: str, entry: float, price: float) -> float:
    return price - entry if side == "BUY" else entry - price


def breakeven_sl(side: str, entry: float, price: float, sl: float, trigger: float, offset: float) -> float | None:
    """Move SL to entry +/- offset once price moved ``trigger`` in favour. Returns new SL or None."""
    if trigger <= 0 or favorable_distance(side, entry, price) < trigger:
        return None
    target = entry + offset if side == "BUY" else entry - offset
    if side == "BUY" and (sl <= 0 or target > sl):
        return target
    if side == "SELL" and (sl <= 0 or target < sl):
        return target
    return None


def trailing_sl(side: str, entry: float, price: float, sl: float, start: float, distance: float,
                step: float) -> float | None:
    """Trail SL ``distance`` behind price once in profit by ``start``; only ever tightens."""
    if distance <= 0 or favorable_distance(side, entry, price) < start:
        return None
    if side == "BUY":
        target = price - distance
        if sl <= 0 or target >= sl + max(step, 1e-12):
            return target
    else:
        target = price + distance
        if sl <= 0 or target <= sl - max(step, 1e-12):
            return target
    return None


def time_exit_due(open_time: float, now: float, max_minutes: float) -> bool:
    return max_minutes > 0 and (now - open_time) >= max_minutes * 60
