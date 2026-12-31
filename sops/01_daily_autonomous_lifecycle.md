# SOP-01: Daily Autonomous Intraday Lifecycle (IST)

**Owner:** Autonomous Orchestrator (Human contribution: **0 actions** on normal days; only cash-in/cash-out and daily Kite token setup if required by Zerodha 2FA).

## Session Timeline (NSE Equity MIS, Asia/Kolkata)

| Time (IST) | Phase | Owner | LLM Credits | Action |
|---|---|---|---|---|
| 08:50 | Health & Auth Check | System | 0 | Verify DB, broker health, Kite `access_token` validity (LIVE mode only), and optional Kite MCP reconciliation. |
| 08:55 | Pre-Market Screener | Algo (`VolatilityScreener`) | 0 | Rank liquid NSE universe by ATR%, RVOL, Gap%, Spread, Circuit Distance, and news catalyst. Compress to top 6 candidates. |
| 08:58 | Stock & Strategy Selection | **LLM Orchestrator** | **1 call** | Review compact numeric digest + news headlines. Pick **0–3 stocks max** with strategy, direction, confidence, SL/TGT multipliers — or emit `NO_TRADE` if confidence < 0.70 or regime is `CHOPPY_AVOID`. |
| 09:15–09:30 | Opening Range Build | Algo | 0 | Collect first 3 × 5-min candles to compute ORB High/Low, VWAP, ATR, ADX. No blind market-open chasing. |
| 09:30–14:45 | Active Trading Loop | Algo + `RiskEngine` | **0 normal** (event-only) | Evaluate strategy entries on every closed 5-min bar. Enforce non-overridable risk firewall (Fractional Kelly sizing, MIS margin cap, net-of-fee R:R ≥ 1.6, circuit buffer ≥ 1.5%, daily loss cap 2%). Trail SL to breakeven at +1R. |
| Any time | Anomaly Interrupt | **LLM Orchestrator** | **0–2 calls** | Wake LLM *only* on `NEWS_SHOCK`, `REGIME_SHIFT`, `DRAWDOWN_WARNING`, or `CONSECUTIVE_LOSS` (cooldown: 15 min, hard daily cap enforced). Actions: `HOLD_AND_MONITOR`, `TIGHTEN_STOPS`, `FLATTEN_AFFECTED`, `HALT_NEW_ENTRIES`. |
| 14:45 | No New Entries | System | 0 | Stop opening new intraday positions; continue managing open stops/targets. |
| 15:15 | Hard Auto Square-Off | System | 0 | Market-close every open MIS position to avoid Zerodha auto-square-off penalty (₹50 + GST per order) and eliminate overnight gap risk. |
| 15:40 | EOD Post-Mortem | **LLM Orchestrator** | **1 call** | Summarize net P&L after Zerodha fees, wins/losses, R-multiples, and emit one parameter suggestion. Save `DailySummary`. |

## Typical Daily LLM Budget
- Quiet/No-Trade Day: **2 calls** (~1,200 tokens, < ₹0.05 on Gemini Flash)
- Normal Active Day: **2–3 calls** (~2,000 tokens, < ₹0.10 on Gemini Flash)
- Shock/Volatile Day: **4–6 calls** (hard capped by `LLM_MAX_DAILY_CALLS=10` and `LLM_MAX_DAILY_COST_USD=0.15`)

## Human-Only Inputs
1. Setup day: populate `.env` with Zerodha Kite Connect v3 credentials + LLM key.
2. Cash flows: record deposits/withdrawals via Dashboard or `inditrade deposit` / `inditrade withdraw`. Position sizing and peak-drawdown tracking automatically adjust.
3. Paper-to-Live sign-off: review the Promotion Gate checklist after the soak period.
