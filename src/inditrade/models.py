"""Typed domain models for IndiTrade AI."""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, Field


class TradingMode(str, Enum):
    PAPER = "PAPER"
    LIVE = "LIVE"


class MarketPhase(str, Enum):
    PRE_MARKET = "PRE_MARKET"
    OPENING_RANGE = "OPENING_RANGE"
    ACTIVE_TRADING = "ACTIVE_TRADING"
    NO_NEW_ENTRIES = "NO_NEW_ENTRIES"
    SQUARE_OFF = "SQUARE_OFF"
    POST_MARKET = "POST_MARKET"
    CLOSED = "CLOSED"


class MarketRegime(str, Enum):
    TRENDING_UP = "TRENDING_UP"
    TRENDING_DOWN = "TRENDING_DOWN"
    VOLATILE_BREAKOUT = "VOLATILE_BREAKOUT"
    MEAN_REVERTING = "MEAN_REVERTING"
    CHOPPY_AVOID = "CHOPPY_AVOID"


class Side(str, Enum):
    BUY = "BUY"
    SELL = "SELL"


class OrderStatus(str, Enum):
    PENDING = "PENDING"
    COMPLETE = "COMPLETE"
    REJECTED = "REJECTED"
    CANCELLED = "CANCELLED"


class TradeStatus(str, Enum):
    OPEN = "OPEN"
    CLOSED = "CLOSED"


class Candle(BaseModel):
    timestamp: str  # ISO 8601 IST string
    open: float
    high: float
    low: float
    close: float
    volume: int


class NewsItem(BaseModel):
    timestamp: str
    symbol: str  # Symbol or "MARKET"
    headline: str
    sentiment: float  # -1.0 (very bearish) to +1.0 (very bullish)
    impact: str  # "LOW", "MEDIUM", "HIGH"


class SymbolCandidate(BaseModel):
    symbol: str
    sector: str
    ltp: float
    prev_close: float
    gap_pct: float
    atr_pct: float
    rvol: float
    spread_bps: float
    beta: float
    circuit_pct: float
    distance_to_circuit_pct: float
    volatility_score: float
    news_sentiment: float = 0.0
    news_summary: str = ""
    regime_hint: MarketRegime = MarketRegime.CHOPPY_AVOID


class FeeBreakdown(BaseModel):
    turnover: float
    brokerage: float
    stt: float
    exchange_txn: float
    sebi_fee: float
    stamp_duty: float
    gst: float
    total_charges: float
    breakeven_points: float


class RiskMath(BaseModel):
    symbol: str
    side: Side
    entry_price: float
    stop_loss: float
    target_price: float
    quantity: int
    notional_value: float
    margin_required: float
    max_loss_gross_inr: float
    max_loss_net_inr: float
    max_profit_gross_inr: float
    max_profit_net_inr: float
    estimated_round_trip_charges_inr: float
    risk_reward_gross: float
    risk_reward_net: float
    risk_pct_of_equity: float
    approved: bool
    rejection_reason: str = ""


class SelectedStockPlan(BaseModel):
    symbol: str
    strategy_id: str
    direction: Side
    confidence: float
    entry_condition: str
    stop_loss_atr_mult: float = 1.2
    target_r_mult: float = 2.0
    rationale: str
    max_risk_pct: float = 0.008


class DailyTradingPlan(BaseModel):
    trading_date: str
    mode: TradingMode
    market_bias: str  # "BULLISH", "BEARISH", "NEUTRAL", "AVOID"
    market_confidence: float
    should_trade: bool
    no_trade_reason: str = ""
    selected_stocks: list[SelectedStockPlan] = Field(default_factory=list)
    llm_provider: str = "mock"
    llm_tokens_used: int = 0
    llm_cost_usd: float = 0.0
    created_at: str = Field(default_factory=lambda: datetime.now().isoformat())


class StrategySignal(BaseModel):
    symbol: str
    strategy_id: str
    side: Side
    entry_price: float
    stop_loss: float
    target_price: float
    confidence: float
    regime: MarketRegime
    reason: str
    indicators: dict[str, float] = Field(default_factory=dict)


class OrderRecord(BaseModel):
    order_id: str
    client_tag: str
    trading_date: str
    timestamp: str
    mode: TradingMode
    symbol: str
    side: Side
    quantity: int
    requested_price: float
    fill_price: float
    slippage_inr: float
    status: OrderStatus
    product: str = "MIS"
    strategy_id: str = ""
    reason: str = ""
    charges: float = 0.0
    broker_order_id: str = ""


class TradeRecord(BaseModel):
    trade_id: str
    trading_date: str
    mode: TradingMode
    symbol: str
    strategy_id: str
    direction: Side
    quantity: int
    entry_time: str
    entry_price: float
    stop_loss: float
    initial_stop_loss: float
    target_price: float
    exit_time: Optional[str] = None
    exit_price: Optional[float] = None
    exit_reason: str = ""
    gross_pnl_inr: float = 0.0
    total_charges_inr: float = 0.0
    net_pnl_inr: float = 0.0
    r_multiple: float = 0.0
    max_loss_planned_inr: float = 0.0
    max_profit_planned_inr: float = 0.0
    trailing_activated: bool = False
    status: TradeStatus = TradeStatus.OPEN
    entry_order_id: str = ""
    exit_order_id: str = ""


class CashFlowRecord(BaseModel):
    flow_id: str
    timestamp: str
    flow_type: str  # "DEPOSIT" or "WITHDRAWAL"
    amount_inr: float
    note: str = ""
    equity_after_inr: float = 0.0


class LLMCallRecord(BaseModel):
    call_id: str
    trading_date: str
    timestamp: str
    trigger_type: str
    provider: str
    model: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    estimated_cost_usd: float
    estimated_cost_inr: float
    summary: str
    decision_json: dict[str, Any] = Field(default_factory=dict)
    cached_or_skipped: bool = False


class EventRecord(BaseModel):
    event_id: str
    trading_date: str
    timestamp: str
    level: str  # "INFO", "WARN", "ALERT", "LLM", "TRADE", "RISK"
    category: str
    message: str
    payload: dict[str, Any] = Field(default_factory=dict)


class DailySummary(BaseModel):
    trading_date: str
    mode: TradingMode
    regime: str
    should_trade: bool
    no_trade_reason: str = ""
    starting_equity_inr: float
    ending_equity_inr: float
    gross_pnl_inr: float
    total_charges_inr: float
    net_pnl_inr: float
    trades_count: int
    wins: int
    losses: int
    llm_calls: int
    llm_tokens: int
    llm_cost_usd: float
    kill_switch_triggered: bool = False
    post_mortem: str = ""
    selected_symbols: list[str] = Field(default_factory=list)
