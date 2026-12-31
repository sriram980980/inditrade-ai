# SOP-04: Paper-to-Live Promotion Gate & Zerodha Setup

No autonomous capital is risked until **every single quantitative and operational gate** passes.

## Quantitative Gate (Enforced by `PromotionGateEvaluator`)
- **Paper trading days:** ≥ 15 full simulated/paper NSE sessions
- **Closed trades:** ≥ 20 trades across multiple market regimes
- **Net Profit Factor (after Zerodha fees):** ≥ 1.35
- **Win Rate:** ≥ 42%
- **Max Equity Drawdown:** ≤ 6.0%
- **Average Net Trade Expectancy:** ≥ ₹50 per trade
- **No-Trade Abstention Ratio:** ≤ 65%
- **Kill-switch drill:** Tested and verified working

Check readiness anytime:
```bash
inditrade check-promotion
```

## Zerodha Architecture Choice (Important 2026 Details)
- **Zerodha Kite MCP (`https://mcp.kite.trade/mcp`):** Official hosted MCP server using OAuth 2FA. Great for read-only reconciliation (`get_positions`, `get_holdings`, `get_margins`, `get_quotes`, `get_historical_data`, GTT orders). **Regular intraday MIS order placement is intentionally read-only on hosted MCP.**
- **Zerodha Kite Connect API v3 (`https://api.kite.trade`):** Used by `ZerodhaKiteBroker` for autonomous intraday MIS order placement, modification, cancellation, and WebSocket market data. (₹500/month Connect plan; waived via Developer Credits when generating ≥ ₹500/month in brokerage.)

## SEBI Retail Algo Compliance Checklist
1. Register your **static IP** in the Zerodha Kite Developer Console for your API app.
2. Set `KITE_ALGO_ID` in `.env` so every order is tagged for audit traceability.
3. Generate daily `KITE_ACCESS_TOKEN` via official Kite OAuth/2FA login flow (never store plaintext passwords or bypass 2FA).
4. Start LIVE mode with **reduced canary capital** (e.g., 25% of planned capital) for the first 5 trading days before scaling up via cash-flow deposit.

## Promoting to Live
1. Copy `.env.example` → `.env`.
2. Fill in `KITE_API_KEY`, `KITE_API_SECRET`, `KITE_ACCESS_TOKEN`, `KITE_USER_ID`, and `LLM_API_KEY` (`LLM_PROVIDER=gemini`, `LLM_MODEL=gemini-2.5-flash`).
3. Verify `inditrade check-promotion` reports `ready_for_live: true`.
4. Set `TRADING_MODE=LIVE` and `LIVE_TRADING_APPROVED=true` (and toggle Human Live Go-Ahead in the dashboard).
