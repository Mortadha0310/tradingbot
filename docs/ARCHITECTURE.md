# ScalpDesk — Architecture & Design

## 1. Proposed architecture

```
┌──────────────────────────── Next.js dashboard (TypeScript + Tailwind) ─────────────────────────────┐
│ Overview · Live Trading · Market Analysis · Backtesting · History · Configuration · Activity Log   │
│ REST (fetch)  ◄──────────────────────────────►  WebSocket /ws (snapshot every cycle + events)     │
└───────────────────────────────────────────────┬────────────────────────────────────────────────────┘
                                                │
┌────────────────────────────── FastAPI backend (Python) ────────────────────────────────────────────┐
│ api/routes.py  api/ws.py            core/events.py (thread-safe EventBus + ActivityLogger)          │
│        │                                     ▲                                                     │
│        ▼                                     │ publish                                              │
│ ┌──────────────────────────── trading/engine.py — TradingEngine (own thread) ───────────────────┐ │
│ │ market/data_engine.py      candles + indicators cache, ticks, symbol specs                      │ │
│ │ analysis/indicators.py     EMA, RSI, MACD, Bollinger, ATR, ADX, VWAP, ROC, Donchian, pivots     │ │
│ │ analysis/market_analyzer   trend, volatility, momentum, spread, liquidity, S/R, structure,      │ │
│ │                            reversal risk, session, news windows → MarketContext + blockers      │ │
│ │ strategies/library.py      9 independent strategies → Vote(direction, strength, reason)          │ │
│ │ signals/generator.py       SINGLE / COMBINED / CONFIRMATION / AUTO → Signal + confidence         │ │
│ │ trading/planner.py         volume, SL, TP (points/pips/currency/%/ATR), broker min stops         │ │
│ │ trading/risk_manager.py    hard limits, suspensions, margin, no martingale / averaging down      │ │
│ │ trading/execution.py       idempotent order sending, verification, retries, close dedup         │ │
│ │ trading/position_manager   broker sync, quick net-profit close, BE, trailing, time exit          │ │
│ └───────────────────────────────────────────────────────────────────────────────────────────────┘ │
│ backtest/backtester.py   same analyzer / strategies / planner / exit rules, bar by bar              │
│ db/ (SQLAlchemy)         SQLite default, PostgreSQL via URL                                         │
│ connectors/              BrokerConnector interface → MT5Connector | SimulatedBroker                 │
└───────────────────────────────────────────────┬────────────────────────────────────────────────────┘
                                                │ IPC (MetaTrader5 Python package, Windows)
                                       MetaTrader 5 terminal ── broker trade server
```

Design principles:

* **One broker interface.** Nothing outside `connectors/` imports `MetaTrader5`. The simulator implements
  the same interface (variable spread, commissions, margin, stop levels, SL/TP, deal history, market hours,
  failure injection), so the whole platform runs and is tested on any OS.
* **Single trading thread.** The engine runs in one thread; API commands take the same lock, so a
  "close all" can never interleave with an order the loop is sending. The MT5 package is not thread-safe;
  the connector additionally serialises every call.
* **Pure, shared decision code.** Strategies, the signal combiner, the trade planner and exit rules are
  stateless functions used identically by the live engine and the backtester.
* **Broker is the source of truth.** Every cycle reconciles the trade journal with real positions and deal
  history; state survives restarts.

## 2. Trading execution workflow

Each cycle (default every 1000 ms, and *immediately* again after any position closes):

1. **Connection** — verify the terminal is connected; otherwise reconnect with exponential back-off
   (1 s → 30 s). On reconnect: re-sync positions, resolve orders left `PENDING` by a crash.
2. **Account & risk** — read balance/equity/margin; roll the trading day; update peak equity, daily P/L
   (equity-based, includes floating), drawdown. Breaches suspend new entries.
3. **Synchronise** — compare bot positions (magic number) with the journal. Unknown bot positions are
   adopted; vanished positions are finalised from deal history (exit price, profit, commission, swap,
   reason: SL / TP / trailing / quick profit / time exit / manual / external).
4. **Manage positions** (SEMI & FULL AUTO, while not STOPPED) —
   *quick profit*: `net = profit + swap + entry commission + estimated exit commission`; close when
   `net ≥ target + buffer`. Then time exit, then break-even / trailing SL (only ever tightened, clamped to
   the broker stop level). A successful close triggers an immediate re-sync so the slot is free at once.
5. **Analyse each symbol** — closed bars only (no repainting). Bar-level analysis and all strategy votes are
   computed once per new bar and cached; spread, session, news windows, blockers and the quality score are
   refreshed on every tick.
6. **Signal** — votes are combined according to the strategy mode; a confidence score is computed; signals
   below the minimum, or with any market blocker, are not tradable.
7. **Plan** — volume (fixed or risk-based, capped), SL/TP prices from the configured unit, widened to the
   broker's minimum stop distance; risk amount and reward/risk computed.
8. **Risk checks** — suspension, max positions (total/per symbol), max trades/day, no averaging into a
   losing position, spread limit, max risk per trade, remaining daily loss budget, free margin and projected
   margin level, AutoTrading permission, DEMO/LIVE account safety.
9. **Execute** — FULL AUTO sends the order; MANUAL / SEMI queue it for approval (with expiry).
   One entry per symbol per closed bar unless re-entry is enabled.
10. **Persist & publish** — equity snapshot (30 s), daily statistics, activity log, WebSocket snapshot.

### Order idempotency (no duplicate orders)

1. A trade row is written as `PENDING` with a unique client id **before** sending.
2. The MT5 comment carries `SB:<client id>`, plus the bot magic number.
3. If `order_send` times out, returns `None`, or the connection drops, the outcome is *unknown*: the executor
   reconnects if needed and searches open positions (and recent deals) for the client id — with a fallback
   match on symbol/side/volume/time for brokers that rewrite comments. Only when the broker confirms nothing
   was filled is the order retried. Requotes / price changes are retried with a fresh price.
4. After a crash, `PENDING` rows are resolved against the broker on the next connection.
5. Closes are de-duplicated per ticket; a failed close is re-verified (the position may already be gone).

### Operating modes

| Mode | New positions | Position management |
|---|---|---|
| MANUAL | user approves each signal | none automatic (broker SL/TP stay active), user closes |
| SEMI_AUTO | user approves each signal | automatic (quick profit, BE, trailing, time exit) |
| FULL_AUTO | automatic | automatic |

Bot status: **RUNNING** (full cycle) · **PAUSED** (manage only, no new trades) · **STOPPED** (no new trades,
no automatic management; broker-side SL/TP remain). **Close all** and **Emergency stop** (stop + close all)
are separate controls.

## 3. Technical limitations of MetaTrader 5 (and how they are handled)

| Limitation | Handling |
|---|---|
| The `MetaTrader5` package is **Windows-only** and needs a running, logged-in terminal | Run the backend on Windows (or a Windows VPS). The simulator covers development/testing elsewhere |
| Not thread-safe; one terminal per process | All calls serialised behind a lock in a single engine thread |
| `order_send` can return `None` / time out with unknown outcome | Verification-before-retry (see idempotency) |
| No push events — polling only | 200 ms–60 s configurable loop; immediate re-cycle after closes |
| Timestamps are in **trade-server time** (often UTC+2/+3) | Offset auto-detected from fresh quotes; all connector output normalised to UTC |
| Commission is not on `positions_get` | Read from entry deals (`history_deals_get(position=…)`) and cached; exit commission estimated as equal |
| Deal history can lag a few hundred ms after a close | Finalisation retried for up to 15 cycles |
| Filling modes differ per symbol/broker (FOK/IOC/RETURN) | Chosen from `symbol_info().filling_mode` |
| Minimum stop distance (`trade_stops_level`) and freeze level | SL/TP widened to the minimum; modifications skipped inside the freeze level |
| Volume min/max/step per symbol | Volume floored to step, clamped, rejected below minimum |
| No market-hours API | Closed when trading is disabled or quotes stop updating for 5 min (wall-clock) |
| **No economic-calendar / news API** in the Python package | Configurable news blackout windows + abnormal-volatility detection |
| "Algo Trading" must be enabled in the terminal | Checked via `account_info().trade_expert`; trades refused otherwise |
| Netting accounts merge same-symbol positions | Designed for hedging accounts; with netting keep *max positions per symbol = 1* |
| Comments may be truncated/overwritten by some brokers | 31-char limit respected; fallback fill matching |

## 4. Database structure

SQLAlchemy models (`backend/app/db/models.py`); SQLite by default, PostgreSQL by setting
`SCALPBOT_DATABASE_URL`. Tables are created automatically.

| Table | Purpose | Key columns |
|---|---|---|
| `configurations` | versioned bot settings (JSON); one active row | `data`, `is_active`, `created_at` |
| `trades` | full trade journal | `client_order_id` (unique), `ticket`, `symbol`, `side`, `volume`, `entry_price`, `exit_price`, `sl`, `tp`, `initial_sl/tp`, `open_time`, `close_time`, `profit`, `commission`, `swap`, `net_profit`, `strategy`, `confidence`, `signal_id`, `close_reason`, `status` (PENDING/OPEN/CLOSED/FAILED), `account_mode`, `execution_ms`, `meta` |
| `order_events` | audit trail of every broker request | `client_order_id`, `action` (OPEN/CLOSE/MODIFY), `attempt`, `retcode`, `success`, `message`, `request`, `latency_ms` |
| `signals` | every actionable signal and its outcome | `direction`, `confidence`, `strategies`, `reasons`, `context`, `status` (EXECUTED/REJECTED/PENDING_APPROVAL/DECLINED/EXPIRED/FAILED), `status_reason` |
| `equity_snapshots` | equity curve | `ts`, `balance`, `equity`, `margin`, `free_margin`, `open_positions` |
| `daily_stats` | per-day performance | `day`, `trades`, `wins`, `losses`, `gross_profit`, `gross_loss`, `commissions`, `net_profit`, `start_balance`, `peak_equity`, `max_drawdown_pct` |
| `activity_logs` | every bot action | `ts`, `level`, `category`, `message`, `data` |
| `backtest_runs` | backtest results | `symbol`, `timeframe`, `label`, `params`, `metrics`, `trades`, `equity_curve` |
| `kv_state` | persistent engine state | `risk_state` (day counters, peak equity, suspension), `bot_status` |

## 5. Strategies

| Name | Idea | Preferred regime |
|---|---|---|
| `ema_cross` | EMA 9 crosses EMA 21, close confirms | trending |
| `rsi_momentum` | RSI crosses 50 with slope / leaves 30–70 extremes | trending, ranging |
| `macd` | MACD/signal cross with expanding histogram | trending |
| `bollinger` | close back inside after piercing a band | ranging, quiet |
| `vwap` | rejection of / reclaim of session VWAP | trending, ranging |
| `price_action` | engulfing candles, pin bars | all |
| `support_resistance` | bounce off swing levels or decisive breakout | ranging, trending |
| `momentum` | consecutive directional closes, ROC in ATR | trending, volatile |
| `volatility_breakout` | Bollinger squeeze + Donchian breakout with ATR expansion | quiet, volatile |

**Confidence score** (0–100) = 50 % agreement (average strength + breadth of supporting strategies)
+ 25 % market quality + 25 % trend/structure alignment, minus penalties for opposing votes, reversal risk
against the trade and an opposing S/R level within 0.5 ATR. It ranks setups; **it is not a probability of
profit.**

## 6. Backtesting conventions

Signals on bar close, entries at the next bar's open; bar prices are bid (ask = bid + spread);
when a bar touches both the SL and a profit exit, the SL is assumed first; commission per lot per side and
optional slippage on every fill; daily-loss or consecutive-loss breaches halt trading for the rest of that
day. Intrabar path is unknown, so results on M1 are approximations — confirm on a demo account.

## 7. Honest expectations

Quick-profit scalping produces many small wins and fewer, larger losses (with defaults: ~$0.20 net wins vs.
a 1.5 ATR stop). Profitability therefore depends on a high win rate *after costs*, and spread + commission
are a large fraction of each target. The simulator's prices are random-walk based with regime switching —
results on it say nothing about real markets. Use backtests on real broker history and an extended demo
period before considering LIVE mode.
