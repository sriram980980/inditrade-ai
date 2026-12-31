# SOP-05: Incident Response, Kill-Switch & Recovery

## Automatic Triggers (Zero Human Delay)
The engine automatically halts trading and/or flattens open positions on:
- Daily realized loss hitting `-2.0%` of starting equity (`max_daily_loss_pct`).
- **2 consecutive losing trades** (`max_consecutive_losses`).
- Reaching **15:15 IST** mandatory square-off cutoff.
- Manual `KILL_SWITCH` activated from Dashboard or API (`POST /api/kill-switch`).
- Missing/invalid `KITE_ACCESS_TOKEN` in LIVE mode (refuses to place orders; safe fail-closed).
- LLM API timeout/error/quota exhaustion (seamlessly falls back to `MockQuantStrategist` deterministic rules — never crashes an open position monitor!).

## Operator Emergency Actions
1. **Immediate Halt (Dashboard or API):**
   ```bash
   curl -X POST http://localhost:8080/api/kill-switch -H "Content-Type: application/json" -d '{"active": true, "reason": "manual halt"}'
   ```
2. **Verify Zero Open Positions on Zerodha:**
   - Check Kite Web/App **Positions** tab OR query read-only Kite MCP `get_positions`.
   - Confirm no pending SL/Limit orders remain in **Orders → Open**.
3. **LLM Cost Anomaly:**
   - Verify `llm_budget` panel in dashboard. Hard daily caps (`LLM_MAX_DAILY_CALLS`, `LLM_MAX_DAILY_TOKENS`, `LLM_MAX_DAILY_COST_USD`) stop billing automatically and switch to deterministic fallback.
4. **Resetting After Resolution:**
   - Inspect root cause in Dashboard **Events & Audit Timeline** or `data/inditrade.db`.
   - Toggle Kill-Switch OFF only before the next trading session (08:50 IST), never mid-drawdown to "win it back."
