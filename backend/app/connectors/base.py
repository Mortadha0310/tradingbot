"""Broker-agnostic connector interface and data types.

Every broker backend (real MetaTrader 5, simulator) implements ``BrokerConnector``
so the rest of the platform never imports MetaTrader5 directly.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from datetime import datetime

import pandas as pd

# MT5 trade server return codes (identical numeric values to MetaTrader5.TRADE_RETCODE_*)
RETCODE_REQUOTE = 10004
RETCODE_REJECT = 10006
RETCODE_CANCEL = 10007
RETCODE_PLACED = 10008
RETCODE_DONE = 10009
RETCODE_DONE_PARTIAL = 10010
RETCODE_ERROR = 10011
RETCODE_TIMEOUT = 10012
RETCODE_INVALID = 10013
RETCODE_INVALID_VOLUME = 10014
RETCODE_INVALID_PRICE = 10015
RETCODE_INVALID_STOPS = 10016
RETCODE_TRADE_DISABLED = 10017
RETCODE_MARKET_CLOSED = 10018
RETCODE_NO_MONEY = 10019
RETCODE_PRICE_CHANGED = 10020
RETCODE_PRICE_OFF = 10021
RETCODE_TOO_MANY_REQUESTS = 10024
RETCODE_NO_CHANGES = 10025
RETCODE_AUTOTRADING_DISABLED = 10027
RETCODE_LOCKED = 10028
RETCODE_FROZEN = 10029
RETCODE_INVALID_FILL = 10030
RETCODE_CONNECTION = 10031
RETCODE_LIMIT_POSITIONS = 10040
# Local pseudo codes
RETCODE_UNKNOWN = -1          # request outcome unknown (timeout / IPC failure)

SUCCESS_RETCODES = {RETCODE_DONE, RETCODE_PLACED, RETCODE_DONE_PARTIAL}
RETRYABLE_RETCODES = {
    RETCODE_REQUOTE, RETCODE_PRICE_CHANGED, RETCODE_PRICE_OFF, RETCODE_TOO_MANY_REQUESTS,
    RETCODE_TIMEOUT, RETCODE_CONNECTION, RETCODE_LOCKED, RETCODE_ERROR, RETCODE_UNKNOWN,
}
RETCODE_TEXT = {
    RETCODE_REQUOTE: "Requote", RETCODE_REJECT: "Request rejected", RETCODE_CANCEL: "Cancelled",
    RETCODE_PLACED: "Order placed", RETCODE_DONE: "Done", RETCODE_DONE_PARTIAL: "Partially filled",
    RETCODE_ERROR: "Processing error", RETCODE_TIMEOUT: "Timeout", RETCODE_INVALID: "Invalid request",
    RETCODE_INVALID_VOLUME: "Invalid volume", RETCODE_INVALID_PRICE: "Invalid price",
    RETCODE_INVALID_STOPS: "Invalid stops", RETCODE_TRADE_DISABLED: "Trading disabled",
    RETCODE_MARKET_CLOSED: "Market closed", RETCODE_NO_MONEY: "Insufficient margin",
    RETCODE_PRICE_CHANGED: "Price changed", RETCODE_PRICE_OFF: "No quotes",
    RETCODE_TOO_MANY_REQUESTS: "Too many requests", RETCODE_NO_CHANGES: "No changes",
    RETCODE_AUTOTRADING_DISABLED: "AutoTrading disabled in terminal", RETCODE_LOCKED: "Request locked",
    RETCODE_FROZEN: "Position frozen", RETCODE_INVALID_FILL: "Invalid filling mode",
    RETCODE_CONNECTION: "No connection to trade server", RETCODE_LIMIT_POSITIONS: "Position limit reached",
    RETCODE_UNKNOWN: "Unknown outcome",
}

TIMEFRAME_SECONDS = {"M1": 60, "M5": 300, "M15": 900, "M30": 1800, "H1": 3600, "H4": 14400, "D1": 86400}


class ConnectorError(Exception):
    """Broker communication failure."""


class ConnectorTimeout(ConnectorError):
    """The request may or may not have reached the trade server."""


@dataclass
class SymbolSpec:
    name: str
    digits: int
    point: float
    trade_tick_size: float
    trade_tick_value: float       # account-currency value of one tick for 1.0 lot
    contract_size: float
    volume_min: float
    volume_max: float
    volume_step: float
    stops_level: int = 0          # minimum SL/TP distance in points
    freeze_level: int = 0
    filling_mode: int = 1         # bitmask: 1 = FOK, 2 = IOC
    trade_allowed: bool = True
    currency_profit: str = "USD"
    spread: int = 0               # current spread in points
    description: str = ""

    @property
    def pip(self) -> float:
        """Pip size: 10 points for 5/3-digit FX quotes and for metals (XAU/XAG, 0.1 for gold);
        otherwise one point."""
        if self.digits in (3, 5) or self.name.upper().startswith(("XAU", "XAG")):
            return self.point * 10
        return self.point

    def to_dict(self) -> dict:
        d = asdict(self)
        d["pip"] = self.pip
        return d


@dataclass
class Tick:
    symbol: str
    bid: float
    ask: float
    time: float  # epoch seconds
    point: float = 0.0

    @property
    def spread_points(self) -> float:
        return round((self.ask - self.bid) / self.point, 1) if self.point else 0.0

    @property
    def mid(self) -> float:
        return (self.bid + self.ask) / 2


@dataclass
class AccountState:
    login: int
    balance: float
    equity: float
    margin: float
    free_margin: float
    margin_level: float
    currency: str
    leverage: int
    is_demo: bool
    server: str = ""
    company: str = ""
    trade_allowed: bool = True

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class BrokerPosition:
    ticket: int
    symbol: str
    side: str          # BUY / SELL
    volume: float
    price_open: float
    price_current: float
    sl: float
    tp: float
    profit: float      # floating profit at close price (spread included)
    swap: float
    time: float        # open time, epoch seconds
    magic: int
    comment: str
    commission: float = 0.0  # entry commission if known

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class DealRecord:
    ticket: int
    order: int
    position_id: int
    symbol: str
    side: str
    entry: str         # IN / OUT
    volume: float
    price: float
    profit: float
    commission: float
    swap: float
    fee: float
    time: float
    reason: str        # SL / TP / CLIENT / EXPERT / STOP_OUT / ...
    magic: int = 0
    comment: str = ""


@dataclass
class OrderResult:
    success: bool
    retcode: int
    message: str = ""
    order: int = 0
    deal: int = 0
    position_ticket: int = 0
    price: float = 0.0
    volume: float = 0.0
    latency_ms: float = 0.0
    raw: dict = field(default_factory=dict)

    @property
    def retryable(self) -> bool:
        return not self.success and self.retcode in RETRYABLE_RETCODES


class BrokerConnector(ABC):
    """Synchronous broker API. Implementations must be thread-safe."""

    name: str = "base"

    @abstractmethod
    def connect(self) -> bool: ...

    @abstractmethod
    def disconnect(self) -> None: ...

    @abstractmethod
    def is_connected(self) -> bool: ...

    @abstractmethod
    def account(self) -> AccountState | None: ...

    @abstractmethod
    def symbol_spec(self, symbol: str) -> SymbolSpec | None: ...

    @abstractmethod
    def available_symbols(self) -> list[str]: ...

    @abstractmethod
    def tick(self, symbol: str) -> Tick | None: ...

    @abstractmethod
    def rates(self, symbol: str, timeframe: str, count: int) -> pd.DataFrame:
        """OHLC bars, oldest first. Columns: time (epoch s), open, high, low, close,
        tick_volume, spread. The last row may be the still-forming bar."""

    @abstractmethod
    def positions(self, magic: int | None = None) -> list[BrokerPosition]: ...

    @abstractmethod
    def deals(self, date_from: datetime, date_to: datetime, position_id: int | None = None) -> list[DealRecord]: ...

    @abstractmethod
    def market_order(self, symbol: str, side: str, volume: float, sl: float, tp: float,
                     deviation: int, magic: int, comment: str) -> OrderResult:
        """May raise ConnectorTimeout when the outcome is unknown."""

    @abstractmethod
    def close_position(self, ticket: int, deviation: int, magic: int, comment: str,
                       volume: float | None = None) -> OrderResult: ...

    @abstractmethod
    def modify_position(self, ticket: int, sl: float, tp: float) -> OrderResult: ...

    @abstractmethod
    def calc_margin(self, symbol: str, side: str, volume: float, price: float) -> float | None: ...

    @abstractmethod
    def is_market_open(self, symbol: str) -> bool: ...

    def server_time(self) -> float:
        import time
        return time.time()

    def position_entry_commission(self, position: BrokerPosition) -> float:
        return position.commission
