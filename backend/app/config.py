"""Process-level configuration (environment variables / .env).

Trading parameters live in the database (see ``core/settings.py``) so they can be
edited from the dashboard. This module only holds deployment settings.
"""
from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class AppConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="SCALPBOT_", env_file=".env", extra="ignore")

    # Database: SQLite by default, any SQLAlchemy URL works (e.g. postgresql+psycopg://...)
    database_url: str = "sqlite:///./scalpbot.db"

    # Broker backend: "mt5" (real MetaTrader 5 terminal, Windows) or "sim" (built-in simulator)
    broker: str = "sim"
    mt5_path: str | None = None
    mt5_login: int | None = None
    mt5_password: str | None = None
    mt5_server: str | None = None
    mt5_timeout_ms: int = 10_000

    # Safety: LIVE (real money) trading is impossible unless this is explicitly true
    allow_live_trading: bool = False

    magic_number: int = 20261201
    api_host: str = "127.0.0.1"
    api_port: int = 8000
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"
    log_level: str = "INFO"

    # Simulator options
    sim_seed: int | None = None
    sim_balance: float = 10_000.0
    sim_respect_market_hours: bool = False

    # Start the engine thread automatically with the API (the bot itself stays STOPPED)
    autostart_engine: bool = True
    # After a restart, resume RUNNING/PAUSED if that was the status before the restart
    resume_after_restart: bool = True


@lru_cache
def get_config() -> AppConfig:
    return AppConfig()
