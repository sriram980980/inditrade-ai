"""LLM Token & Cost Governor — enforces strict low-credit budgets."""

from __future__ import annotations

import hashlib
from typing import Any

from inditrade.storage import Storage

# Approximate pricing USD per 1M tokens (input, output)
MODEL_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "mock": (0.0, 0.0),
    "gemini-2.5-flash": (0.15, 0.60),
    "gemini-2.0-flash": (0.10, 0.40),
    "gemini-2.5-pro": (1.25, 5.00),
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4.1-mini": (0.40, 1.60),
    "ollama": (0.0, 0.0),
}


class LLMGovernor:
    def __init__(
        self,
        storage: Storage,
        max_daily_calls: int = 10,
        max_daily_tokens: int = 25000,
        max_daily_cost_usd: float = 0.15,
        usd_to_inr: float = 85.0,
        allowed_triggers: list[str] | None = None,
        event_cooldown_seconds: int = 900,
    ):
        self.storage = storage
        self.max_daily_calls = max_daily_calls
        self.max_daily_tokens = max_daily_tokens
        self.max_daily_cost_usd = max_daily_cost_usd
        self.usd_to_inr = usd_to_inr
        self.allowed_triggers = set(
            allowed_triggers
            or [
                "PRE_MARKET_SELECTION",
                "NEWS_SHOCK",
                "REGIME_SHIFT",
                "DRAWDOWN_WARNING",
                "SLIPPAGE_ANOMALY",
                "CONSECUTIVE_LOSS",
                "EOD_REVIEW",
            ]
        )
        self.event_cooldown_seconds = event_cooldown_seconds
        self._last_trigger_ts: dict[str, float] = {}
        self._cache: dict[str, dict[str, Any]] = {}

    def estimate_cost_usd(self, model: str, prompt_tokens: int, completion_tokens: int) -> float:
        m = model.lower()
        in_price, out_price = MODEL_PRICING_PER_1M.get(m, (0.20, 0.80))
        if m.startswith("ollama"):
            return 0.0
        cost = (prompt_tokens / 1_000_000.0) * in_price + (completion_tokens / 1_000_000.0) * out_price
        return round(cost, 6)

    def can_call(
        self,
        trading_date: str,
        trigger_type: str,
        sim_epoch_seconds: float | None = None,
    ) -> tuple[bool, str]:
        if trigger_type not in self.allowed_triggers:
            return False, f"Trigger {trigger_type} not in allowed event whitelist"

        usage = self.storage.get_llm_usage_for_date(trading_date)
        if usage["calls"] >= self.max_daily_calls:
            return False, f"Daily LLM call cap reached ({usage['calls']}/{self.max_daily_calls})"
        if usage["tokens"] >= self.max_daily_tokens:
            return False, f"Daily LLM token cap reached ({usage['tokens']}/{self.max_daily_tokens})"
        if usage["cost_usd"] >= self.max_daily_cost_usd:
            return False, f"Daily LLM cost cap reached (${usage['cost_usd']:.4f}/${self.max_daily_cost_usd:.4f})"

        # Cooldown only applies to intraday anomaly triggers (not pre-market or EOD)
        if trigger_type not in ("PRE_MARKET_SELECTION", "EOD_REVIEW") and sim_epoch_seconds is not None:
            key = f"{trading_date}:{trigger_type}"
            last_ts = self._last_trigger_ts.get(key)
            if last_ts is not None and (sim_epoch_seconds - last_ts) < self.event_cooldown_seconds:
                return False, f"Cooldown active for {trigger_type}"
            self._last_trigger_ts[key] = sim_epoch_seconds

        return True, "OK"

    def cache_key(self, trigger_type: str, compact_payload: str) -> str:
        return hashlib.sha256(f"{trigger_type}:{compact_payload}".encode()).hexdigest()[:16]

    def get_cached(self, key: str) -> dict[str, Any] | None:
        return self._cache.get(key)

    def put_cached(self, key: str, value: dict[str, Any]) -> None:
        self._cache[key] = value

    def budget_status(self, trading_date: str) -> dict[str, Any]:
        usage = self.storage.get_llm_usage_for_date(trading_date)
        return {
            "trading_date": trading_date,
            "calls_used": usage["calls"],
            "calls_cap": self.max_daily_calls,
            "tokens_used": usage["tokens"],
            "tokens_cap": self.max_daily_tokens,
            "cost_usd": usage["cost_usd"],
            "cost_cap_usd": self.max_daily_cost_usd,
            "cost_inr": round(usage["cost_usd"] * self.usd_to_inr, 2),
            "utilization_pct": round(
                max(
                    (usage["calls"] / max(1, self.max_daily_calls)) * 100.0,
                    (usage["tokens"] / max(1, self.max_daily_tokens)) * 100.0,
                ),
                1,
            ),
        }
