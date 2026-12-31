# SOP-03: Market Regime Adaptation & Parameter Adjustments

The system classifies every session and rolling 5-minute window into one of five regimes:

| Regime | Characteristics | Primary Strategy | Action |
|---|---|---|---|
| `TRENDING_UP` | ADX ≥ 22, Price > VWAP, EMA9 > EMA21, +DI ≥ -DI | `orb_vwap`, `vwap_pullback`, `supertrend_adx` | Long bias; trail winners |
| `TRENDING_DOWN` | ADX ≥ 22, Price < VWAP, EMA9 < EMA21, -DI ≥ +DI | `orb_vwap`, `vwap_pullback`, `supertrend_adx` | Short bias (MIS); strict stop |
| `VOLATILE_BREAKOUT` | BB/KC squeeze expansion + RVOL ≥ 1.5x | `bb_squeeze_breakout`, `orb_vwap` | Ride breakout direction |
| `MEAN_REVERTING` | ADX < 22, stretched |VWAP z-score| ≥ 1.8 | `vwap_mean_reversion` | Fade extremes back to VWAP |
| `CHOPPY_AVOID` | Low ADX, tight range around VWAP, mixed cues | `no_trade_defensive` | **ABSTAIN (`NO_TRADE`)** |

## Tuning Guidelines (Weekly Review — Never Mid-Tilt!)
1. **High whipsaw losses (>3 consecutive stop-outs across a week):**
   - Increase `adx_min` by `+2.0` in `config/strategies.yaml`.
   - Increase `screener.min_rvol` from `1.25` to `1.40` in `config/system.yaml`.
   - Raise `capital_and_risk.min_confidence_to_trade` from `0.70` to `0.74`.
2. **Too many missed profitable trends (`NO_TRADE` ratio > 65%):**
   - Verify whether `screener.min_atr_pct` is too strict during low-VIX months (India VIX < 12). Temporarily allow `1.0%` only after paper validation.
3. **Brokerage & STT drag eroding >30% of gross profit:**
   - Raise `capital_and_risk.min_net_expectancy_inr` from `150` to `250`.
   - Keep `max_trades_per_day <= 3` — focus on quality A+ setups over frequency.
4. **Major Macro / Event Days (RBI Policy, Union Budget, Election Results, US Fed):**
   - Do not increase leverage! Consider setting `intraday_leverage: 2.0` or pausing auto-entry until post-event volatility settles.
5. **Slippage spikes in live fills vs paper model:**
   - Update `zerodha_fees.slippage_bps_paper` in `config/system.yaml` to match realized average slippage so backtests stay honest.
