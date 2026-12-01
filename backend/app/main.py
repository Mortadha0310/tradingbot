"""FastAPI application entry point.

    uvicorn app.main:app --host 127.0.0.1 --port 8000
"""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .api import routes, ws
from .config import AppConfig, get_config
from .connectors.base import BrokerConnector
from .connectors.factory import create_connector
from .core.events import EventBus
from .db.repository import Repository
from .trading.engine import TradingEngine


def create_app(cfg: AppConfig | None = None, connector: BrokerConnector | None = None,
               repo: Repository | None = None, clock=None) -> FastAPI:
    cfg = cfg or get_config()
    logging.basicConfig(level=cfg.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        conn = connector or create_connector(cfg)
        repository = repo or Repository(cfg.database_url)
        engine = TradingEngine(conn, repository, cfg, EventBus(), clock=clock)
        app.state.engine = engine
        if cfg.autostart_engine:
            engine.start_thread()
        else:
            try:
                engine.cycle()   # connect once so the API has data
            except Exception:  # noqa: BLE001
                logging.exception("initial cycle failed")
        yield
        engine.shutdown()
        try:
            conn.disconnect()
        except Exception:  # noqa: BLE001
            pass

    app = FastAPI(title="ScalpBot - MT5 automated scalping platform", version="1.0.0", lifespan=lifespan)
    app.add_middleware(CORSMiddleware, allow_origins=[o.strip() for o in cfg.cors_origins.split(",") if o.strip()],
                       allow_credentials=True, allow_methods=["*"], allow_headers=["*"])
    app.include_router(routes.router)
    app.include_router(ws.router)
    return app


app = create_app()
