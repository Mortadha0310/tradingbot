"""REST API for the dashboard."""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from ..backtest.backtester import Backtester
from ..connectors.base import ConnectorError
from ..core.events import json_safe
from ..core.settings import PRESETS, AccountMode, BotSettings, OperatingMode
from ..strategies.library import STRATEGY_CLASSES
from ..trading.engine import LIVE_CONFIRMATION_PHRASE, EngineError, TradingEngine

router = APIRouter(prefix="/api")


def engine(request: Request) -> TradingEngine:
    return request.app.state.engine


_clean = json_safe


def _run(fn, *args):
    try:
        return _clean(fn(*args))
    except EngineError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ConnectorError as exc:
        raise HTTPException(status_code=503, detail=f"Broker error: {exc}") from exc


# ---------------------------------------------------------------- status & control
@router.get("/health")
def health(request: Request):
    e = engine(request)
    return {"ok": True, "broker": e.c.name, "connected": e.connected, "status": e.status.value}


@router.get("/status")
def status(request: Request):
    return _clean(engine(request).snapshot())


@router.post("/bot/start")
def start(request: Request):
    return _run(engine(request).start)


@router.post("/bot/pause")
def pause(request: Request):
    return _run(engine(request).pause)


@router.post("/bot/stop")
def stop(request: Request):
    return _run(engine(request).stop)


@router.post("/bot/emergency-stop")
def emergency_stop(request: Request):
    return _run(engine(request).emergency_stop)


@router.post("/bot/close-all")
def close_all(request: Request):
    return _run(engine(request).close_all, "CLOSE_ALL")


@router.post("/bot/risk/reset")
def reset_risk(request: Request):
    return _run(engine(request).reset_risk)


class ModeRequest(BaseModel):
    mode: OperatingMode


@router.post("/bot/mode")
def set_mode(body: ModeRequest, request: Request):
    return _run(engine(request).set_operating_mode, body.mode)


class AccountModeRequest(BaseModel):
    mode: AccountMode
    confirmation: str = ""


@router.post("/bot/account-mode")
def set_account_mode(body: AccountModeRequest, request: Request):
    return _run(engine(request).set_account_mode, body.mode, body.confirmation)


@router.get("/bot/live-requirements")
def live_requirements(request: Request):
    e = engine(request)
    return {"server_allows_live": e.cfg.allow_live_trading, "backtests_run": e.repo.backtest_count(),
            "bot_stopped": e.status.value == "STOPPED", "confirmation_phrase": LIVE_CONFIRMATION_PHRASE,
            "account_is_demo": bool(e.account and e.account.is_demo)}


# ---------------------------------------------------------------- settings
@router.get("/settings")
def get_settings(request: Request):
    e = engine(request)
    return {"settings": e.settings.model_dump(mode="json"), "warnings": e.settings.warnings()}


@router.get("/settings/defaults")
def default_settings():
    return BotSettings().model_dump(mode="json")


@router.get("/settings/presets")
def presets():
    return [{"name": k, **v} for k, v in PRESETS.items()]


class PresetRequest(BaseModel):
    name: str


@router.post("/settings/preset")
def set_preset(body: PresetRequest, request: Request):
    e = engine(request)
    data = _run(e.apply_preset, body.name)
    return {"settings": data, "warnings": e.settings.warnings()}


@router.get("/diagnostics")
def diagnostics(request: Request, bars: int = Query(120, ge=10, le=500)):
    return engine(request).diagnostics(bars)


@router.put("/settings")
def put_settings(body: BotSettings, request: Request):
    e = engine(request)
    data = _run(e.update_settings, body)
    return {"settings": data, "warnings": e.settings.warnings()}


@router.get("/strategies")
def strategies():
    return [cls().info() for cls in STRATEGY_CLASSES.values()]


@router.get("/symbols")
def symbols(request: Request):
    e = engine(request)
    try:
        available = e.c.available_symbols()
    except ConnectorError:
        available = []
    specs = {}
    for s in e.settings.trading.symbols:
        sp = e.data.spec(s)
        if sp:
            specs[s] = sp.to_dict()
    return {"available": available, "configured": e.settings.trading.symbols, "specs": specs}


# ---------------------------------------------------------------- positions & signals
@router.get("/positions")
def positions(request: Request):
    e = engine(request)
    return _clean(sorted(e.positions.views.values(), key=lambda v: -v["open_time"]))


@router.post("/positions/{ticket}/close")
def close_position(ticket: int, request: Request):
    return _run(engine(request).close_position, ticket)


@router.get("/signals/pending")
def pending(request: Request):
    return _clean(list(engine(request).pending.values()))


@router.post("/signals/{signal_id}/approve")
def approve(signal_id: str, request: Request):
    return _run(engine(request).approve, signal_id)


@router.post("/signals/{signal_id}/reject")
def reject(signal_id: str, request: Request):
    return _run(engine(request).reject, signal_id)


@router.get("/signals")
def signal_history(request: Request, limit: int = Query(100, le=1000), status: str | None = None):
    return engine(request).repo.signals(limit, status)


# ---------------------------------------------------------------- market data
@router.get("/market/analysis")
def analysis(request: Request):
    return _clean(engine(request).analysis)


@router.get("/market/{symbol}/candles")
def candles(symbol: str, request: Request, timeframe: Literal["M1", "M5", "M15", "M30", "H1"] = "M1",
            count: int = Query(300, ge=50, le=3000)):
    e = engine(request)
    symbol = symbol.strip()  # MT5 names are case-sensitive (e.g. XAUUSDm)
    try:
        df = e.data.chart(symbol, timeframe, count)
    except (ConnectorError, KeyError) as exc:
        raise HTTPException(503, str(exc)) from exc
    if df.empty:
        raise HTTPException(404, f"No data for {symbol}")
    cols = ["time", "open", "high", "low", "close", "tick_volume", "ema_fast", "ema_slow", "ema_trend", "bb_upper",
            "bb_mid", "bb_lower", "vwap", "rsi", "macd", "macd_signal", "macd_hist"]
    out = {c: [None if (isinstance(v, float) and not math.isfinite(v)) else v for v in df[c].tolist()] for c in cols}
    trades, _ = e.repo.trades(symbol=symbol, limit=200)
    t0 = out["time"][0]
    markers = []
    for t in trades:
        for kind, ts, px in (("entry", t["open_time"], t["entry_price"]), ("exit", t["close_time"], t["exit_price"])):
            if ts and px:
                epoch = datetime.fromisoformat(ts).timestamp()
                if epoch >= t0:
                    markers.append({"time": epoch, "price": px, "kind": kind, "side": t["side"],
                                    "net": t["net_profit"] if kind == "exit" else None, "ticket": t["ticket"]})
    return {"symbol": symbol, "timeframe": timeframe, "candles": out, "markers": markers}


# ---------------------------------------------------------------- history, stats, logs
@router.get("/trades")
def trades(request: Request, status: str | None = None, symbol: str | None = None,
           limit: int = Query(100, le=1000), offset: int = 0):
    rows, total = engine(request).repo.trades(status, symbol or None, limit, offset)
    return {"items": _clean(rows), "total": total}


@router.get("/trades/{client_order_id}/events")
def trade_events(client_order_id: str, request: Request):
    return engine(request).repo.order_events(client_order_id)


@router.get("/stats")
def stats(request: Request):
    e = engine(request)
    return _clean({"all_time": e.repo.trade_stats(), "today": e.today_stats(), "risk": e.risk.metrics(),
                   "daily": e.repo.daily_history(60)})


@router.get("/equity")
def equity(request: Request, hours: float = Query(24, gt=0, le=24 * 90)):
    since = datetime.now(timezone.utc) - timedelta(hours=hours)
    return engine(request).repo.equity_curve(since)


@router.get("/logs")
def logs(request: Request, limit: int = Query(200, le=2000), level: str | None = None, category: str | None = None):
    return engine(request).repo.logs(limit, level.upper() if level else None, category)


# ---------------------------------------------------------------- backtesting
class BacktestRequest(BaseModel):
    symbol: str = "EURUSD"
    timeframe: Literal["M1", "M5", "M15"] = "M1"
    bars: int = Field(2000, ge=300, le=20_000)
    initial_balance: float = Field(10_000, gt=0)
    commission_per_lot_side: float = Field(3.5, ge=0)
    spread_points: float | None = Field(None, ge=0)
    slippage_points: float = Field(0, ge=0)
    compare: bool = False
    strategies: list[str] | None = None
    settings: BotSettings | None = None


@router.post("/backtest")
def run_backtest(body: BacktestRequest, request: Request):
    e = engine(request)
    settings = (body.settings or e.settings).model_copy(deep=True)
    settings.trading.timeframe = body.timeframe
    symbol = body.symbol.strip()
    try:
        spec = e.c.symbol_spec(symbol)
        raw = e.c.rates(symbol, body.timeframe, body.bars)
    except (ConnectorError, KeyError) as exc:
        raise HTTPException(503, f"Cannot load history: {exc}") from exc
    if spec is None or raw.empty or len(raw) < 300:
        raise HTTPException(400, f"Not enough history for {symbol} {body.timeframe}")
    bt = Backtester(settings, spec, body.initial_balance, body.commission_per_lot_side, body.spread_points,
                    body.slippage_points)
    results = bt.compare(raw, body.strategies) if body.compare else [bt.run(raw)]
    out = []
    for res in results:
        run_id = e.repo.save_backtest(symbol=symbol, timeframe=body.timeframe, label=res.label or "backtest",
                                      params=_clean({"request": body.model_dump(mode="json", exclude={"settings"}),
                                                     "settings": res.params}),
                                      metrics=_clean(res.metrics), trades=_clean(res.trades[-2000:]),
                                      equity_curve=_clean(res.equity_curve[-3000:]))
        out.append({"id": run_id, "label": res.label or "backtest", "metrics": _clean(res.metrics)})
    e.log.info("backtest", f"Backtest {symbol} {body.timeframe} on {len(raw)} bars "
                           f"({'comparison of ' + str(len(results)) + ' configs' if body.compare else 'single run'})")
    return {"runs": out}


@router.get("/backtests")
def backtests(request: Request, limit: int = 50):
    return engine(request).repo.backtests(limit)


@router.get("/backtests/{run_id}")
def backtest_detail(run_id: int, request: Request):
    r = engine(request).repo.backtest(run_id)
    if not r:
        raise HTTPException(404, "backtest not found")
    return r
