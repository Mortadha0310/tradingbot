import numpy as np
import pandas as pd
import pytest

from app.config import AppConfig
from app.connectors.simulated import SimClock, SimulatedBroker
from app.core.settings import BotSettings
from app.db.repository import Repository

MONDAY_NOON = 1764590400.0  # 2025-12-01 12:00:00 UTC (London/NY overlap)


@pytest.fixture
def clock():
    return SimClock(MONDAY_NOON)


@pytest.fixture
def broker(clock):
    b = SimulatedBroker(seed=42, clock=clock, history_minutes=1500)
    b.connect()
    return b


@pytest.fixture
def repo(tmp_path):
    return Repository(f"sqlite:///{tmp_path / 'test.db'}")


@pytest.fixture
def cfg():
    return AppConfig(autostart_engine=False, resume_after_restart=False, database_url="sqlite:///:memory:")


@pytest.fixture
def settings():
    return BotSettings()


def make_df(closes, start=MONDAY_NOON - 3600 * 10, spread=10, vol=100, wick=0.0002):
    closes = np.asarray(closes, dtype=float)
    opens = np.concatenate([[closes[0]], closes[:-1]])
    highs = np.maximum(opens, closes) + wick
    lows = np.minimum(opens, closes) - wick
    n = len(closes)
    return pd.DataFrame({"time": (start + 60 * np.arange(n)).astype("int64"), "open": opens, "high": highs,
                         "low": lows, "close": closes, "tick_volume": np.full(n, vol), "spread": np.full(n, spread)})
