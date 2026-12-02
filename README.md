# ScalpDesk — Automated MT5 Scalping Platform

Continuous automated scalping for MetaTrader 5: real-time analysis → signal → risk-checked execution →
position management (quick net-profit closing, SL, break-even, trailing, time exit) → immediately back to
analysis. FastAPI + Python engine, Next.js dashboard, SQLite/PostgreSQL storage, built-in backtester.

> **Starts in DEMO mode.** Real-money trading is impossible unless the server is started with
> `SCALPBOT_ALLOW_LIVE_TRADING=true`, a backtest has been run, the bot is stopped, and the user types the
> confirmation phrase in the dashboard. Trading involves risk of loss; nothing here guarantees profit.

Architecture, execution workflow, MT5 limitations and database schema: **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)**.

```
scalping-bot/
├── backend/            Python 3.11+ · FastAPI · engine · backtester · tests
│   ├── app/
│   │   ├── connectors/   base interface, mt5_connector.py, simulated.py
│   │   ├── market/       data engine (candles, ticks, specs)
│   │   ├── analysis/     indicators, market analyzer
│   │   ├── strategies/   9 strategies
│   │   ├── signals/      signal combiner + confidence
│   │   ├── trading/      planner, risk manager, execution, position manager, engine
│   │   ├── backtest/     backtester + metrics
│   │   ├── db/           SQLAlchemy models + repository
│   │   └── api/          REST routes + WebSocket
│   └── tests/            pytest suite (87 tests)
├── frontend/           Next.js 15 · TypeScript · Tailwind · TradingView Lightweight Charts
└── docs/
```

## Requirements

| Component | Needs |
|---|---|
| Backend with **real MT5** | Windows 10/11 (or Windows VPS), Python 3.11+, MetaTrader 5 terminal logged in to your broker, *Algo Trading* enabled |
| Backend with **simulator** | Any OS, Python 3.11+ |
| Dashboard | Node.js 18.18+ |

## 1. Backend

```bash
cd scalping-bot/backend
python -m venv .venv
# Windows: .venv\Scripts\activate      macOS/Linux: source .venv/bin/activate
pip install -r requirements-dev.txt     # installs MetaTrader5 automatically on Windows
cp .env.example .env                    # Windows: copy .env.example .env
```

Edit `.env`:

* **Simulator (default):** `SCALPBOT_BROKER=sim` — paper broker with live synthetic prices for
  EURUSD, GBPUSD, USDJPY, XAUUSD, BTCUSD.
* **MetaTrader 5:** `SCALPBOT_BROKER=mt5`. Open the MT5 terminal and log in to a **demo** account, enable
  *Tools → Options → Expert Advisors → Allow algorithmic trading* and the *Algo Trading* button.
  Leave `SCALPBOT_MT5_LOGIN/PASSWORD/SERVER` empty to use the account already logged in, or fill them to
  have the bot log in. Set `SCALPBOT_MT5_PATH` if the terminal is not in the default location.
* **PostgreSQL (optional):** `pip install "psycopg[binary]"` and
  `SCALPBOT_DATABASE_URL=postgresql+psycopg://user:pass@localhost:5432/scalpbot`.

Run the tests, then start the API (the engine thread starts with it; the bot itself stays STOPPED until
you press START):

```bash
pytest                    # 87 tests, ~1 min
python -m app             # http://127.0.0.1:8000  (docs: /docs, live feed: ws://127.0.0.1:8000/ws)
```

## 2. Dashboard

```bash
cd scalping-bot/frontend
npm install
npm run build && npm start      # http://localhost:3000   (or: npm run dev)
```

If the API is not on `http://127.0.0.1:8000`, set `NEXT_PUBLIC_API_URL` before building
(e.g. `NEXT_PUBLIC_API_URL=http://192.168.1.20:8000 npm run build`) and add the dashboard origin to
`SCALPBOT_CORS_ORIGINS`.

## 3. First run checklist

1. **Configuration** — symbols, timeframe (M1/M5/M15), lot or auto-lot, TP/SL unit and value, quick-profit
   target (net of costs), break-even/trailing/time exit, strategy mode, risk limits, sessions, news windows.
   *Save & apply*.
2. **Backtesting** — run with *Compare strategies* to see every strategy alone vs. your configuration
   (profit factor, win rate, max drawdown, avg win/loss, commissions, losing streaks).
3. **Market Analysis** — verify spreads, blockers and signals look sane for each symbol.
4. Choose **MANUAL** (approve each trade), **SEMI** (approve entries, automatic exits) or **FULL AUTO**,
   then **Start**. Watch **Live Trading** and the **Activity Log**.
5. **Stop** prevents new trades (open positions keep their broker SL/TP). **Close all** closes bot
   positions. **Emergency** = stop + close all.
6. Run on a demo account for an extended period before considering LIVE.

## Trading profiles (Configuration → Trading profile)

| Profile | Entry rule | Typical activity |
|---|---|---|
| Prudent | 2 strategies agree, confidence ≥ 60, all filters | few trades |
| Équilibré | all 9 strategies vote, 2 agree, confidence ≥ 50 | several per hour |
| Actif | 1 strategy with no opposition, confidence ≥ 40, all sessions, re-entry allowed | continuous |

Profiles keep your symbols, lots, TP/SL, quick profit and risk limits. More trades is not more profit:
each quick-profit win is small next to a stop loss, so costs weigh more as frequency rises — backtest each
profile on your broker's history. **Market Analysis → Why no trade** shows what blocked entries on recent bars.

## Key settings explained

| Setting | Meaning |
|---|---|
| TP / SL unit | `PIPS`, `POINTS`, `CURRENCY` (account money at the trade's volume), `BALANCE_PERCENT`, or `ATR` multiple (adapts across symbols; default SL 1.5 ATR, TP 2 ATR) |
| Quick profit min net | Close as soon as **net** P/L (spread already in price, + swap, + entry and estimated exit commission) ≥ target + buffer |
| Max lot | Hard cap; volume is never increased after losses (no martingale) |
| Per symbol positions | Default 1; no new trade on a symbol that has a losing position (no averaging down) |
| Allow re-entry same bar | Off by default: one entry per symbol per closed bar |
| Min confidence | Heuristic ranking of signal quality — **not** a win probability |

Pip convention: 10 points on 5/3-digit FX and on metals (XAUUSD pip = 0.10); otherwise 1 point.

## API summary

`GET /api/status` full snapshot · `POST /api/bot/{start|pause|stop|close-all|emergency-stop}` ·
`POST /api/bot/mode` · `POST /api/bot/account-mode` · `GET|PUT /api/settings` · `GET /api/positions` ·
`POST /api/positions/{ticket}/close` · `GET /api/signals/pending` · `POST /api/signals/{id}/approve|reject` ·
`GET /api/market/{symbol}/candles` · `GET /api/market/analysis` · `GET /api/trades` · `GET /api/stats` ·
`GET /api/equity` · `GET /api/logs` · `POST /api/backtest` · `GET /api/backtests[/{id}]` · `WS /ws`.
Interactive docs at `/docs`.

## Running continuously

* Windows: run `python -m app` as a service (e.g. NSSM) next to an MT5 terminal set to start at login, on a
  VPS close to your broker's server for latency.
* After a restart the bot restores its status, open positions and pending orders from the database and the
  broker. If it was RUNNING it resumes RUNNING (set `SCALPBOT_RESUME_AFTER_RESTART=false` to always come back STOPPED).
