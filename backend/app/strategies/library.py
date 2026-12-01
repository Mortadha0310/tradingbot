"""Independent scalping strategies.

Each strategy inspects the latest *closed* bar (no repainting) and returns a
``Vote``: direction (+1 BUY, -1 SELL, 0 none), strength in [0, 1] and a reason.
Strategies are stateless and pure, so the live engine and the backtester share them.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from ..analysis.market_analyzer import MarketContext


@dataclass
class Vote:
    direction: int = 0
    strength: float = 0.0
    reason: str = ""

    def to_dict(self) -> dict:
        return {"direction": {1: "BUY", -1: "SELL"}.get(self.direction, "NONE"),
                "strength": round(self.strength, 3), "reason": self.reason}


NONE = Vote()


def _clip(x: float) -> float:
    return float(np.clip(x, 0.0, 1.0))


class Strategy:
    name = "base"
    label = "Base"
    description = ""
    regimes: tuple[str, ...] = ("TRENDING", "RANGING")
    defaults: dict[str, float] = {}

    def __init__(self, params: dict | None = None):
        self.p = {**self.defaults, **(params or {})}

    def evaluate(self, df: pd.DataFrame, ctx: MarketContext) -> Vote:  # pragma: no cover - interface
        raise NotImplementedError

    def info(self) -> dict:
        return {"name": self.name, "label": self.label, "description": self.description,
                "regimes": list(self.regimes), "params": self.p}


class EmaCross(Strategy):
    name, label = "ema_cross", "EMA 9/21 Crossover"
    description = "Fast EMA crossing the slow EMA, confirmed by close on the same side."
    regimes = ("TRENDING",)
    defaults = {"lookback": 2}

    def evaluate(self, df, ctx):
        diff = (df["ema_fast"] - df["ema_slow"]).tail(int(self.p["lookback"]) + 1).to_numpy()
        last = df.iloc[-1]
        if np.isnan(diff).any() or not ctx.atr:
            return NONE
        sep = abs(diff[-1]) / ctx.atr
        if diff[0] <= 0 < diff[-1] and last["close"] > last["ema_fast"]:
            return Vote(1, _clip(0.45 + sep), f"EMA9 crossed above EMA21 (sep {sep:.2f} ATR)")
        if diff[0] >= 0 > diff[-1] and last["close"] < last["ema_fast"]:
            return Vote(-1, _clip(0.45 + sep), f"EMA9 crossed below EMA21 (sep {sep:.2f} ATR)")
        return NONE


class RsiMomentum(Strategy):
    name, label = "rsi_momentum", "RSI Momentum"
    description = "RSI crossing the 50 midline with slope, or recovering from 30/70 extremes."
    regimes = ("TRENDING", "RANGING")
    defaults = {"oversold": 30, "overbought": 70}

    def evaluate(self, df, ctx):
        r = df["rsi"].tail(3).to_numpy()
        if np.isnan(r).any():
            return NONE
        prev, cur = r[-2], r[-1]
        if prev < 50 <= cur and cur - r[0] > 2 and cur < self.p["overbought"]:
            return Vote(1, _clip((cur - 50) / 15 + 0.4), f"RSI crossed above 50 ({cur:.1f})")
        if prev > 50 >= cur and r[0] - cur > 2 and cur > self.p["oversold"]:
            return Vote(-1, _clip((50 - cur) / 15 + 0.4), f"RSI crossed below 50 ({cur:.1f})")
        if prev < self.p["oversold"] <= cur:
            return Vote(1, 0.5, f"RSI recovering from oversold ({cur:.1f})")
        if prev > self.p["overbought"] >= cur:
            return Vote(-1, 0.5, f"RSI falling from overbought ({cur:.1f})")
        return NONE


class MacdConfirm(Strategy):
    name, label = "macd", "MACD Confirmation"
    description = "MACD crossing its signal line with an expanding histogram."
    regimes = ("TRENDING",)

    def evaluate(self, df, ctx):
        h = df["macd_hist"].tail(3).to_numpy()
        if np.isnan(h).any() or not ctx.atr:
            return NONE
        mag = abs(h[-1]) / ctx.atr
        if h[-2] <= 0 < h[-1] or (h[-1] > 0 and h[-3] < h[-2] < h[-1] and h[-3] <= 0):
            return Vote(1, _clip(0.45 + mag * 3), "MACD bullish cross, histogram expanding")
        if h[-2] >= 0 > h[-1] or (h[-1] < 0 and h[-3] > h[-2] > h[-1] and h[-3] >= 0):
            return Vote(-1, _clip(0.45 + mag * 3), "MACD bearish cross, histogram expanding")
        return NONE


class BollingerReversion(Strategy):
    name, label = "bollinger", "Bollinger Bands Reversion"
    description = "Close back inside the bands after piercing an outer band (mean reversion)."
    regimes = ("RANGING", "QUIET")

    def evaluate(self, df, ctx):
        prev, last = df.iloc[-2], df.iloc[-1]
        if pd.isna(last["bb_lower"]):
            return NONE
        width = last["bb_upper"] - last["bb_lower"]
        if prev["low"] < prev["bb_lower"] and last["close"] > last["bb_lower"] and last["close"] > last["open"]:
            room = (last["bb_mid"] - last["close"]) / width if width else 0
            return Vote(1, _clip(0.4 + room), "Re-entered lower Bollinger band")
        if prev["high"] > prev["bb_upper"] and last["close"] < last["bb_upper"] and last["close"] < last["open"]:
            room = (last["close"] - last["bb_mid"]) / width if width else 0
            return Vote(-1, _clip(0.4 + room), "Re-entered upper Bollinger band")
        return NONE


class VwapPullback(Strategy):
    name, label = "vwap", "VWAP Pullback"
    description = "Price pulls back to session VWAP and rejects it in the direction of the trend."
    regimes = ("TRENDING", "RANGING")
    defaults = {"touch_atr": 0.25}

    def evaluate(self, df, ctx):
        last, prev = df.iloc[-1], df.iloc[-2]
        if pd.isna(last["vwap"]) or not ctx.atr:
            return NONE
        tol = self.p["touch_atr"] * ctx.atr
        v = last["vwap"]
        vwap_rising = last["vwap"] > df["vwap"].iloc[-6]
        if last["close"] > v and last["low"] <= v + tol and last["close"] > last["open"] and vwap_rising:
            return Vote(1, _clip(0.5 + (last["close"] - v) / ctx.atr * 0.3), "Bullish rejection of VWAP")
        if last["close"] < v and last["high"] >= v - tol and last["close"] < last["open"] and not vwap_rising:
            return Vote(-1, _clip(0.5 + (v - last["close"]) / ctx.atr * 0.3), "Bearish rejection of VWAP")
        if prev["close"] < prev["vwap"] and last["close"] > v and (last["close"] - v) > 0.2 * ctx.atr:
            return Vote(1, 0.45, "Reclaimed VWAP")
        if prev["close"] > prev["vwap"] and last["close"] < v and (v - last["close"]) > 0.2 * ctx.atr:
            return Vote(-1, 0.45, "Lost VWAP")
        return NONE


class PriceAction(Strategy):
    name, label = "price_action", "Price Action Patterns"
    description = "Engulfing candles and pin bars (rejection wicks)."
    regimes = ("TRENDING", "RANGING", "VOLATILE")

    def evaluate(self, df, ctx):
        p, c = df.iloc[-2], df.iloc[-1]
        body = abs(c["close"] - c["open"])
        rng = c["high"] - c["low"]
        if rng <= 0 or not ctx.atr:
            return NONE
        pbody = abs(p["close"] - p["open"])
        size = _clip(rng / ctx.atr / 2)
        if p["close"] < p["open"] and c["close"] > c["open"] and c["close"] >= p["open"] and c["open"] <= p["close"] \
                and body > pbody * 1.1:
            return Vote(1, _clip(0.45 + size * 0.5), "Bullish engulfing")
        if p["close"] > p["open"] and c["close"] < c["open"] and c["close"] <= p["open"] and c["open"] >= p["close"] \
                and body > pbody * 1.1:
            return Vote(-1, _clip(0.45 + size * 0.5), "Bearish engulfing")
        lower = min(c["open"], c["close"]) - c["low"]
        upper = c["high"] - max(c["open"], c["close"])
        if lower > 2 * body and lower > 0.6 * rng and rng > 0.6 * ctx.atr:
            return Vote(1, _clip(0.4 + size * 0.5), "Bullish pin bar")
        if upper > 2 * body and upper > 0.6 * rng and rng > 0.6 * ctx.atr:
            return Vote(-1, _clip(0.4 + size * 0.5), "Bearish pin bar")
        return NONE


class SupportResistance(Strategy):
    name, label = "support_resistance", "Support & Resistance"
    description = "Bounces off nearby swing levels, or decisive breakouts through them."
    regimes = ("RANGING", "TRENDING")
    defaults = {"touch_atr": 0.3}

    def evaluate(self, df, ctx):
        c = df.iloc[-1]
        if not ctx.atr:
            return NONE
        tol = self.p["touch_atr"] * ctx.atr
        sup, res = ctx.nearest_support, ctx.nearest_resistance
        bull, bear = c["close"] > c["open"], c["close"] < c["open"]
        if sup is not None and c["low"] <= sup + tol and c["close"] > sup and bull:
            return Vote(1, 0.55, f"Bounce off support {sup}")
        if res is not None and c["high"] >= res - tol and c["close"] < res and bear:
            return Vote(-1, 0.55, f"Rejection at resistance {res}")
        body = abs(c["close"] - c["open"])
        prev_high = df["high"].iloc[-21:-1].max()
        prev_low = df["low"].iloc[-21:-1].min()
        if c["close"] > prev_high and bull and body > 0.8 * ctx.atr:
            return Vote(1, 0.5, "Breakout above resistance")
        if c["close"] < prev_low and bear and body > 0.8 * ctx.atr:
            return Vote(-1, 0.5, "Breakdown below support")
        return NONE


class ShortMomentum(Strategy):
    name, label = "momentum", "Short-Term Momentum"
    description = "Consecutive directional closes with rate-of-change and closes near the extreme."
    regimes = ("TRENDING", "VOLATILE")
    defaults = {"bars": 3, "min_roc_atr": 0.8}

    def evaluate(self, df, ctx):
        n = int(self.p["bars"])
        closes = df["close"].tail(n + 1).to_numpy()
        c = df.iloc[-1]
        rng = c["high"] - c["low"]
        if not ctx.atr or rng <= 0:
            return NONE
        move = (closes[-1] - closes[0]) / ctx.atr
        pos = (c["close"] - c["low"]) / rng
        if np.all(np.diff(closes) > 0) and move >= self.p["min_roc_atr"] and pos > 0.6:
            return Vote(1, _clip(0.35 + move * 0.2), f"{n} rising closes, +{move:.1f} ATR")
        if np.all(np.diff(closes) < 0) and -move >= self.p["min_roc_atr"] and pos < 0.4:
            return Vote(-1, _clip(0.35 - move * 0.2), f"{n} falling closes, {move:.1f} ATR")
        return NONE


class VolatilityBreakout(Strategy):
    name, label = "volatility_breakout", "Volatility Breakout"
    description = "Bollinger squeeze followed by a Donchian breakout with expanding ATR."
    regimes = ("QUIET", "VOLATILE", "TRENDING")
    defaults = {"squeeze_pct": 25}

    def evaluate(self, df, ctx):
        c = df.iloc[-1]
        if pd.isna(c["dc_high"]) or pd.isna(c["bb_width"]):
            return NONE
        widths = df["bb_width"].dropna().tail(120)
        recent_min = df["bb_width"].iloc[-6:-1].min()
        squeeze = recent_min <= np.percentile(widths, self.p["squeeze_pct"])
        expanding = df["atr"].iloc[-1] > df["atr"].iloc[-4]
        if not (squeeze and expanding):
            return NONE
        if c["close"] > c["dc_high"]:
            return Vote(1, 0.6, "Squeeze breakout up")
        if c["close"] < c["dc_low"]:
            return Vote(-1, 0.6, "Squeeze breakout down")
        return NONE


STRATEGY_CLASSES: dict[str, type[Strategy]] = {
    cls.name: cls for cls in (EmaCross, RsiMomentum, MacdConfirm, BollingerReversion, VwapPullback,
                              PriceAction, SupportResistance, ShortMomentum, VolatilityBreakout)
}

REGIME_PLAYBOOK = {
    "TRENDING": ["ema_cross", "macd", "vwap", "momentum", "support_resistance"],
    "RANGING": ["bollinger", "rsi_momentum", "support_resistance", "vwap", "price_action"],
    "QUIET": ["volatility_breakout", "bollinger", "rsi_momentum"],
    "VOLATILE": ["volatility_breakout", "momentum", "price_action"],
}


def build_strategies(params: dict[str, dict] | None = None) -> dict[str, Strategy]:
    params = params or {}
    return {name: cls(params.get(name)) for name, cls in STRATEGY_CLASSES.items()}
