"""Data access layer. Thread-safe: each method opens its own short-lived session."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from .models import (
    ActivityLog, BacktestRun, Base, Configuration, DailyStat, EquitySnapshot, KeyValue, OrderEvent, SignalRecord,
    Trade,
)


def as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def iso(dt: datetime | None) -> str | None:
    dt = as_utc(dt)
    return dt.isoformat() if dt else None


def trade_to_dict(t: Trade) -> dict:
    return {
        "id": t.id, "client_order_id": t.client_order_id, "ticket": t.ticket, "symbol": t.symbol, "side": t.side,
        "volume": t.volume, "entry_price": t.entry_price, "exit_price": t.exit_price, "sl": t.sl, "tp": t.tp,
        "initial_sl": t.initial_sl, "initial_tp": t.initial_tp, "open_time": iso(t.open_time),
        "close_time": iso(t.close_time), "profit": t.profit, "commission": t.commission, "swap": t.swap,
        "net_profit": t.net_profit, "strategy": t.strategy, "confidence": t.confidence, "signal_id": t.signal_id,
        "close_reason": t.close_reason, "status": t.status, "account_mode": t.account_mode,
        "execution_ms": t.execution_ms, "meta": t.meta or {},
        "duration_s": ((as_utc(t.close_time) - as_utc(t.open_time)).total_seconds()
                       if t.close_time and t.open_time else None),
    }


class Repository:
    def __init__(self, url: str):
        kwargs = {}
        if url.startswith("sqlite"):
            kwargs["connect_args"] = {"check_same_thread": False, "timeout": 30}
            if ":memory:" in url:
                kwargs["poolclass"] = StaticPool  # one shared in-memory database across threads
        self.engine = create_engine(url, pool_pre_ping=True, future=True, **kwargs)
        if url.startswith("sqlite"):
            @event.listens_for(self.engine, "connect")
            def _pragma(dbapi_conn, _):  # pragma: no cover - trivial
                cur = dbapi_conn.cursor()
                if ":memory:" not in url:
                    cur.execute("PRAGMA journal_mode=WAL")
                cur.execute("PRAGMA synchronous=NORMAL")
                cur.close()
        self._sessions = sessionmaker(self.engine, expire_on_commit=False)
        Base.metadata.create_all(self.engine)

    @contextmanager
    def session(self) -> Iterator[Session]:
        s = self._sessions()
        try:
            yield s
            s.commit()
        except Exception:
            s.rollback()
            raise
        finally:
            s.close()

    # ------------------------------------------------------------ configuration
    def active_config(self) -> dict | None:
        with self.session() as s:
            row = s.scalars(select(Configuration).where(Configuration.is_active.is_(True))
                            .order_by(Configuration.id.desc())).first()
            return row.data if row else None

    def save_config(self, data: dict, name: str = "default") -> None:
        with self.session() as s:
            for row in s.scalars(select(Configuration).where(Configuration.is_active.is_(True))):
                row.is_active = False
            s.add(Configuration(name=name, data=data, is_active=True))

    # ------------------------------------------------------------ key/value state
    def kv_get(self, key: str, default=None):
        with self.session() as s:
            row = s.get(KeyValue, key)
            return row.value.get("v", default) if row else default

    def kv_set(self, key: str, value) -> None:
        with self.session() as s:
            row = s.get(KeyValue, key)
            if row:
                row.value = {"v": value}
            else:
                s.add(KeyValue(key=key, value={"v": value}))

    # ------------------------------------------------------------ trades
    def create_trade(self, **fields) -> dict:
        with self.session() as s:
            t = Trade(**fields)
            s.add(t)
            s.flush()
            return trade_to_dict(t)

    def update_trade(self, client_order_id: str, **fields) -> dict | None:
        with self.session() as s:
            t = s.scalars(select(Trade).where(Trade.client_order_id == client_order_id)).first()
            if not t:
                return None
            for k, v in fields.items():
                setattr(t, k, v)
            s.flush()
            return trade_to_dict(t)

    def trade_by_ticket(self, ticket: int) -> dict | None:
        with self.session() as s:
            t = s.scalars(select(Trade).where(Trade.ticket == ticket).order_by(Trade.id.desc())).first()
            return trade_to_dict(t) if t else None

    def trade_by_client_id(self, cid: str) -> dict | None:
        with self.session() as s:
            t = s.scalars(select(Trade).where(Trade.client_order_id == cid)).first()
            return trade_to_dict(t) if t else None

    def open_trades(self) -> list[dict]:
        with self.session() as s:
            return [trade_to_dict(t) for t in s.scalars(select(Trade).where(Trade.status == "OPEN"))]

    def pending_trades(self) -> list[dict]:
        with self.session() as s:
            return [trade_to_dict(t) for t in s.scalars(select(Trade).where(Trade.status == "PENDING"))]

    def trades(self, status: str | None = None, symbol: str | None = None, limit: int = 100,
               offset: int = 0) -> tuple[list[dict], int]:
        with self.session() as s:
            q = select(Trade)
            cq = select(func.count(Trade.id))
            if status:
                q, cq = q.where(Trade.status == status), cq.where(Trade.status == status)
            if symbol:
                q, cq = q.where(Trade.symbol == symbol), cq.where(Trade.symbol == symbol)
            total = s.scalar(cq) or 0
            rows = s.scalars(q.order_by(Trade.id.desc()).offset(offset).limit(limit))
            return [trade_to_dict(t) for t in rows], total

    def closed_trades_since(self, since: datetime) -> list[dict]:
        with self.session() as s:
            q = select(Trade).where(Trade.status == "CLOSED", Trade.close_time >= since).order_by(Trade.close_time)
            return [trade_to_dict(t) for t in s.scalars(q)]

    def trade_stats(self, since: datetime | None = None) -> dict:
        with self.session() as s:
            q = select(Trade).where(Trade.status == "CLOSED")
            if since:
                q = q.where(Trade.close_time >= since)
            rows = list(s.scalars(q))
        wins = [t.net_profit for t in rows if t.net_profit > 0]
        losses = [t.net_profit for t in rows if t.net_profit <= 0]
        gp, gl = sum(wins), -sum(losses)
        return {
            "total_trades": len(rows), "winning_trades": len(wins), "losing_trades": len(losses),
            "win_rate": round(len(wins) / len(rows) * 100, 2) if rows else 0.0,
            "gross_profit": round(gp, 2), "gross_loss": round(gl, 2), "net_profit": round(gp - gl, 2),
            "profit_factor": round(gp / gl, 2) if gl else (None if not gp else float("inf")),
            "commissions": round(sum(t.commission for t in rows), 2),
            "avg_win": round(gp / len(wins), 2) if wins else 0.0,
            "avg_loss": round(-gl / len(losses), 2) if losses else 0.0,
        }

    # ------------------------------------------------------------ order events
    def log_order_event(self, **fields) -> None:
        with self.session() as s:
            s.add(OrderEvent(**fields))

    def order_events(self, client_order_id: str | None = None, limit: int = 100) -> list[dict]:
        with self.session() as s:
            q = select(OrderEvent)
            if client_order_id:
                q = q.where(OrderEvent.client_order_id == client_order_id)
            rows = s.scalars(q.order_by(OrderEvent.id.desc()).limit(limit))
            return [{"id": r.id, "client_order_id": r.client_order_id, "action": r.action, "attempt": r.attempt,
                     "ticket": r.ticket, "retcode": r.retcode, "success": r.success, "message": r.message,
                     "request": r.request, "latency_ms": r.latency_ms, "created_at": iso(r.created_at)} for r in rows]

    # ------------------------------------------------------------ signals
    def save_signal(self, sig: dict, status: str, reason: str = "") -> None:
        with self.session() as s:
            row = s.get(SignalRecord, sig["id"])
            if row:
                row.status, row.status_reason = status, reason
                return
            s.add(SignalRecord(id=sig["id"], symbol=sig["symbol"], timeframe=sig["timeframe"],
                               direction=sig["direction"], confidence=sig["confidence"],
                               strategies=sig["strategies"], reasons=sig["reasons"], context=sig.get("context", {}),
                               status=status, status_reason=reason, price=sig["price"], bar_time=sig["bar_time"]))

    def signals(self, limit: int = 100, status: str | None = None) -> list[dict]:
        with self.session() as s:
            q = select(SignalRecord)
            if status:
                q = q.where(SignalRecord.status == status)
            rows = s.scalars(q.order_by(SignalRecord.created_at.desc()).limit(limit))
            return [{"id": r.id, "symbol": r.symbol, "timeframe": r.timeframe, "direction": r.direction,
                     "confidence": r.confidence, "strategies": r.strategies, "reasons": r.reasons,
                     "status": r.status, "status_reason": r.status_reason, "price": r.price,
                     "created_at": iso(r.created_at)} for r in rows]

    # ------------------------------------------------------------ equity / daily
    def add_equity_snapshot(self, **fields) -> None:
        with self.session() as s:
            s.add(EquitySnapshot(**fields))

    def equity_curve(self, since: datetime, max_points: int = 2000) -> list[dict]:
        with self.session() as s:
            rows = list(s.scalars(select(EquitySnapshot).where(EquitySnapshot.ts >= since)
                                  .order_by(EquitySnapshot.ts)))
        step = max(1, len(rows) // max_points)
        return [{"ts": iso(r.ts), "balance": r.balance, "equity": r.equity, "margin": r.margin,
                 "open_positions": r.open_positions} for r in rows[::step]]

    def upsert_daily(self, day: str, **fields) -> dict:
        with self.session() as s:
            row = s.get(DailyStat, day)
            if not row:
                row = DailyStat(day=day)
                s.add(row)
            for k, v in fields.items():
                setattr(row, k, v)
            s.flush()
            return {c.name: getattr(row, c.name) for c in DailyStat.__table__.columns}

    def daily(self, day: str) -> dict | None:
        with self.session() as s:
            row = s.get(DailyStat, day)
            return {c.name: getattr(row, c.name) for c in DailyStat.__table__.columns} if row else None

    def daily_history(self, days: int = 30) -> list[dict]:
        with self.session() as s:
            rows = s.scalars(select(DailyStat).order_by(DailyStat.day.desc()).limit(days))
            return [{c.name: getattr(r, c.name) for c in DailyStat.__table__.columns} for r in rows]

    # ------------------------------------------------------------ logs
    def add_log(self, level: str, category: str, message: str, data: dict | None = None) -> dict:
        with self.session() as s:
            row = ActivityLog(level=level, category=category, message=message, data=data or {})
            s.add(row)
            s.flush()
            return {"id": row.id, "ts": iso(row.ts), "level": level, "category": category, "message": message,
                    "data": data or {}}

    def logs(self, limit: int = 200, level: str | None = None, category: str | None = None) -> list[dict]:
        with self.session() as s:
            q = select(ActivityLog)
            if level:
                q = q.where(ActivityLog.level == level)
            if category:
                q = q.where(ActivityLog.category == category)
            rows = s.scalars(q.order_by(ActivityLog.id.desc()).limit(limit))
            return [{"id": r.id, "ts": iso(r.ts), "level": r.level, "category": r.category, "message": r.message,
                     "data": r.data} for r in rows]

    def prune(self, keep_days: int = 30) -> None:
        cutoff = datetime.now(timezone.utc) - timedelta(days=keep_days)
        with self.session() as s:
            s.query(ActivityLog).filter(ActivityLog.ts < cutoff).delete()
            s.query(EquitySnapshot).filter(EquitySnapshot.ts < cutoff).delete()

    # ------------------------------------------------------------ backtests
    def save_backtest(self, **fields) -> int:
        with self.session() as s:
            row = BacktestRun(**fields)
            s.add(row)
            s.flush()
            return row.id

    def backtests(self, limit: int = 50) -> list[dict]:
        with self.session() as s:
            rows = s.scalars(select(BacktestRun).order_by(BacktestRun.id.desc()).limit(limit))
            return [{"id": r.id, "created_at": iso(r.created_at), "symbol": r.symbol, "timeframe": r.timeframe,
                     "label": r.label, "metrics": r.metrics} for r in rows]

    def backtest(self, run_id: int) -> dict | None:
        with self.session() as s:
            r = s.get(BacktestRun, run_id)
            if not r:
                return None
            return {"id": r.id, "created_at": iso(r.created_at), "symbol": r.symbol, "timeframe": r.timeframe,
                    "label": r.label, "params": r.params, "metrics": r.metrics, "trades": r.trades,
                    "equity_curve": r.equity_curve}

    def backtest_count(self) -> int:
        with self.session() as s:
            return s.scalar(select(func.count(BacktestRun.id))) or 0
