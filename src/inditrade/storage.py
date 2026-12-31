"""SQLite persistent ledger for IndiTrade AI."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from inditrade.models import (
    CashFlowRecord,
    DailySummary,
    DailyTradingPlan,
    EventRecord,
    LLMCallRecord,
    OrderRecord,
    TradeRecord,
    TradeStatus,
    TradingMode,
)


class Storage:
    """Thread-safe SQLite store for equity, cashflows, trades, plans, LLM calls, and audit events."""

    def __init__(self, db_path: Path, initial_capital_inr: float = 100000.0):
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()
        self._ensure_account_initialized(initial_capital_inr)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS account_state (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS cash_flows (
                    flow_id TEXT PRIMARY KEY,
                    timestamp TEXT NOT NULL,
                    flow_type TEXT NOT NULL,
                    amount_inr REAL NOT NULL,
                    note TEXT DEFAULT '',
                    equity_after_inr REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS daily_plans (
                    trading_date TEXT PRIMARY KEY,
                    mode TEXT NOT NULL,
                    should_trade INTEGER NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS orders (
                    order_id TEXT PRIMARY KEY,
                    trading_date TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    side TEXT NOT NULL,
                    quantity INTEGER NOT NULL,
                    fill_price REAL NOT NULL,
                    status TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS trades (
                    trade_id TEXT PRIMARY KEY,
                    trading_date TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    strategy_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    net_pnl_inr REAL NOT NULL DEFAULT 0.0,
                    payload_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS llm_calls (
                    call_id TEXT PRIMARY KEY,
                    trading_date TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    trigger_type TEXT NOT NULL,
                    total_tokens INTEGER NOT NULL,
                    estimated_cost_usd REAL NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS events (
                    event_id TEXT PRIMARY KEY,
                    trading_date TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    level TEXT NOT NULL,
                    category TEXT NOT NULL,
                    message TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS daily_summaries (
                    trading_date TEXT PRIMARY KEY,
                    mode TEXT NOT NULL,
                    net_pnl_inr REAL NOT NULL,
                    trades_count INTEGER NOT NULL,
                    payload_json TEXT NOT NULL
                );
                """
            )

    def _ensure_account_initialized(self, initial_capital_inr: float) -> None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT value FROM account_state WHERE key = 'equity_inr'"
            ).fetchone()
            if row is None:
                now = datetime.now().isoformat()
                conn.execute(
                    "INSERT INTO account_state (key, value) VALUES (?, ?)",
                    ("equity_inr", f"{initial_capital_inr:.2f}"),
                )
                conn.execute(
                    "INSERT INTO account_state (key, value) VALUES (?, ?)",
                    ("peak_equity_inr", f"{initial_capital_inr:.2f}"),
                )
                conn.execute(
                    "INSERT INTO account_state (key, value) VALUES (?, ?)",
                    ("kill_switch_active", "false"),
                )
                conn.execute(
                    "INSERT INTO account_state (key, value) VALUES (?, ?)",
                    ("human_live_approved", "false"),
                )
                conn.execute(
                    "INSERT INTO account_state (key, value) VALUES (?, ?)",
                    ("mode", TradingMode.PAPER.value),
                )
                flow_id = f"CF-{uuid.uuid4().hex[:8].upper()}"
                conn.execute(
                    "INSERT INTO cash_flows (flow_id, timestamp, flow_type, amount_inr, note, equity_after_inr) VALUES (?, ?, ?, ?, ?, ?)",
                    (flow_id, now, "DEPOSIT", initial_capital_inr, "Initial capital setup", initial_capital_inr),
                )

    def get_state(self, key: str, default: str = "") -> str:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT value FROM account_state WHERE key = ?", (key,)).fetchone()
            return row["value"] if row else default

    def set_state(self, key: str, value: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO account_state (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )

    def get_equity(self) -> float:
        return float(self.get_state("equity_inr", "100000.0"))

    def set_equity(self, amount: float) -> None:
        amount = round(max(0.0, amount), 2)
        self.set_state("equity_inr", f"{amount:.2f}")
        peak = float(self.get_state("peak_equity_inr", str(amount)))
        if amount > peak:
            self.set_state("peak_equity_inr", f"{amount:.2f}")

    def record_cash_flow(self, flow_type: str, amount_inr: float, note: str = "") -> CashFlowRecord:
        flow_type = flow_type.upper()
        if flow_type not in ("DEPOSIT", "WITHDRAWAL"):
            raise ValueError("flow_type must be DEPOSIT or WITHDRAWAL")
        if amount_inr <= 0:
            raise ValueError("amount_inr must be positive")
        with self._lock:
            equity = self.get_equity()
            if flow_type == "WITHDRAWAL" and amount_inr > equity:
                raise ValueError(f"Insufficient equity (₹{equity:,.2f}) for withdrawal of ₹{amount_inr:,.2f}")
            new_equity = equity + amount_inr if flow_type == "DEPOSIT" else equity - amount_inr
            self.set_equity(new_equity)
            # Adjust peak equity proportionally on cash inflow/outflow to avoid fake drawdown alerts
            peak = float(self.get_state("peak_equity_inr", str(new_equity)))
            adjusted_peak = max(new_equity, peak + (amount_inr if flow_type == "DEPOSIT" else -amount_inr))
            self.set_state("peak_equity_inr", f"{adjusted_peak:.2f}")
            rec = CashFlowRecord(
                flow_id=f"CF-{uuid.uuid4().hex[:8].upper()}",
                timestamp=datetime.now().isoformat(),
                flow_type=flow_type,
                amount_inr=round(amount_inr, 2),
                note=note or ("Capital deposit" if flow_type == "DEPOSIT" else "Capital withdrawal"),
                equity_after_inr=round(new_equity, 2),
            )
            with self._connect() as conn:
                conn.execute(
                    "INSERT INTO cash_flows (flow_id, timestamp, flow_type, amount_inr, note, equity_after_inr) VALUES (?, ?, ?, ?, ?, ?)",
                    (rec.flow_id, rec.timestamp, rec.flow_type, rec.amount_inr, rec.note, rec.equity_after_inr),
                )
            return rec

    def list_cash_flows(self, limit: int = 50) -> list[CashFlowRecord]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM cash_flows ORDER BY timestamp DESC LIMIT ?", (limit,)
            ).fetchall()
            return [CashFlowRecord(**dict(r)) for r in rows]

    def save_daily_plan(self, plan: DailyTradingPlan) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO daily_plans (trading_date, mode, should_trade, payload_json, created_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(trading_date) DO UPDATE SET payload_json=excluded.payload_json, should_trade=excluded.should_trade, mode=excluded.mode
                """,
                (plan.trading_date, plan.mode.value, 1 if plan.should_trade else 0, plan.model_dump_json(), plan.created_at),
            )

    def get_daily_plan(self, trading_date: str) -> Optional[DailyTradingPlan]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT payload_json FROM daily_plans WHERE trading_date = ?", (trading_date,)
            ).fetchone()
            return DailyTradingPlan.model_validate_json(row["payload_json"]) if row else None

    def get_latest_plan(self) -> Optional[DailyTradingPlan]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT payload_json FROM daily_plans ORDER BY trading_date DESC LIMIT 1"
            ).fetchone()
            return DailyTradingPlan.model_validate_json(row["payload_json"]) if row else None

    def save_order(self, order: OrderRecord) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO orders (order_id, trading_date, timestamp, mode, symbol, side, quantity, fill_price, status, payload_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(order_id) DO UPDATE SET status=excluded.status, fill_price=excluded.fill_price, payload_json=excluded.payload_json
                """,
                (
                    order.order_id,
                    order.trading_date,
                    order.timestamp,
                    order.mode.value,
                    order.symbol,
                    order.side.value,
                    order.quantity,
                    order.fill_price,
                    order.status.value,
                    order.model_dump_json(),
                ),
            )

    def list_orders(self, trading_date: str | None = None, limit: int = 100) -> list[OrderRecord]:
        with self._lock, self._connect() as conn:
            if trading_date:
                rows = conn.execute(
                    "SELECT payload_json FROM orders WHERE trading_date = ? ORDER BY timestamp DESC LIMIT ?",
                    (trading_date, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT payload_json FROM orders ORDER BY timestamp DESC LIMIT ?", (limit,)
                ).fetchall()
            return [OrderRecord.model_validate_json(r["payload_json"]) for r in rows]

    def save_trade(self, trade: TradeRecord) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO trades (trade_id, trading_date, mode, symbol, strategy_id, status, net_pnl_inr, payload_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(trade_id) DO UPDATE SET status=excluded.status, net_pnl_inr=excluded.net_pnl_inr, payload_json=excluded.payload_json
                """,
                (
                    trade.trade_id,
                    trade.trading_date,
                    trade.mode.value,
                    trade.symbol,
                    trade.strategy_id,
                    trade.status.value,
                    trade.net_pnl_inr,
                    trade.model_dump_json(),
                ),
            )

    def list_trades(
        self,
        trading_date: str | None = None,
        status: TradeStatus | None = None,
        mode: TradingMode | None = None,
        limit: int = 200,
    ) -> list[TradeRecord]:
        clauses: list[str] = []
        params: list[Any] = []
        if trading_date:
            clauses.append("trading_date = ?")
            params.append(trading_date)
        if status:
            clauses.append("status = ?")
            params.append(status.value)
        if mode:
            clauses.append("mode = ?")
            params.append(mode.value)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(limit)
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                f"SELECT payload_json FROM trades {where} ORDER BY trading_date DESC, rowid DESC LIMIT ?",
                params,
            ).fetchall()
            return [TradeRecord.model_validate_json(r["payload_json"]) for r in rows]

    def save_llm_call(self, rec: LLMCallRecord) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO llm_calls (call_id, trading_date, timestamp, trigger_type, total_tokens, estimated_cost_usd, payload_json)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rec.call_id,
                    rec.trading_date,
                    rec.timestamp,
                    rec.trigger_type,
                    rec.total_tokens,
                    rec.estimated_cost_usd,
                    rec.model_dump_json(),
                ),
            )

    def list_llm_calls(self, trading_date: str | None = None, limit: int = 100) -> list[LLMCallRecord]:
        with self._lock, self._connect() as conn:
            if trading_date:
                rows = conn.execute(
                    "SELECT payload_json FROM llm_calls WHERE trading_date = ? ORDER BY timestamp DESC LIMIT ?",
                    (trading_date, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT payload_json FROM llm_calls ORDER BY timestamp DESC LIMIT ?", (limit,)
                ).fetchall()
            return [LLMCallRecord.model_validate_json(r["payload_json"]) for r in rows]

    def get_llm_usage_for_date(self, trading_date: str) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                """
                SELECT COUNT(*) as calls,
                       COALESCE(SUM(total_tokens), 0) as tokens,
                       COALESCE(SUM(estimated_cost_usd), 0.0) as cost_usd
                FROM llm_calls WHERE trading_date = ?
                """,
                (trading_date,),
            ).fetchone()
            return {
                "calls": int(row["calls"]),
                "tokens": int(row["tokens"]),
                "cost_usd": round(float(row["cost_usd"]), 6),
            }

    def log_event(
        self,
        trading_date: str,
        level: str,
        category: str,
        message: str,
        payload: dict[str, Any] | None = None,
        timestamp: str | None = None,
    ) -> EventRecord:
        ev = EventRecord(
            event_id=f"EV-{uuid.uuid4().hex[:8].upper()}",
            trading_date=trading_date,
            timestamp=timestamp or datetime.now().isoformat(),
            level=level,
            category=category,
            message=message,
            payload=payload or {},
        )
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO events (event_id, trading_date, timestamp, level, category, message, payload_json) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (ev.event_id, ev.trading_date, ev.timestamp, ev.level, ev.category, ev.message, json.dumps(ev.payload)),
            )
        return ev

    def list_events(self, trading_date: str | None = None, limit: int = 120) -> list[EventRecord]:
        with self._lock, self._connect() as conn:
            if trading_date:
                rows = conn.execute(
                    "SELECT * FROM events WHERE trading_date = ? ORDER BY timestamp DESC LIMIT ?",
                    (trading_date, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM events ORDER BY timestamp DESC LIMIT ?", (limit,)
                ).fetchall()
            out = []
            for r in rows:
                out.append(
                    EventRecord(
                        event_id=r["event_id"],
                        trading_date=r["trading_date"],
                        timestamp=r["timestamp"],
                        level=r["level"],
                        category=r["category"],
                        message=r["message"],
                        payload=json.loads(r["payload_json"]),
                    )
                )
            return out

    def save_daily_summary(self, summary: DailySummary) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO daily_summaries (trading_date, mode, net_pnl_inr, trades_count, payload_json)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(trading_date) DO UPDATE SET payload_json=excluded.payload_json, net_pnl_inr=excluded.net_pnl_inr, trades_count=excluded.trades_count
                """,
                (summary.trading_date, summary.mode.value, summary.net_pnl_inr, summary.trades_count, summary.model_dump_json()),
            )

    def list_daily_summaries(self, mode: TradingMode | None = None, limit: int = 60) -> list[DailySummary]:
        with self._lock, self._connect() as conn:
            if mode:
                rows = conn.execute(
                    "SELECT payload_json FROM daily_summaries WHERE mode = ? ORDER BY trading_date DESC LIMIT ?",
                    (mode.value, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT payload_json FROM daily_summaries ORDER BY trading_date DESC LIMIT ?", (limit,)
                ).fetchall()
            return [DailySummary.model_validate_json(r["payload_json"]) for r in rows]

    def reset_paper_data(self, initial_capital_inr: float = 100000.0) -> None:
        """Reset all tables for a clean paper soak test."""
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                DELETE FROM account_state;
                DELETE FROM cash_flows;
                DELETE FROM daily_plans;
                DELETE FROM orders;
                DELETE FROM trades;
                DELETE FROM llm_calls;
                DELETE FROM events;
                DELETE FROM daily_summaries;
                """
            )
        self._ensure_account_initialized(initial_capital_inr)
