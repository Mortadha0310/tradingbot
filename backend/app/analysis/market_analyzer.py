"""Market context analysis: trend, volatility, momentum, spread, liquidity, S/R,
structure, reversal risk, trading session and news-related volatility.

Produces a ``MarketContext`` with a 0-100 *market quality* score and a list of
blockers. The score is a heuristic ranking of conditions, not a probability.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from ..connectors.base import SymbolSpec, Tick
from ..core.settings import BotSettings
from .indicators import cluster_levels, swing_points


def active_sessions(ts: float) -> list[str]:
    h = datetime.fromtimestamp(ts, tz=timezone.utc).hour
    s = []
    if h >= 23 or h < 8:
        s.append("ASIA")
    if 7 <= h < 16:
        s.append("LONDON")
    if 12 <= h < 21:
        s.append("NEW_YORK")
    return s or ["OFF_HOURS"]


@dataclass
class MarketContext:
    symbol: str
    timeframe: str
    time: float
    price: float
    trend: str = "RANGE"                 # UP / DOWN / RANGE
    trend_strength: float = 0.0          # ADX
    volatility: str = "NORMAL"           # LOW / NORMAL / HIGH / EXTREME
    atr: float = 0.0
    atr_points: float = 0.0
    atr_percentile: float = 50.0
    rsi: float = 50.0
    roc: float = 0.0
    momentum: str = "NEUTRAL"            # BULLISH / BEARISH / NEUTRAL
    spread_points: float = 0.0
    spread_atr_ratio: float = 0.0
    liquidity: str = "NORMAL"            # LOW / NORMAL / HIGH
    volume_ratio: float = 1.0
    sessions: list[str] = field(default_factory=list)
    supports: list[float] = field(default_factory=list)
    resistances: list[float] = field(default_factory=list)
    structure: str = "NEUTRAL"           # BULLISH / BEARISH / NEUTRAL
    reversal_risk: str = "NONE"          # NONE / BULLISH_REVERSAL / BEARISH_REVERSAL
    news_risk: bool = False
    news_reason: str = ""
    regime: str = "RANGING"              # TRENDING / RANGING / VOLATILE / QUIET
    market_open: bool = True
    quality_score: float = 0.0
    blockers: list[str] = field(default_factory=list)

    @property
    def tradable(self) -> bool:
        return not self.blockers

    @property
    def nearest_support(self) -> float | None:
        return self.supports[0] if self.supports else None

    @property
    def nearest_resistance(self) -> float | None:
        return self.resistances[0] if self.resistances else None

    def to_dict(self) -> dict:
        d = asdict(self)
        d["tradable"] = self.tradable
        return d


class MarketAnalyzer:
    def __init__(self, settings: BotSettings):
        self.settings = settings

    def analyze(self, symbol: str, timeframe: str, df: pd.DataFrame, tick: Tick | None, spec: SymbolSpec | None,
                now: float, market_open: bool = True) -> MarketContext:
        """``df`` holds *closed* bars with indicators from ``compute_all``."""
        ctx = self.analyze_bars(symbol, timeframe, df, spec, now)
        return self.update_live(ctx, df, tick, spec, now, market_open)

    def analyze_bars(self, symbol: str, timeframe: str, df: pd.DataFrame, spec: SymbolSpec | None,
                     now: float) -> MarketContext:
        """Bar-level analysis (changes only when a new bar closes - cacheable)."""
        price = float(df["close"].iloc[-1]) if len(df) else 0.0
        ctx = MarketContext(symbol=symbol, timeframe=timeframe, time=now, price=price)
        if len(df) < 60 or pd.isna(df["atr"].iloc[-1]) or pd.isna(df["ema_trend"].iloc[-1]):
            ctx.blockers.append("Not enough history for analysis")
            return ctx
        last = df.iloc[-1]
        point = spec.point if spec else 1e-5
        digits = spec.digits if spec else 5
        atr_v = float(last["atr"])
        ctx.atr, ctx.atr_points = atr_v, atr_v / point
        ctx.rsi = float(last["rsi"]) if not pd.isna(last["rsi"]) else 50.0
        ctx.roc = float(last["roc"]) if not pd.isna(last["roc"]) else 0.0
        ctx.trend_strength = float(last["adx"]) if not pd.isna(last["adx"]) else 0.0

        # ---- trend
        slope = (df["ema_trend"].iloc[-1] - df["ema_trend"].iloc[-11]) / atr_v if atr_v else 0.0
        c, ef, es, et = last["close"], last["ema_fast"], last["ema_slow"], last["ema_trend"]
        if c > et and ef > es and slope > 0.15 and ctx.trend_strength >= 18:
            ctx.trend = "UP"
        elif c < et and ef < es and slope < -0.15 and ctx.trend_strength >= 18:
            ctx.trend = "DOWN"

        # ---- volatility
        atr_hist = df["atr"].dropna().tail(300)
        ctx.atr_percentile = float((atr_hist < atr_v).mean() * 100)
        if ctx.atr_percentile >= 97:
            ctx.volatility = "EXTREME"
        elif ctx.atr_percentile >= 80:
            ctx.volatility = "HIGH"
        elif ctx.atr_percentile <= 15:
            ctx.volatility = "LOW"

        # ---- momentum
        if ctx.rsi > 55 and ctx.roc > 0:
            ctx.momentum = "BULLISH"
        elif ctx.rsi < 45 and ctx.roc < 0:
            ctx.momentum = "BEARISH"

        # ---- liquidity (tick volume relative to its recent median)
        vol = df["tick_volume"].astype(float)
        med = float(vol.tail(120).median()) or 1.0
        ctx.volume_ratio = float(vol.tail(5).mean()) / med
        if ctx.volume_ratio < 0.4:
            ctx.liquidity = "LOW"
        elif ctx.volume_ratio > 1.6:
            ctx.liquidity = "HIGH"

        # ---- support / resistance & structure
        window = df.tail(200).reset_index(drop=True)
        sh, sl = swing_points(window, 3, 3)
        levels = cluster_levels([v for _, v in sh] + [v for _, v in sl], tolerance=0.3 * atr_v)
        ctx.supports = [round(lv, digits) for lv, _ in sorted(levels, key=lambda x: -x[0]) if lv < price][:3]
        ctx.resistances = [round(lv, digits) for lv, _ in sorted(levels, key=lambda x: x[0]) if lv > price][:3]
        if len(sh) >= 2 and len(sl) >= 2:
            hh, hl = sh[-1][1] > sh[-2][1], sl[-1][1] > sl[-2][1]
            lh, ll = sh[-1][1] < sh[-2][1], sl[-1][1] < sl[-2][1]
            ctx.structure = "BULLISH" if hh and hl else "BEARISH" if lh and ll else "NEUTRAL"

        # ---- reversal risk (exhaustion at band extremes or RSI divergence)
        bear_bar, bull_bar = last["close"] < last["open"], last["close"] > last["open"]
        if (ctx.rsi > 72 and last["high"] >= last["bb_upper"] and bear_bar) or self._divergence(df, bearish=True):
            ctx.reversal_risk = "BEARISH_REVERSAL"
        elif (ctx.rsi < 28 and last["low"] <= last["bb_lower"] and bull_bar) or self._divergence(df, bearish=False):
            ctx.reversal_risk = "BULLISH_REVERSAL"

        # ---- regime
        if ctx.volatility == "EXTREME":
            ctx.regime = "VOLATILE"
        elif ctx.trend != "RANGE" and ctx.trend_strength >= 25:
            ctx.regime = "TRENDING"
        elif ctx.volatility == "LOW" and ctx.trend_strength < 20:
            ctx.regime = "QUIET"
        else:
            ctx.regime = "RANGING"
        return ctx

    def update_live(self, base: MarketContext, df: pd.DataFrame, tick: Tick | None, spec: SymbolSpec | None,
                    now: float, market_open: bool = True) -> MarketContext:
        """Tick-level refresh: price, spread, session, news windows, blockers and quality score."""
        ctx = replace(base, sessions=active_sessions(now), time=now, market_open=market_open,
                      blockers=[b for b in base.blockers if b == "Not enough history for analysis"],
                      news_risk=False, news_reason="")
        if tick:
            ctx.price = tick.mid
        if ctx.blockers:
            return ctx
        point = spec.point if spec else (tick.point if tick else 1e-5)
        ctx.spread_points = tick.spread_points if tick else float(df["spread"].iloc[-1])
        ctx.spread_atr_ratio = (ctx.spread_points * point) / ctx.atr if ctx.atr else 9.9
        self._news(ctx, df, now)
        self._blockers(ctx, ctx.symbol, spec.digits if spec else None)
        ctx.quality_score = self._quality(ctx)
        return ctx

    @staticmethod
    def _divergence(df: pd.DataFrame, bearish: bool) -> bool:
        if len(df) < 30:
            return False
        recent, prior = df.tail(5), df.iloc[-30:-5]
        if bearish:
            return bool(recent["high"].max() > prior["high"].max()
                        and recent["rsi"].max() < prior["rsi"].max() - 3 and prior["rsi"].max() > 65)
        return bool(recent["low"].min() < prior["low"].min()
                    and recent["rsi"].min() > prior["rsi"].min() + 3 and prior["rsi"].min() < 35)

    def _news(self, ctx: MarketContext, df: pd.DataFrame, now: float) -> None:
        f = self.settings.filters
        for w in f.news_blackouts:
            start = w.start.replace(tzinfo=w.start.tzinfo or timezone.utc).timestamp()
            end = w.end.replace(tzinfo=w.end.tzinfo or timezone.utc).timestamp()
            if start <= now <= end and (not w.symbols or ctx.symbol.upper() in [s.upper() for s in w.symbols]):
                ctx.news_risk, ctx.news_reason = True, f"News blackout: {w.label}"
                return
        if f.news_volatility_filter and ctx.atr:
            ranges = (df["high"] - df["low"]).tail(3)
            if float(ranges.max()) > f.abnormal_range_atr * ctx.atr:
                ctx.news_risk, ctx.news_reason = True, "Abnormal volatility spike (possible news)"

    def _blockers(self, ctx: MarketContext, symbol: str, digits: int | None = None) -> None:
        r, f = self.settings.risk, self.settings.filters
        if not ctx.market_open:
            ctx.blockers.append("Market closed")
        max_spread = r.max_spread_for(symbol, digits)
        if ctx.spread_points > max_spread:
            ctx.blockers.append(f"Spread {ctx.spread_points:.0f} > max {max_spread:.0f} pts")
        if ctx.spread_atr_ratio > r.max_spread_atr_ratio:
            ctx.blockers.append(f"Spread is {ctx.spread_atr_ratio:.2f}x ATR (max {r.max_spread_atr_ratio})")
        if not any(s in f.allowed_sessions for s in ctx.sessions):
            ctx.blockers.append(f"Session {'/'.join(ctx.sessions)} not allowed")
        if ctx.news_risk:
            ctx.blockers.append(ctx.news_reason)
        if ctx.volatility == "EXTREME":
            ctx.blockers.append("Extreme volatility")
        if f.avoid_low_liquidity and ctx.liquidity == "LOW":
            ctx.blockers.append("Low liquidity")

    @staticmethod
    def _quality(ctx: MarketContext) -> float:
        q = 100.0
        q -= min(40.0, ctx.spread_atr_ratio * 60)
        q -= {"LOW": 15, "HIGH": 5, "EXTREME": 40}.get(ctx.volatility, 0)
        q -= 20 if ctx.liquidity == "LOW" else 0
        q -= 15 if "OFF_HOURS" in ctx.sessions else 0
        q -= 10 if ctx.reversal_risk != "NONE" else 0
        q -= 25 if ctx.news_risk else 0
        return float(np.clip(q, 0, 100))
