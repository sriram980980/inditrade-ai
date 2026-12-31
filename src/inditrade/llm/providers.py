"""Provider-agnostic LLM adapters (Gemini REST, OpenAI-compatible, Ollama, Mock)."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from abc import ABC, abstractmethod
from typing import Any


def _approx_tokens(text: str) -> int:
    return max(1, int(len(text) / 3.8))


class LLMProvider(ABC):
    name: str
    model: str

    @abstractmethod
    def generate_json(self, system_prompt: str, user_prompt: str, context: dict[str, Any]) -> tuple[dict[str, Any], int, int]:
        """Returns (parsed_json_dict, prompt_tokens, completion_tokens)."""


class MockQuantStrategist(LLMProvider):
    """Zero-cost deterministic strategic agent for offline paper soak tests & fallback."""

    name = "mock"
    model = "quant-fallback-v1"

    def generate_json(
        self, system_prompt: str, user_prompt: str, context: dict[str, Any]
    ) -> tuple[dict[str, Any], int, int]:
        task = context.get("task", "")
        prompt_toks = _approx_tokens(system_prompt + user_prompt)

        if task == "PRE_MARKET_SELECTION":
            candidates = context.get("candidates", [])
            regime = context.get("regime_hint", "CHOPPY_AVOID")
            mkt_sent = float(context.get("market_sentiment", 0.0))
            min_conf = float(context.get("min_confidence", 0.70))

            if regime == "CHOPPY_AVOID" or not candidates:
                out = {
                    "market_bias": "AVOID",
                    "market_confidence": 0.42,
                    "should_trade": False,
                    "no_trade_reason": "Choppy/indecisive pre-market regime with low directional conviction. Preserving capital.",
                    "selected_stocks": [],
                }
            else:
                if regime == "TRENDING_UP":
                    bias = "BULLISH"
                    mkt_conf = min(0.88, 0.74 + max(0.0, mkt_sent) * 0.16)
                    strat_pool = ["orb_vwap", "vwap_pullback"]
                    default_dir = "BUY"
                elif regime == "TRENDING_DOWN":
                    bias = "BEARISH"
                    mkt_conf = min(0.88, 0.74 + max(0.0, -mkt_sent) * 0.16)
                    strat_pool = ["orb_vwap", "vwap_pullback"]
                    default_dir = "SELL"
                elif regime == "VOLATILE_BREAKOUT":
                    bias = "NEUTRAL"
                    mkt_conf = 0.79
                    strat_pool = ["bb_squeeze_breakout", "orb_vwap"]
                    default_dir = "BUY" if mkt_sent >= 0 else "SELL"
                else:  # MEAN_REVERTING
                    bias = "NEUTRAL"
                    mkt_conf = 0.74
                    strat_pool = ["vwap_mean_reversion"]
                    default_dir = "BUY"

                if mkt_conf < min_conf:
                    out = {
                        "market_bias": bias,
                        "market_confidence": round(mkt_conf, 2),
                        "should_trade": False,
                        "no_trade_reason": f"Market confidence {mkt_conf:.2f} below gate {min_conf:.2f}.",
                        "selected_stocks": [],
                    }
                else:
                    picks = []
                    max_picks = int(context.get("max_stocks", 3))
                    # Pick 1 to 3 highest-scoring stocks based on conviction
                    target_n = min(max_picks, 3 if mkt_conf >= 0.79 else 2)
                    for idx, c in enumerate(candidates[:target_n]):
                        sym_sent = float(c.get("news_sentiment", 0.0))
                        direction = default_dir
                        if regime == "VOLATILE_BREAKOUT":
                            direction = "BUY" if (sym_sent >= 0 or c.get("gap_pct", 0.0) >= 0) else "SELL"
                        strat_id = strat_pool[idx % len(strat_pool)]
                        conf = round(min(0.90, mkt_conf + (0.04 if abs(sym_sent) > 0.35 else 0.0)), 2)
                        picks.append(
                            {
                                "symbol": c["symbol"],
                                "strategy_id": strat_id,
                                "direction": direction,
                                "confidence": conf,
                                "entry_condition": f"Execute {strat_id} {direction} aligned with VWAP & volume confirmation",
                                "stop_loss_atr_mult": 1.2 if "orb" in strat_id or "squeeze" in strat_id else 1.0,
                                "target_r_mult": 2.2 if regime != "MEAN_REVERTING" else 1.7,
                                "rationale": f"VolScore={c['volatility_score']}, ATR={c['atr_pct']}%, RVOL={c['rvol']}x, Sent={sym_sent:+.2f}",
                                "max_risk_pct": 0.008,
                            }
                        )
                    out = {
                        "market_bias": bias,
                        "market_confidence": round(mkt_conf, 2),
                        "should_trade": len(picks) > 0,
                        "no_trade_reason": "",
                        "selected_stocks": picks,
                    }

        elif task == "EVENT_INTERRUPT":
            trigger = context.get("trigger_type", "")
            sent = float(context.get("sentiment", 0.0))
            if trigger == "NEWS_SHOCK" and abs(sent) >= 0.65:
                out = {
                    "action": "FLATTEN_AFFECTED",
                    "confidence": 0.84,
                    "reason": "High-impact intraday news shock detected; tighten/flatten affected position and pause new entries on symbol.",
                }
            elif trigger in ("DRAWDOWN_WARNING", "CONSECUTIVE_LOSS"):
                out = {
                    "action": "HALT_NEW_ENTRIES",
                    "confidence": 0.88,
                    "reason": f"{trigger} fired; protect capital by halting additional entries for the session.",
                }
            elif trigger == "REGIME_SHIFT":
                out = {
                    "action": "TIGHTEN_STOPS",
                    "confidence": 0.76,
                    "reason": "Regime shift detected mid-session; tighten trailing stops on open positions.",
                }
            else:
                out = {
                    "action": "HOLD_AND_MONITOR",
                    "confidence": 0.72,
                    "reason": "Event within normal tolerance; continue algorithmic execution.",
                }

        elif task == "EOD_REVIEW":
            net_pnl = float(context.get("net_pnl_inr", 0.0))
            charges = float(context.get("total_charges_inr", 0.0))
            trades = int(context.get("trades_count", 0))
            wins = int(context.get("wins", 0))
            if trades == 0:
                note = "Disciplined NO_TRADE session preserved capital in unfavorable tape."
                tweak = "No parameter change required; keep confidence gate firm."
            elif net_pnl > 0:
                note = f"Profitable session (+₹{net_pnl:,.2f} net after ₹{charges:,.2f} Zerodha fees across {trades} trades, {wins} wins)."
                tweak = "Current strategy thresholds aligned with regime; maintain position sizing."
            else:
                note = f"Controlled drawdown day (₹{net_pnl:,.2f} net after ₹{charges:,.2f} fees across {trades} trades). Risk caps honored."
                tweak = "Consider reviewing RVOL threshold (+0.10) if whipsaw stops repeat across 5+ days."
            out = {
                "summary": note,
                "parameter_suggestion": tweak,
                "regime_assessment": context.get("regime", "UNKNOWN"),
            }
        else:
            out = {"action": "HOLD_AND_MONITOR", "reason": "Default mock response"}

        comp_toks = _approx_tokens(json.dumps(out))
        return out, prompt_toks, comp_toks


class GeminiRESTProvider(LLMProvider):
    """Lightweight Gemini REST provider (zero SDK dependency, low-cost Flash models)."""

    name = "gemini"

    def __init__(self, api_key: str, model: str = "gemini-2.5-flash"):
        self.api_key = api_key
        self.model = model

    def generate_json(
        self, system_prompt: str, user_prompt: str, context: dict[str, Any]
    ) -> tuple[dict[str, Any], int, int]:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent?key={self.api_key}"
        payload = {
            "system_instruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"parts": [{"text": user_prompt}]}],
            "generationConfig": {
                "temperature": 0.15,
                "responseMimeType": "application/json",
                "maxOutputTokens": 650,
            },
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=25) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        text = body["candidates"][0]["content"]["parts"][0]["text"]
        usage = body.get("usageMetadata", {})
        p_tok = int(usage.get("promptTokenCount", _approx_tokens(system_prompt + user_prompt)))
        c_tok = int(usage.get("candidatesTokenCount", _approx_tokens(text)))
        return json.loads(text), p_tok, c_tok


class OpenAICompatibleProvider(LLMProvider):
    """Works with OpenAI, Groq, OpenRouter, Together, or local Ollama `/v1/chat/completions`."""

    def __init__(self, api_key: str, model: str, base_url: str, name: str = "openai"):
        self.name = name
        self.api_key = api_key
        self.model = model
        self.base_url = base_url.rstrip("/")

    def generate_json(
        self, system_prompt: str, user_prompt: str, context: dict[str, Any]
    ) -> tuple[dict[str, Any], int, int]:
        url = f"{self.base_url}/chat/completions"
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        payload = {
            "model": self.model,
            "temperature": 0.15,
            "response_format": {"type": "json_object"},
            "max_tokens": 650,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        text = body["choices"][0]["message"]["content"]
        usage = body.get("usage", {})
        p_tok = int(usage.get("prompt_tokens", _approx_tokens(system_prompt + user_prompt)))
        c_tok = int(usage.get("completion_tokens", _approx_tokens(text)))
        return json.loads(text), p_tok, c_tok


def build_llm_provider(provider_name: str, model: str, api_key: str, base_url: str = "") -> LLMProvider:
    p = (provider_name or "mock").lower()
    if p == "gemini" and api_key:
        return GeminiRESTProvider(api_key=api_key, model=model or "gemini-2.5-flash")
    if p == "openai" and api_key:
        return OpenAICompatibleProvider(
            api_key=api_key,
            model=model or "gpt-4o-mini",
            base_url=base_url or "https://api.openai.com/v1",
            name="openai",
        )
    if p == "ollama":
        return OpenAICompatibleProvider(
            api_key="",
            model=model or "qwen2.5:7b",
            base_url=base_url or "http://localhost:11434/v1",
            name="ollama",
        )
    return MockQuantStrategist()
