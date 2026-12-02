"""User-editable bot settings (stored as JSON in the ``configurations`` table)."""
from __future__ import annotations

from datetime import datetime
from enum import Enum

from pydantic import BaseModel, Field, field_validator, model_validator


class OperatingMode(str, Enum):
    MANUAL = "MANUAL"            # signals only, every trade approved, no automatic management
    SEMI_AUTO = "SEMI_AUTO"      # automatic management, new positions need approval
    FULL_AUTO = "FULL_AUTO"      # analyse, open, manage and close autonomously


class AccountMode(str, Enum):
    DEMO = "DEMO"
    LIVE = "LIVE"


class DistanceUnit(str, Enum):
    POINTS = "POINTS"
    PIPS = "PIPS"
    CURRENCY = "CURRENCY"
    BALANCE_PERCENT = "BALANCE_PERCENT"
    ATR = "ATR"                    # multiple of current ATR (volatility adaptive)


class StrategyMode(str, Enum):
    SINGLE = "SINGLE"
    COMBINED = "COMBINED"          # weighted vote
    CONFIRMATION = "CONFIRMATION"  # N strategies must agree and none oppose
    AUTO = "AUTO"                  # strategy set chosen from the market regime


TIMEFRAMES = ("M1", "M5", "M15")
SESSIONS = ("ASIA", "LONDON", "NEW_YORK", "OFF_HOURS")
STRATEGY_NAMES = (
    "ema_cross", "rsi_momentum", "macd", "bollinger", "vwap",
    "price_action", "support_resistance", "momentum", "volatility_breakout",
)


class TradingSettings(BaseModel):
    symbols: list[str] = Field(default_factory=lambda: ["EURUSD", "XAUUSD"])
    timeframe: str = "M1"
    lot_size: float = Field(0.01, gt=0)
    auto_lot: bool = False
    risk_per_trade_pct: float = Field(0.5, gt=0, le=5)  # used by auto lot sizing
    max_lot: float = Field(1.0, gt=0)                   # hard cap, never exceeded
    max_positions: int = Field(3, ge=1, le=50)
    max_positions_per_symbol: int = Field(1, ge=1, le=10)
    max_trades_per_day: int = Field(50, ge=1, le=10_000)
    loop_interval_ms: int = Field(1000, ge=200, le=60_000)
    analysis_bars: int = Field(300, ge=120, le=5000)
    allow_reentry_same_bar: bool = False
    cooldown_after_close_s: float = Field(0, ge=0, le=3600)
    deviation_points: int = Field(20, ge=0, le=1000)
    approval_timeout_s: int = Field(90, ge=10, le=3600)

    @field_validator("timeframe")
    @classmethod
    def _tf(cls, v: str) -> str:
        v = v.upper()
        if v not in TIMEFRAMES:
            raise ValueError(f"timeframe must be one of {TIMEFRAMES}")
        return v

    @field_validator("symbols")
    @classmethod
    def _symbols(cls, v: list[str]) -> list[str]:
        out = []
        for s in v:
            s = s.strip()  # keep case: broker names like "XAUUSDm" are case-sensitive
            if s and s.upper() not in [o.upper() for o in out]:
                out.append(s)
        if not out:
            raise ValueError("at least one symbol is required")
        return out

    @model_validator(mode="after")
    def _lots(self):
        if self.lot_size > self.max_lot:
            raise ValueError("lot_size cannot exceed max_lot")
        return self


class ExitSettings(BaseModel):
    tp_enabled: bool = True
    tp_value: float = Field(2.0, ge=0)
    tp_unit: DistanceUnit = DistanceUnit.ATR
    sl_value: float = Field(1.5, gt=0)   # Stop Loss is mandatory on every trade
    sl_unit: DistanceUnit = DistanceUnit.ATR

    quick_profit_enabled: bool = True
    quick_profit_min_net: float = Field(0.20, gt=0)     # account currency, net of costs
    quick_profit_buffer: float = Field(0.02, ge=0)      # cushion against closing slippage
    include_exit_commission: bool = True

    breakeven_enabled: bool = True
    breakeven_trigger_points: float = Field(80, ge=0)
    breakeven_offset_points: float = Field(10, ge=0)

    trailing_enabled: bool = False
    trailing_start_points: float = Field(80, ge=0)
    trailing_distance_points: float = Field(50, gt=0)
    trailing_step_points: float = Field(10, ge=0)

    time_exit_enabled: bool = True
    max_trade_duration_min: float = Field(30, gt=0)


class StrategySettings(BaseModel):
    mode: StrategyMode = StrategyMode.CONFIRMATION
    single_strategy: str = "ema_cross"
    enabled: list[str] = Field(default_factory=lambda: ["ema_cross", "rsi_momentum", "macd", "vwap", "momentum"])
    weights: dict[str, float] = Field(default_factory=dict)
    min_confirmations: int = Field(2, ge=1, le=9)
    min_confidence: float = Field(60, ge=0, le=100)
    params: dict[str, dict[str, float]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _check(self):
        unknown = [s for s in [*self.enabled, self.single_strategy] if s not in STRATEGY_NAMES]
        if unknown:
            raise ValueError(f"unknown strategies: {unknown}")
        if self.mode in (StrategyMode.COMBINED, StrategyMode.CONFIRMATION) and not self.enabled:
            raise ValueError("enable at least one strategy")
        return self


class RiskSettings(BaseModel):
    max_daily_loss: float = Field(200.0, gt=0)          # account currency
    max_daily_loss_pct: float = Field(3.0, gt=0, le=100)
    max_drawdown_pct: float = Field(10.0, gt=0, le=100)
    max_risk_per_trade_pct: float = Field(1.0, gt=0, le=10)
    max_consecutive_losses: int = Field(5, ge=1, le=100)
    max_spread_points: float = Field(40, gt=0)
    spread_overrides: dict[str, float] = Field(default_factory=lambda: {"XAUUSD": 60, "BTCUSD": 3000})
    max_spread_atr_ratio: float = Field(0.5, gt=0)      # spread must be small relative to volatility
    min_margin_level_pct: float = Field(300, ge=0)
    min_reward_risk: float = Field(0.0, ge=0)          # 0 disables the TP:SL ratio check

    def max_spread_for(self, symbol: str, digits: int | None = None) -> float:
        """Max spread in points for ``symbol``. Overrides match the base name, so "XAUUSD" also
        applies to broker variants like "XAUUSDm" / "XAUUSD.pro". Limits are expressed for the
        standard quote precision and rescaled when the broker quotes extra digits."""
        name = symbol.upper()
        overrides = {k.upper(): v for k, v in self.spread_overrides.items()}
        key = name if name in overrides else max((k for k in overrides if k in name), key=len, default=None)
        limit = overrides[key] if key else self.max_spread_points
        if digits is not None:
            limit *= 10 ** max(0, digits - standard_digits(key or name))
        return limit


def standard_digits(name: str) -> int:
    """Usual quote precision: 5 for FX, 3 for JPY pairs, 2 for gold / crypto, 3 for silver."""
    n = name.upper()
    if "XAU" in n or "BTC" in n or "ETH" in n:
        return 2
    if "XAG" in n or "JPY" in n:
        return 3
    return 5


class NewsWindow(BaseModel):
    start: datetime
    end: datetime
    label: str = "News"
    symbols: list[str] = Field(default_factory=list)  # empty = all symbols


class FilterSettings(BaseModel):
    allowed_sessions: list[str] = Field(default_factory=lambda: ["ASIA", "LONDON", "NEW_YORK"])
    news_blackouts: list[NewsWindow] = Field(default_factory=list)
    news_volatility_filter: bool = True
    abnormal_range_atr: float = Field(3.5, gt=0)
    avoid_low_liquidity: bool = True

    @field_validator("allowed_sessions")
    @classmethod
    def _sessions(cls, v: list[str]) -> list[str]:
        v = [s.upper() for s in v]
        bad = [s for s in v if s not in SESSIONS]
        if bad:
            raise ValueError(f"unknown sessions {bad}; valid: {SESSIONS}")
        return v


class BotSettings(BaseModel):
    operating_mode: OperatingMode = OperatingMode.FULL_AUTO
    account_mode: AccountMode = AccountMode.DEMO  # DEMO by default, LIVE needs explicit confirmation
    trading: TradingSettings = Field(default_factory=TradingSettings)
    exits: ExitSettings = Field(default_factory=ExitSettings)
    strategy: StrategySettings = Field(default_factory=StrategySettings)
    risk: RiskSettings = Field(default_factory=RiskSettings)
    filters: FilterSettings = Field(default_factory=FilterSettings)

    def warnings(self) -> list[str]:
        w = []
        if self.trading.auto_lot and self.exits.sl_unit in (DistanceUnit.CURRENCY, DistanceUnit.BALANCE_PERCENT):
            w.append("Auto lot sizing needs SL in points/pips/ATR; fixed lot size will be used.")
        if self.trading.risk_per_trade_pct > self.risk.max_risk_per_trade_pct:
            w.append("risk_per_trade_pct is above max_risk_per_trade_pct; it will be capped.")
        if not self.exits.tp_enabled and not self.exits.quick_profit_enabled and not self.exits.trailing_enabled:
            w.append("No profit-taking exit is enabled (TP, quick profit or trailing).")
        return w


# ----------------------------------------------------------------------------- trading profiles
PRESETS: dict[str, dict] = {
    "prudent": {
        "label": "Prudent",
        "description": "Few, high-quality entries: 2 strategies must agree, confidence >= 60, all filters on.",
    },
    "equilibre": {
        "label": "Équilibré",
        "description": "More entries: all 9 strategies vote, 2 must agree, confidence >= 50, softer filters.",
    },
    "actif": {
        "label": "Actif",
        "description": "Continuous scalping: one strategy with no opposition is enough, confidence >= 40, "
                       "all sessions, re-entry allowed. Risk limits stay active.",
    },
}


def apply_preset(current: BotSettings, name: str) -> BotSettings:
    """Return ``current`` with a trading profile applied. Symbols, lot sizing, TP/SL, quick profit and
    account mode are kept; only entry selectivity, filters and activity limits change."""
    if name not in PRESETS:
        raise ValueError(f"unknown preset {name!r}; valid: {list(PRESETS)}")
    s = current.model_copy(deep=True)
    defaults = BotSettings()
    st, f, r, t = s.strategy, s.filters, s.risk, s.trading
    if name == "prudent":
        st.mode, st.enabled = StrategyMode.CONFIRMATION, list(defaults.strategy.enabled)
        st.min_confirmations, st.min_confidence = 2, 60
        f.allowed_sessions = ["ASIA", "LONDON", "NEW_YORK"]
        f.avoid_low_liquidity, f.news_volatility_filter, f.abnormal_range_atr = True, True, 3.5
        r.max_spread_atr_ratio, r.max_consecutive_losses = 0.5, 5
        t.allow_reentry_same_bar, t.max_trades_per_day = False, 50
    elif name == "equilibre":
        st.mode, st.enabled = StrategyMode.CONFIRMATION, list(STRATEGY_NAMES)
        st.min_confirmations, st.min_confidence = 2, 50
        f.allowed_sessions = ["ASIA", "LONDON", "NEW_YORK"]
        f.avoid_low_liquidity, f.news_volatility_filter, f.abnormal_range_atr = False, True, 4.5
        r.max_spread_atr_ratio, r.max_consecutive_losses = 0.7, 6
        t.allow_reentry_same_bar, t.max_trades_per_day = False, 100
    else:  # actif
        st.mode, st.enabled = StrategyMode.CONFIRMATION, list(STRATEGY_NAMES)
        st.min_confirmations, st.min_confidence = 1, 40
        f.allowed_sessions = list(SESSIONS)
        f.avoid_low_liquidity, f.news_volatility_filter, f.abnormal_range_atr = False, True, 6.0
        r.max_spread_atr_ratio, r.max_consecutive_losses = 0.9, 8
        t.allow_reentry_same_bar, t.max_trades_per_day = True, 300
    return BotSettings.model_validate(s.model_dump())
