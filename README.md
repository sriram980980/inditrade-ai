# IndiTrade AI — Autonomous Indian Intraday Trading System

An autonomous, **low-LLM-cost** algorithmic intraday trading application for the Indian equity market (**NSE MIS**, IST 09:15–15:30), integrated with **Zerodha Kite Connect API v3** for live execution, **Zerodha Kite MCP** for read-only portfolio/position reconciliation, and a realistic **Paper Trading Engine** gated by a strict quantitative **Paper-to-Live Promotion Gate**.

## Core Design: Algorithmic Muscle, Low-Cost LLM Brain

| Layer | Responsibility | LLM Credits |
|---|---|---|
| `algo/` (Screener, Indicators, Regime, 5 Strategies, RiskEngine) | Runs every 5-min bar deterministically (VWAP, EMA, RSI, ADX, ATR, BB/KC Squeeze, SuperTrend, CPR, RVOL, Fractional Kelly sizing, net-of-fee R:R, trailing stops) | **0 tokens** |
| `llm/orchestrator.py` + `llm/governor.py` | Wakes *only* on: (1) Pre-market top-6 selection → picks **0–3 stocks** or `NO_TRADE`, (2) Mid-day anomaly interrupts (`NEWS_SHOCK`, `REGIME_SHIFT`, `DRAWDOWN_WARNING`, `CONSECUTIVE_LOSS`), and (3) EOD post-mortem review | **~2–4 calls/day** (< ₹0.15/day on Gemini Flash) |
| `broker/paper.py` | Realistic simulator with bid-ask slippage and verified **2026 Zerodha statutory charges** (Brokerage, STT 0.025% sell, NSE ETC 0.00297%, SEBI, Stamp Duty 0.003% buy, 18% GST) | 0 |
| `broker/zerodha_kite.py` | Production Kite Connect REST API v3 adapter (rate-limited, idempotent `tag`, SEBI `KITE_ALGO_ID`, locked behind `LIVE_TRADING_APPROVED=true` + Promotion Gate) | 0 |
| `broker/zerodha_mcp.py` | Official hosted **Kite MCP** (`https://mcp.kite.trade/mcp`) client for read-only reconciliation (`get_positions`, `get_margins`, `get_quotes`, GTT). *(Note: hosted Kite MCP is read-only for regular MIS orders.)* | 0 |

## Quickstart

```bash
cd /home/antigravity/inditrade-ai
cp .env.example .env

# Run without installing (PYTHONPATH=src)
PYTHONPATH=src python3 -m inditrade.cli simulate --date 2026-12-01
PYTHONPATH=src python3 -m inditrade.cli soak --days 15 --reset
PYTHONPATH=src python3 -m inditrade.cli check-promotion

# Record human cash flow (the ONLY ongoing manual input)
PYTHONPATH=src python3 -m inditrade.cli deposit 50000 --note "Capital top-up"

# Start operator web dashboard
PYTHONPATH=src python3 -m inditrade.cli server --port 8080
```

## Project Layout
- `config/system.yaml` — Capital, risk limits, IST schedule, Zerodha fee model, LLM budget caps, promotion gate.
- `config/strategies.yaml` — Pluggable strategy registry (`orb_vwap`, `vwap_pullback`, `bb_squeeze_breakout`, `supertrend_adx`, `vwap_mean_reversion`, `no_trade_defensive`).
- `config/universe.yaml` — Liquid NSE F&O / Nifty 100 intraday stock universe.
- `sops/` — Operational Playbooks:
  - `01_daily_autonomous_lifecycle.md`
  - `02_creating_new_strategies.md`
  - `03_market_regime_and_parameter_adjustments.md`
  - `04_paper_to_live_promotion_gate.md`
  - `05_incident_response_and_kill_switch.md`
- `src/inditrade/` — Core engine, algo modules, brokers, LLM orchestrator, FastAPI server, dashboard UI, CLI.
- `tests/` — Automated unit & integration tests.

## Disclaimer
Algorithmic trading involves financial risk. Always run extended paper soak tests and verify SEBI / Zerodha Kite Connect compliance (static IP registration, daily 2FA session token, algo tagging) before enabling `LIVE` mode.
