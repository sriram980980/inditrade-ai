"""Market regime classifier for NSE intraday stocks and index proxy."""

from __future__ import annotations

from typing import Sequence

from inditrade.algo.indicators import atr, adx, bollinger_bands, ema, keltner_channels, vwap_with_bands
from inditrade.models import Candle, MarketRegime


def classify_regime(candles: Sequence[Candle]) -> tuple[MarketRegime, float]:
    """Classifies current intraday tape regime and returns (regime, strength_0_to_1)."""
    if len(candles) < 8:
        return MarketRegime.CHOPPY_AVOID, 0.35

    closes = [c.close for c in candles]
    e9 = ema(closes, 9)
    e21 = ema(closes, 21)
    adx_vals, pdi, mdi = adx(candles, 14)
    atr_vals = atr(candles, 14)
    vw, _, _ = vwap_with_bands(candles)
    bb_up, _, bb_lo = bollinger_bands(closes, 20, 2.0)
    kc_up, _, kc_lo = keltner_channels(candles, 20, 1.5)

    last_close = closes[-1]
    last_adx = adx_vals[-1]
    last_atr_pct = (atr_vals[-1] / max(0.01, last_close)) * 100.0
    above_vwap = last_close >= vw[-1]
    ema_bull = e9[-1] > e21[-1]
    ema_bear = e9[-1] < e21[-1]

    # Check if recent squeeze just expanded or is coiling
    squeeze_bars = 0
    for i in range(max(0, len(candles) - 8), len(candles) - 1):
        if bb_up[i] < kc_up[i] and bb_lo[i] > kc_lo[i]:
            squeeze_bars += 1

    # Breakout expansion check
    recent_range = max(c.high for c in candles[-4:]) - min(c.low for c in candles[-4:])
    avg_bar_range = max(0.01, atr_vals[-1])
    range_expansion = recent_range / avg_bar_range

    if squeeze_bars >= 3 and range_expansion >= 2.2:
        strength = min(0.95, 0.65 + 0.08 * squeeze_bars + (0.05 if last_adx >= 18 else 0.0))
        return MarketRegime.VOLATILE_BREAKOUT, round(strength, 2)

    if last_adx >= 22.0:
        if above_vwap and ema_bull and pdi[-1] >= mdi[-1]:
            strength = min(0.95, 0.55 + (last_adx - 20.0) * 0.015)
            return MarketRegime.TRENDING_UP, round(strength, 2)
        if (not above_vwap) and ema_bear and mdi[-1] >= pdi[-1]:
            strength = min(0.95, 0.55 + (last_adx - 20.0) * 0.015)
            return MarketRegime.TRENDING_DOWN, round(strength, 2)

    # Very low ADX + tight range oscillation around VWAP
    vwap_dist_pct = abs(last_close - vw[-1]) / max(0.01, last_close) * 100.0
    if last_adx < 18.0 and last_atr_pct >= 0.20:
        if vwap_dist_pct >= 0.45:
            return MarketRegime.MEAN_REVERTING, 0.68
        # Tight flat chop -> avoid trading!
        return MarketRegime.CHOPPY_AVOID, 0.72

    if last_adx >= 16.0 and (above_vwap and ema_bull):
        return MarketRegime.TRENDING_UP, 0.62
    if last_adx >= 16.0 and ((not above_vwap) and ema_bear):
        return MarketRegime.TRENDING_DOWN, 0.62

    return MarketRegime.CHOPPY_AVOID, 0.60
