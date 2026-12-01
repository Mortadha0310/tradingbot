"""Create the configured broker connector."""
from __future__ import annotations

from ..config import AppConfig
from .base import BrokerConnector


def create_connector(cfg: AppConfig) -> BrokerConnector:
    if cfg.broker.lower() == "mt5":
        from .mt5_connector import MT5Connector
        return MT5Connector(cfg.mt5_path, cfg.mt5_login, cfg.mt5_password, cfg.mt5_server, cfg.mt5_timeout_ms)
    if cfg.broker.lower() == "sim":
        from .simulated import SimulatedBroker
        return SimulatedBroker(seed=cfg.sim_seed, balance=cfg.sim_balance,
                               respect_market_hours=cfg.sim_respect_market_hours)
    raise ValueError(f"unknown broker backend: {cfg.broker!r} (expected 'mt5' or 'sim')")
