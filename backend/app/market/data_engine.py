"""Market data engine: cached candles with indicators, live ticks, symbol specs."""
from __future__ import annotations

import threading
import time

import pandas as pd

from ..analysis.indicators import compute_all
from ..connectors.base import TIMEFRAME_SECONDS, BrokerConnector, SymbolSpec, Tick


class MarketDataEngine:
    def __init__(self, connector: BrokerConnector, indicator_params: dict | None = None):
        self.c = connector
        self.params = indicator_params or {}
        self._lock = threading.Lock()
        self._cache: dict[tuple[str, str], tuple[int, pd.DataFrame]] = {}
        self._specs: dict[str, tuple[float, SymbolSpec]] = {}
        self.ticks: dict[str, Tick] = {}

    def spec(self, symbol: str, max_age_s: float = 30) -> SymbolSpec | None:
        cached = self._specs.get(symbol)
        if cached and time.time() - cached[0] < max_age_s:
            return cached[1]
        spec = self.c.symbol_spec(symbol)
        if spec:
            self._specs[symbol] = (time.time(), spec)
        return spec

    def tick(self, symbol: str) -> Tick | None:
        t = self.c.tick(symbol)
        if t:
            self.ticks[symbol] = t
        return t

    def closed_bars(self, symbol: str, timeframe: str, count: int, now: float | None = None) -> pd.DataFrame:
        """Closed bars only (the forming bar is dropped) with all indicators.
        Indicator computation is cached until a new bar closes."""
        raw = self.c.rates(symbol, timeframe, count + 1)
        if raw.empty:
            return raw
        tf = TIMEFRAME_SECONDS[timeframe]
        now = now if now is not None else self.c.server_time()
        if int(raw["time"].iloc[-1]) + tf > now:
            raw = raw.iloc[:-1]
        if raw.empty:
            return raw
        last_closed = int(raw["time"].iloc[-1])
        key = (symbol, timeframe)
        with self._lock:
            hit = self._cache.get(key)
            if hit and hit[0] == last_closed and len(hit[1]) >= min(count, len(raw)):
                return hit[1]
        df = compute_all(raw.tail(count).reset_index(drop=True), self.params)
        with self._lock:
            self._cache[key] = (last_closed, df)
        return df

    def chart(self, symbol: str, timeframe: str, count: int) -> pd.DataFrame:
        """Includes the forming bar (for live charts)."""
        raw = self.c.rates(symbol, timeframe, count)
        return compute_all(raw, self.params) if not raw.empty else raw
