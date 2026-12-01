"""Combine strategy votes and market context into trade signals with a confidence score.

The confidence score (0-100) ranks signal quality using strategy agreement,
vote strength, market quality and trend alignment. It is a heuristic filter,
NOT a probability that the trade will be profitable.
"""
from __future__ import annotations

import time
import uuid
from dataclasses import asdict, dataclass, field

import numpy as np
import pandas as pd

from ..analysis.market_analyzer import MarketContext
from ..core.settings import BotSettings, StrategyMode
from ..strategies.library import REGIME_PLAYBOOK, Vote, build_strategies


@dataclass
class Signal:
    symbol: str
    timeframe: str
    direction: str                      # BUY / SELL
    confidence: float
    bar_time: int
    price: float
    strategies: list[str]               # strategies supporting the direction
    votes: dict[str, dict]
    reasons: list[str]
    regime: str
    context: dict = field(default_factory=dict)
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    created_at: float = field(default_factory=time.time)

    @property
    def strategy_label(self) -> str:
        return "+".join(self.strategies) if self.strategies else "-"

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Evaluation:
    signal: Signal | None
    direction: str                      # BUY / SELL / NONE (raw, before confidence filter)
    confidence: float
    votes: dict[str, dict]
    active_strategies: list[str]
    rejected_reason: str = ""

    def to_dict(self) -> dict:
        return {"signal": self.signal.to_dict() if self.signal else None, "direction": self.direction,
                "confidence": round(self.confidence, 1), "votes": self.votes,
                "active_strategies": self.active_strategies, "rejected_reason": self.rejected_reason}


class SignalGenerator:
    def __init__(self, settings: BotSettings):
        self.settings = settings
        self.strategies = build_strategies(settings.strategy.params)

    def active_strategies(self, ctx: MarketContext) -> list[str]:
        s = self.settings.strategy
        if s.mode == StrategyMode.SINGLE:
            return [s.single_strategy]
        if s.mode == StrategyMode.AUTO:
            return REGIME_PLAYBOOK.get(ctx.regime, REGIME_PLAYBOOK["RANGING"])
        return list(s.enabled)

    def compute_votes(self, df: pd.DataFrame, ctx: MarketContext, names: list[str] | None = None) -> dict[str, Vote]:
        votes: dict[str, Vote] = {}
        for n in names or list(self.strategies):
            try:
                votes[n] = self.strategies[n].evaluate(df, ctx)
            except (KeyError, IndexError, ValueError) as exc:
                votes[n] = Vote(0, 0, f"error: {exc}")
        return votes

    def evaluate(self, symbol: str, df: pd.DataFrame, ctx: MarketContext) -> Evaluation:
        names = self.active_strategies(ctx)
        return self.combine(symbol, ctx, self.compute_votes(df, ctx, names), int(df["time"].iloc[-1]))

    def combine(self, symbol: str, ctx: MarketContext, all_votes: dict[str, Vote], bar_time: int) -> Evaluation:
        """Combine (possibly precomputed) strategy votes according to the configured mode."""
        cfg = self.settings.strategy
        names = self.active_strategies(ctx)
        votes = {n: all_votes.get(n, Vote()) for n in names}
        vote_dicts = {n: v.to_dict() for n, v in votes.items()}
        weights = {n: float(cfg.weights.get(n, 1.0)) for n in names}
        total_w = sum(weights.values()) or 1.0

        buy_w = sum(weights[n] * v.strength for n, v in votes.items() if v.direction > 0)
        sell_w = sum(weights[n] * v.strength for n, v in votes.items() if v.direction < 0)
        buys = [n for n, v in votes.items() if v.direction > 0]
        sells = [n for n, v in votes.items() if v.direction < 0]

        direction, supporters, opposers = 0, [], []
        if cfg.mode == StrategyMode.SINGLE:
            v = votes[names[0]]
            direction, supporters = v.direction, names if v.direction else []
        elif cfg.mode == StrategyMode.COMBINED:
            net = (buy_w - sell_w) / total_w
            if abs(net) >= 0.15:
                direction = 1 if net > 0 else -1
        else:  # CONFIRMATION and AUTO
            need = min(cfg.min_confirmations, len(names)) if cfg.mode == StrategyMode.CONFIRMATION \
                else min(2, len(names))
            if len(buys) >= need and not sells:
                direction = 1
            elif len(sells) >= need and not buys:
                direction = -1
        if direction:
            supporters = buys if direction > 0 else sells
            opposers = sells if direction > 0 else buys

        dir_str = {1: "BUY", -1: "SELL"}.get(direction, "NONE")
        if not direction:
            return Evaluation(None, "NONE", 0.0, vote_dicts, names, "No strategy consensus")

        conf = self._confidence(direction, votes, supporters, opposers, weights, total_w, ctx)
        reasons = [votes[n].reason for n in supporters]
        signal = Signal(symbol=symbol, timeframe=ctx.timeframe, direction=dir_str, confidence=round(conf, 1),
                        bar_time=bar_time, price=ctx.price, strategies=supporters, votes=vote_dicts,
                        reasons=reasons, regime=ctx.regime,
                        context={"trend": ctx.trend, "volatility": ctx.volatility, "session": ctx.sessions,
                                 "spread_points": ctx.spread_points, "quality": ctx.quality_score,
                                 "atr": ctx.atr})
        if not ctx.tradable:
            return Evaluation(None, dir_str, conf, vote_dicts, names, "; ".join(ctx.blockers))
        if conf < cfg.min_confidence:
            return Evaluation(None, dir_str, conf, vote_dicts, names,
                              f"Confidence {conf:.0f} < minimum {cfg.min_confidence:.0f}")
        return Evaluation(signal, dir_str, conf, vote_dicts, names)

    @staticmethod
    def _confidence(direction: int, votes: dict[str, Vote], supporters: list[str], opposers: list[str],
                    weights: dict[str, float], total_w: float, ctx: MarketContext) -> float:
        support_w = sum(weights[n] * votes[n].strength for n in supporters)
        avg_strength = support_w / max(1e-9, sum(weights[n] for n in supporters))
        breadth = min(1.0, len(supporters) / max(2, min(4, len(votes))))
        agreement = 0.5 * avg_strength + 0.5 * breadth
        oppose_pen = sum(weights[n] * votes[n].strength for n in opposers) / total_w
        trend_dir = {"UP": 1, "DOWN": -1}.get(ctx.trend, 0)
        alignment = 1.0 if trend_dir == direction else 0.55 if trend_dir == 0 else 0.0
        structure = {"BULLISH": 1, "BEARISH": -1}.get(ctx.structure, 0)
        alignment = min(1.0, alignment + (0.15 if structure == direction else 0))
        score = 100 * (0.5 * agreement + 0.25 * ctx.quality_score / 100 + 0.25 * alignment)
        score -= 30 * oppose_pen
        if (ctx.reversal_risk == "BEARISH_REVERSAL" and direction > 0) or \
                (ctx.reversal_risk == "BULLISH_REVERSAL" and direction < 0):
            score -= 15
        if ctx.atr:
            level = ctx.nearest_resistance if direction > 0 else ctx.nearest_support
            if level is not None and abs(level - ctx.price) < 0.5 * ctx.atr:
                score -= 10   # little room before an opposing level
        return float(np.clip(score, 0, 100))
