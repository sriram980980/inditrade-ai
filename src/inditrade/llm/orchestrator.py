"""Event-driven LLM Trade Lifecycle Orchestrator.

Wakes the LLM ONLY on strategic checkpoints & material anomalies:
1. PRE_MARKET_SELECTION — selects 0..3 stocks max (or NO_TRADE if low confidence)
2. EVENT_INTERRUPT — NEWS_SHOCK, REGIME_SHIFT, DRAWDOWN_WARNING, CONSECUTIVE_LOSS
3. EOD_REVIEW — compact post-mortem & parameter suggestion

All normal 5-minute bar evaluations run purely algorithmically (0 LLM credits).
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Any

from inditrade.llm.governor import LLMGovernor
from inditrade.llm.providers import LLMProvider, MockQuantStrategist
from inditrade.models import (
    DailyTradingPlan,
    LLMCallRecord,
    NewsItem,
    SelectedStockPlan,
    Side,
    SymbolCandidate,
    TradingMode,
)
from inditrade.storage import Storage

SYSTEM_PROMPT = (
    "You are IndiTrade AI, a disciplined risk-first Indian equity (NSE MIS) intraday strategist. "
    "Return ONLY valid compact JSON. Capital preservation beats forced trades. "
    "You may pick 0 to 3 liquid stocks max per day or return should_trade=false. "
    "Never exceed risk limits; deterministic RiskEngine enforces hard caps."
)


class LLMOrchestrator:
    def __init__(
        self,
        provider: LLMProvider,
        governor: LLMGovernor,
        storage: Storage,
        max_stocks_per_day: int = 3,
        min_confidence: float = 0.70,
        available_strategies: list[str] | None = None,
    ):
        self.provider = provider
        self.fallback = MockQuantStrategist()
        self.governor = governor
        self.storage = storage
        self.max_stocks_per_day = max_stocks_per_day
        self.min_confidence = min_confidence
        self.available_strategies = available_strategies or [
            "orb_vwap",
            "vwap_pullback",
            "bb_squeeze_breakout",
            "supertrend_adx",
            "vwap_mean_reversion",
        ]

    def _invoke(
        self,
        trading_date: str,
        trigger_type: str,
        user_prompt: str,
        context: dict[str, Any],
        timestamp: str | None = None,
        sim_epoch_seconds: float | None = None,
    ) -> tuple[dict[str, Any], LLMCallRecord]:
        allowed, reason = self.governor.can_call(trading_date, trigger_type, sim_epoch_seconds)
        ts = timestamp or datetime.now().isoformat()

        if not allowed:
            # Budget/cooldown reached -> zero-cost deterministic fallback
            decision, _, _ = self.fallback.generate_json(SYSTEM_PROMPT, user_prompt, context)
            rec = LLMCallRecord(
                call_id=f"LLM-{uuid.uuid4().hex[:8].upper()}",
                trading_date=trading_date,
                timestamp=ts,
                trigger_type=trigger_type,
                provider="governor-skip",
                model="deterministic-fallback",
                prompt_tokens=0,
                completion_tokens=0,
                total_tokens=0,
                estimated_cost_usd=0.0,
                estimated_cost_inr=0.0,
                summary=f"LLM skipped ({reason}); used deterministic rule fallback.",
                decision_json=decision,
                cached_or_skipped=True,
            )
            self.storage.save_llm_call(rec)
            return decision, rec

        ck = self.governor.cache_key(trigger_type, user_prompt)
        cached = self.governor.get_cached(ck)
        if cached is not None:
            rec = LLMCallRecord(
                call_id=f"LLM-{uuid.uuid4().hex[:8].upper()}",
                trading_date=trading_date,
                timestamp=ts,
                trigger_type=trigger_type,
                provider="cache",
                model=self.provider.model,
                prompt_tokens=0,
                completion_tokens=0,
                total_tokens=0,
                estimated_cost_usd=0.0,
                estimated_cost_inr=0.0,
                summary="Served identical context from LLM cache (0 tokens).",
                decision_json=cached,
                cached_or_skipped=True,
            )
            self.storage.save_llm_call(rec)
            return cached, rec

        try:
            decision, p_tok, c_tok = self.provider.generate_json(SYSTEM_PROMPT, user_prompt, context)
            used_provider = self.provider.name
            used_model = self.provider.model
        except Exception as exc:
            # Never crash live/paper loop on transient LLM API failure
            decision, p_tok, c_tok = self.fallback.generate_json(SYSTEM_PROMPT, user_prompt, context)
            used_provider = f"fallback({self.provider.name}-err)"
            used_model = self.fallback.model
            self.storage.log_event(
                trading_date,
                "WARN",
                "LLM",
                f"LLM provider error on {trigger_type}; fell back safely: {exc}",
                timestamp=ts,
            )
            p_tok, c_tok = 0, 0

        total_tok = p_tok + c_tok
        cost_usd = self.governor.estimate_cost_usd(used_model, p_tok, c_tok)
        cost_inr = round(cost_usd * self.governor.usd_to_inr, 4)
        self.governor.put_cached(ck, decision)

        summary = str(
            decision.get("summary")
            or decision.get("no_trade_reason")
            or decision.get("reason")
            or f"bias={decision.get('market_bias', 'NA')} picks={len(decision.get('selected_stocks', []))}"
        )[:180]
        rec = LLMCallRecord(
            call_id=f"LLM-{uuid.uuid4().hex[:8].upper()}",
            trading_date=trading_date,
            timestamp=ts,
            trigger_type=trigger_type,
            provider=used_provider,
            model=used_model,
            prompt_tokens=p_tok,
            completion_tokens=c_tok,
            total_tokens=total_tok,
            estimated_cost_usd=cost_usd,
            estimated_cost_inr=cost_inr,
            summary=summary,
            decision_json=decision,
            cached_or_skipped=False,
        )
        self.storage.save_llm_call(rec)
        return decision, rec

    def create_daily_plan(
        self,
        trading_date: str,
        mode: TradingMode,
        equity_inr: float,
        candidates: list[SymbolCandidate],
        news: list[NewsItem],
        timestamp: str | None = None,
    ) -> DailyTradingPlan:
        mkt_news = [n for n in news if n.symbol == "MARKET"]
        mkt_sent = sum(n.sentiment for n in mkt_news) / len(mkt_news) if mkt_news else 0.0
        regime_hint = candidates[0].regime_hint.value if candidates else "CHOPPY_AVOID"

        # Ultra-compact digest to minimize prompt tokens
        compact_cands = [
            {
                "symbol": c.symbol,
                "sec": c.sector,
                "ltp": c.ltp,
                "gap%": c.gap_pct,
                "atr%": c.atr_pct,
                "rvol": c.rvol,
                "score": c.volatility_score,
                "sent": c.news_sentiment,
            }
            for c in candidates
        ]
        compact_news = [f"{n.symbol}:{n.sentiment:+.2f}:{n.headline[:60]}" for n in news[:4]]
        user_prompt = json.dumps(
            {
                "task": "PRE_MARKET_SELECTION",
                "date": trading_date,
                "equity_inr": round(equity_inr, 0),
                "regime_hint": regime_hint,
                "mkt_sentiment": round(mkt_sent, 2),
                "max_stocks": self.max_stocks_per_day,
                "min_confidence": self.min_confidence,
                "strategies": self.available_strategies,
                "candidates": compact_cands,
                "news": compact_news,
                "schema": "{market_bias,market_confidence,should_trade,no_trade_reason,selected_stocks:[{symbol,strategy_id,direction,confidence,entry_condition,stop_loss_atr_mult,target_r_mult,rationale,max_risk_pct}]}",
            },
            separators=(",", ":"),
        )
        context = {
            "task": "PRE_MARKET_SELECTION",
            "regime_hint": regime_hint,
            "market_sentiment": mkt_sent,
            "min_confidence": self.min_confidence,
            "max_stocks": self.max_stocks_per_day,
            "candidates": [c.model_dump() for c in candidates],
        }
        decision, rec = self._invoke(trading_date, "PRE_MARKET_SELECTION", user_prompt, context, timestamp=timestamp)

        valid_syms = {c.symbol for c in candidates}
        selected: list[SelectedStockPlan] = []
        for raw in decision.get("selected_stocks", [])[: self.max_stocks_per_day]:
            sym = str(raw.get("symbol", "")).upper()
            if sym not in valid_syms:
                continue
            strat = str(raw.get("strategy_id", "orb_vwap"))
            if strat not in self.available_strategies:
                strat = "orb_vwap"
            direction = Side.SELL if str(raw.get("direction", "BUY")).upper() == "SELL" else Side.BUY
            conf = max(0.0, min(1.0, float(raw.get("confidence", 0.0))))
            if conf < self.min_confidence:
                continue
            selected.append(
                SelectedStockPlan(
                    symbol=sym,
                    strategy_id=strat,
                    direction=direction,
                    confidence=round(conf, 2),
                    entry_condition=str(raw.get("entry_condition", "VWAP + momentum confirmation")),
                    stop_loss_atr_mult=max(0.7, min(2.5, float(raw.get("stop_loss_atr_mult", 1.2)))),
                    target_r_mult=max(1.6, min(3.5, float(raw.get("target_r_mult", 2.0)))),
                    rationale=str(raw.get("rationale", ""))[:180],
                    max_risk_pct=min(0.01, max(0.003, float(raw.get("max_risk_pct", 0.008)))),
                )
            )

        mkt_conf = max(0.0, min(1.0, float(decision.get("market_confidence", 0.0))))
        should_trade = bool(decision.get("should_trade", False)) and len(selected) > 0 and mkt_conf >= self.min_confidence
        no_trade_reason = "" if should_trade else str(decision.get("no_trade_reason") or "Confidence below threshold or no valid setups.")

        plan = DailyTradingPlan(
            trading_date=trading_date,
            mode=mode,
            market_bias=str(decision.get("market_bias", "AVOID")),
            market_confidence=round(mkt_conf, 2),
            should_trade=should_trade,
            no_trade_reason=no_trade_reason,
            selected_stocks=selected if should_trade else [],
            llm_provider=rec.provider,
            llm_tokens_used=rec.total_tokens,
            llm_cost_usd=rec.estimated_cost_usd,
            created_at=timestamp or datetime.now().isoformat(),
        )
        self.storage.save_daily_plan(plan)
        return plan

    def handle_event_interrupt(
        self,
        trading_date: str,
        trigger_type: str,
        details: dict[str, Any],
        timestamp: str | None = None,
        sim_epoch_seconds: float | None = None,
    ) -> dict[str, Any]:
        user_prompt = json.dumps(
            {
                "task": "EVENT_INTERRUPT",
                "trigger": trigger_type,
                "details": details,
                "allowed_actions": ["HOLD_AND_MONITOR", "TIGHTEN_STOPS", "FLATTEN_AFFECTED", "HALT_NEW_ENTRIES"],
            },
            separators=(",", ":"),
        )
        context = {"task": "EVENT_INTERRUPT", "trigger_type": trigger_type, **details}
        decision, rec = self._invoke(
            trading_date,
            trigger_type,
            user_prompt,
            context,
            timestamp=timestamp,
            sim_epoch_seconds=sim_epoch_seconds,
        )
        return {"decision": decision, "call": rec}

    def review_end_of_day(
        self,
        trading_date: str,
        metrics: dict[str, Any],
        timestamp: str | None = None,
    ) -> dict[str, Any]:
        user_prompt = json.dumps({"task": "EOD_REVIEW", **metrics}, separators=(",", ":"))
        context = {"task": "EOD_REVIEW", **metrics}
        decision, rec = self._invoke(trading_date, "EOD_REVIEW", user_prompt, context, timestamp=timestamp)
        return {"decision": decision, "call": rec}
