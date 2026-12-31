# SOP-02: Creating and Registering a New Intraday Strategy

Use this procedure whenever adding a new algorithmic strategy to `inditrade-ai`.

## Principles
1. **Deterministic & Self-Contained:** Strategy evaluation must be pure Python (0 LLM tokens per bar) using indicators from `src/inditrade/algo/indicators.py`.
2. **Regime-Aware:** Declare which `MarketRegime` values the strategy thrives in (`TRENDING_UP`, `TRENDING_DOWN`, `VOLATILE_BREAKOUT`, `MEAN_REVERTING`).
3. **Explicit Stop-Loss & Target:** Every `StrategySignal` **must** specify a numeric `stop_loss`, `target_price`, and calibrated `confidence` (0.0–1.0). Signals without defined risk are rejected by `RiskEngine`.
4. **Fee-Aware Edge:** Target distance must clear Zerodha intraday charges (brokerage + STT 0.025% sell + NSE ETC 0.00297% + SEBI + Stamp Duty + 18% GST) **and** still deliver `net R:R >= 1.6`.

## Step-by-Step Guide

### 1. Implement Evaluator Function
Open `src/inditrade/algo/strategies.py` and write a function matching `StrategyFn`:
```python
def eval_my_strategy(
    symbol: str,
    candles: Sequence[Candle],
    params: dict[str, Any],
    regime: MarketRegime,
    bias_dir: Optional[Side] = None,
) -> Optional[StrategySignal]:
    ...
```
Register it in `BUILTIN_STRATEGIES`:
```python
BUILTIN_STRATEGIES["my_strategy"] = eval_my_strategy
```

### 2. Declare Configurable Entry in `config/strategies.yaml`
```yaml
  - id: "my_strategy"
    name: "My New Intraday Edge"
    enabled: true
    preferred_regimes:
      - "TRENDING_UP"
    direction: "BOTH"
    min_confidence: 0.72
    params:
      atr_stop_multiplier: 1.2
      target_r_multiple: 2.1
```

### 3. Add Unit Tests
Add positive signal, no-signal, and direction-guard tests in `tests/test_indicators_and_strategies.py`.

### 4. Paper Soak Verification
Reset or isolate a paper soak run:
```bash
inditrade soak --days 20
```
Verify before keeping `enabled: true`:
- Net Profit Factor ≥ 1.35 (after Zerodha statutory charges)
- Max Drawdown ≤ 6.0%
- Average net trade > ₹50 after slippage & fees
- No degenerate over-trading (respects `max_trades_per_symbol: 1`)
