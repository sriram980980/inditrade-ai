"""Pluggable algorithmic intraday strategy registry and evaluators."""

from __future__ import annotations

from typing import Any, Callable, Optional, Sequence

from inditrade.algo.indicators import (
    adx,
    atr,
    bollinger_bands,
    ema,
    keltner_channels,
    opening_range,
    relative_volume,
    rsi,
    supertrend,
    vwap_with_bands,
)
from inditrade.models import Candle, MarketRegime, Side, StrategySignal

StrategyFn = Callable[[str, Sequence[Candle], dict[str, Any], MarketRegime, Optional[Side]], Optional[StrategySignal]]


def _round_tick(price: float) -> float:
    return round(round(price / 0.05) * 0.05, 2)


def eval_orb_vwap(
    symbol: str,
    candles: Sequence[Candle],
    params: dict[str, Any],
    regime: MarketRegime,
    bias_dir: Optional[Side] = None,
) -> Optional[StrategySignal]:
    orb_bars = max(2, int(params.get("opening_range_minutes", 15)) // 5)
    if len(candles) <= orb_bars + 2:
        return None
    orb_high, orb_low = opening_range(candles, orb_bars=orb_bars)
    closes = [c.close for c in candles]
    vw, _, _ = vwap_with_bands(candles)
    atr_vals = atr(candles, 14)
    adx_vals, _, _ = adx(candles, 14)
    rvol = relative_volume(candles, 10)

    last = candles[-1]
    prev = candles[-2]
    last_atr = max(0.05, atr_vals[-1])
    buf = float(params.get("vwap_buffer_pct", 0.001))
    vol_mult = float(params.get("volume_surge_multiplier", 1.35))
    max_chase = float(params.get("max_chase_pct", 0.012))
    adx_min = float(params.get("adx_min", 18.0))
    sl_mult = float(params.get("atr_stop_multiplier", 1.2))
    target_r = float(params.get("target_r_multiple", 2.2))

    if adx_vals[-1] < adx_min or rvol < vol_mult:
        return None

    # Bullish breakout
    if (
        (bias_dir is None or bias_dir == Side.BUY)
        and prev.close <= orb_high
        and last.close > orb_high * (1.0 + buf)
        and last.close > vw[-1]
        and (last.close - orb_high) / orb_high <= max_chase
    ):
        sl = _round_tick(min(orb_high - 0.3 * last_atr, last.close - sl_mult * last_atr))
        risk = max(0.10, last.close - sl)
        target = _round_tick(last.close + target_r * risk)
        conf = min(0.92, 0.70 + (rvol - vol_mult) * 0.08 + (adx_vals[-1] - adx_min) * 0.005)
        return StrategySignal(
            symbol=symbol,
            strategy_id="orb_vwap",
            side=Side.BUY,
            entry_price=_round_tick(last.close),
            stop_loss=sl,
            target_price=target,
            confidence=round(conf, 2),
            regime=regime,
            reason=f"ORB high ({orb_high:.2f}) breakout above VWAP ({vw[-1]:.2f}), RVOL={rvol:.2f}, ADX={adx_vals[-1]:.1f}",
            indicators={"orb_high": round(orb_high, 2), "vwap": round(vw[-1], 2), "rvol": round(rvol, 2), "adx": round(adx_vals[-1], 1)},
        )

    # Bearish breakdown
    if (
        (bias_dir is None or bias_dir == Side.SELL)
        and prev.close >= orb_low
        and last.close < orb_low * (1.0 - buf)
        and last.close < vw[-1]
        and (orb_low - last.close) / orb_low <= max_chase
    ):
        sl = _round_tick(max(orb_low + 0.3 * last_atr, last.close + sl_mult * last_atr))
        risk = max(0.10, sl - last.close)
        target = _round_tick(last.close - target_r * risk)
        conf = min(0.92, 0.70 + (rvol - vol_mult) * 0.08 + (adx_vals[-1] - adx_min) * 0.005)
        return StrategySignal(
            symbol=symbol,
            strategy_id="orb_vwap",
            side=Side.SELL,
            entry_price=_round_tick(last.close),
            stop_loss=sl,
            target_price=target,
            confidence=round(conf, 2),
            regime=regime,
            reason=f"ORB low ({orb_low:.2f}) breakdown below VWAP ({vw[-1]:.2f}), RVOL={rvol:.2f}, ADX={adx_vals[-1]:.1f}",
            indicators={"orb_low": round(orb_low, 2), "vwap": round(vw[-1], 2), "rvol": round(rvol, 2), "adx": round(adx_vals[-1], 1)},
        )
    return None


def eval_vwap_pullback(
    symbol: str,
    candles: Sequence[Candle],
    params: dict[str, Any],
    regime: MarketRegime,
    bias_dir: Optional[Side] = None,
) -> Optional[StrategySignal]:
    if len(candles) < 15:
        return None
    closes = [c.close for c in candles]
    e_fast = ema(closes, int(params.get("ema_fast", 9)))
    e_slow = ema(closes, int(params.get("ema_slow", 21)))
    vw, _, _ = vwap_with_bands(candles)
    rsi_vals = rsi(closes, 14)
    atr_vals = atr(candles, 14)
    adx_vals, _, _ = adx(candles, 14)

    last = candles[-1]
    prev = candles[-2]
    last_atr = max(0.05, atr_vals[-1])
    band = float(params.get("pullback_vwap_band_atr", 0.35)) * last_atr
    adx_min = float(params.get("adx_min", 20.0))
    rsi_long = params.get("rsi_long_range", [42.0, 62.0])
    rsi_short = params.get("rsi_short_range", [38.0, 58.0])
    sl_mult = float(params.get("atr_stop_multiplier", 1.0))
    target_r = float(params.get("target_r_multiple", 2.0))

    if adx_vals[-1] < adx_min:
        return None

    # Bullish pullback to VWAP/EMA9 and bounce
    if (
        (bias_dir is None or bias_dir == Side.BUY)
        and e_fast[-1] > e_slow[-1]
        and prev.low <= vw[-1] + band
        and last.close > vw[-1]
        and last.close > last.open
        and rsi_long[0] <= rsi_vals[-1] <= rsi_long[1]
    ):
        sl = _round_tick(min(prev.low, last.close - sl_mult * last_atr))
        risk = max(0.10, last.close - sl)
        target = _round_tick(last.close + target_r * risk)
        conf = min(0.90, 0.72 + (adx_vals[-1] - adx_min) * 0.008)
        return StrategySignal(
            symbol=symbol,
            strategy_id="vwap_pullback",
            side=Side.BUY,
            entry_price=_round_tick(last.close),
            stop_loss=sl,
            target_price=target,
            confidence=round(conf, 2),
            regime=regime,
            reason=f"Bullish VWAP pullback bounce (EMA9>EMA21, RSI={rsi_vals[-1]:.1f}, ADX={adx_vals[-1]:.1f})",
            indicators={"vwap": round(vw[-1], 2), "rsi": round(rsi_vals[-1], 1), "adx": round(adx_vals[-1], 1)},
        )

    # Bearish pullback to VWAP and rejection
    if (
        (bias_dir is None or bias_dir == Side.SELL)
        and e_fast[-1] < e_slow[-1]
        and prev.high >= vw[-1] - band
        and last.close < vw[-1]
        and last.close < last.open
        and rsi_short[0] <= rsi_vals[-1] <= rsi_short[1]
    ):
        sl = _round_tick(max(prev.high, last.close + sl_mult * last_atr))
        risk = max(0.10, sl - last.close)
        target = _round_tick(last.close - target_r * risk)
        conf = min(0.90, 0.72 + (adx_vals[-1] - adx_min) * 0.008)
        return StrategySignal(
            symbol=symbol,
            strategy_id="vwap_pullback",
            side=Side.SELL,
            entry_price=_round_tick(last.close),
            stop_loss=sl,
            target_price=target,
            confidence=round(conf, 2),
            regime=regime,
            reason=f"Bearish VWAP pullback rejection (EMA9<EMA21, RSI={rsi_vals[-1]:.1f}, ADX={adx_vals[-1]:.1f})",
            indicators={"vwap": round(vw[-1], 2), "rsi": round(rsi_vals[-1], 1), "adx": round(adx_vals[-1], 1)},
        )
    return None


def eval_bb_squeeze_breakout(
    symbol: str,
    candles: Sequence[Candle],
    params: dict[str, Any],
    regime: MarketRegime,
    bias_dir: Optional[Side] = None,
) -> Optional[StrategySignal]:
    if len(candles) < 22:
        return None
    closes = [c.close for c in candles]
    bb_up, bb_mid, bb_lo = bollinger_bands(closes, int(params.get("bb_period", 20)), float(params.get("bb_std", 2.0)))
    kc_up, _, kc_lo = keltner_channels(candles, int(params.get("kc_period", 20)), float(params.get("kc_atr_mult", 1.5)))
    atr_vals = atr(candles, 14)
    rvol = relative_volume(candles, 10)

    min_sq = int(params.get("min_squeeze_bars", 5))
    vol_mult = float(params.get("volume_surge_multiplier", 1.5))
    sl_mult = float(params.get("atr_stop_multiplier", 1.15))
    target_r = float(params.get("target_r_multiple", 2.4))

    sq_count = 0
    for i in range(len(candles) - 2, max(-1, len(candles) - 2 - min_sq - 3), -1):
        if bb_up[i] < kc_up[i] and bb_lo[i] > kc_lo[i]:
            sq_count += 1
        else:
            break
    if sq_count < min_sq or rvol < vol_mult:
        return None

    last = candles[-1]
    last_atr = max(0.05, atr_vals[-1])
    if (bias_dir is None or bias_dir == Side.BUY) and last.close > bb_up[-1]:
        sl = _round_tick(max(bb_mid[-1], last.close - sl_mult * last_atr))
        risk = max(0.10, last.close - sl)
        return StrategySignal(
            symbol=symbol,
            strategy_id="bb_squeeze_breakout",
            side=Side.BUY,
            entry_price=_round_tick(last.close),
            stop_loss=sl,
            target_price=_round_tick(last.close + target_r * risk),
            confidence=0.80,
            regime=regime,
            reason=f"BB/KC squeeze ({sq_count} bars) fired UP with RVOL={rvol:.2f}",
            indicators={"squeeze_bars": float(sq_count), "rvol": round(rvol, 2)},
        )
    if (bias_dir is None or bias_dir == Side.SELL) and last.close < bb_lo[-1]:
        sl = _round_tick(min(bb_mid[-1], last.close + sl_mult * last_atr))
        risk = max(0.10, sl - last.close)
        return StrategySignal(
            symbol=symbol,
            strategy_id="bb_squeeze_breakout",
            side=Side.SELL,
            entry_price=_round_tick(last.close),
            stop_loss=sl,
            target_price=_round_tick(last.close - target_r * risk),
            confidence=0.80,
            regime=regime,
            reason=f"BB/KC squeeze ({sq_count} bars) fired DOWN with RVOL={rvol:.2f}",
            indicators={"squeeze_bars": float(sq_count), "rvol": round(rvol, 2)},
        )
    return None


def eval_supertrend_adx(
    symbol: str,
    candles: Sequence[Candle],
    params: dict[str, Any],
    regime: MarketRegime,
    bias_dir: Optional[Side] = None,
) -> Optional[StrategySignal]:
    if len(candles) < 16:
        return None
    st_vals, st_dir = supertrend(
        candles,
        period=int(params.get("supertrend_period", 10)),
        multiplier=float(params.get("supertrend_multiplier", 2.5)),
    )
    adx_vals, _, _ = adx(candles, 14)
    atr_vals = atr(candles, 14)
    adx_min = float(params.get("adx_min", 24.0))
    sl_mult = float(params.get("atr_stop_multiplier", 1.3))
    target_r = float(params.get("target_r_multiple", 2.1))
    if adx_vals[-1] < adx_min:
        return None

    last = candles[-1]
    last_atr = max(0.05, atr_vals[-1])
    if (bias_dir is None or bias_dir == Side.BUY) and st_dir[-2] == -1 and st_dir[-1] == 1:
        sl = _round_tick(min(st_vals[-1], last.close - sl_mult * last_atr))
        risk = max(0.10, last.close - sl)
        return StrategySignal(
            symbol=symbol,
            strategy_id="supertrend_adx",
            side=Side.BUY,
            entry_price=_round_tick(last.close),
            stop_loss=sl,
            target_price=_round_tick(last.close + target_r * risk),
            confidence=min(0.89, 0.72 + (adx_vals[-1] - adx_min) * 0.01),
            regime=regime,
            reason=f"SuperTrend flipped BULLISH with ADX={adx_vals[-1]:.1f}",
            indicators={"supertrend": round(st_vals[-1], 2), "adx": round(adx_vals[-1], 1)},
        )
    if (bias_dir is None or bias_dir == Side.SELL) and st_dir[-2] == 1 and st_dir[-1] == -1:
        sl = _round_tick(max(st_vals[-1], last.close + sl_mult * last_atr))
        risk = max(0.10, sl - last.close)
        return StrategySignal(
            symbol=symbol,
            strategy_id="supertrend_adx",
            side=Side.SELL,
            entry_price=_round_tick(last.close),
            stop_loss=sl,
            target_price=_round_tick(last.close - target_r * risk),
            confidence=min(0.89, 0.72 + (adx_vals[-1] - adx_min) * 0.01),
            regime=regime,
            reason=f"SuperTrend flipped BEARISH with ADX={adx_vals[-1]:.1f}",
            indicators={"supertrend": round(st_vals[-1], 2), "adx": round(adx_vals[-1], 1)},
        )
    return None


def eval_vwap_mean_reversion(
    symbol: str,
    candles: Sequence[Candle],
    params: dict[str, Any],
    regime: MarketRegime,
    bias_dir: Optional[Side] = None,
) -> Optional[StrategySignal]:
    if len(candles) < 16:
        return None
    closes = [c.close for c in candles]
    vw, vw_up, _ = vwap_with_bands(candles)
    rsi_vals = rsi(closes, 14)
    adx_vals, _, _ = adx(candles, 14)
    atr_vals = atr(candles, 14)

    adx_max = float(params.get("adx_max", 22.0))
    z_entry = float(params.get("vwap_zscore_entry", 1.8))
    rsi_os = float(params.get("rsi_oversold", 30.0))
    rsi_ob = float(params.get("rsi_overbought", 70.0))
    sl_mult = float(params.get("atr_stop_multiplier", 1.0))
    target_r = float(params.get("target_r_multiple", 1.7))

    if adx_vals[-1] > adx_max:
        return None
    sd = max(1e-4, vw_up[-1] - vw[-1])
    z = (closes[-1] - vw[-1]) / sd
    last = candles[-1]
    last_atr = max(0.05, atr_vals[-1])

    if (bias_dir is None or bias_dir == Side.BUY) and z <= -z_entry and rsi_vals[-1] <= rsi_os:
        sl = _round_tick(last.close - sl_mult * last_atr)
        risk = max(0.10, last.close - sl)
        return StrategySignal(
            symbol=symbol,
            strategy_id="vwap_mean_reversion",
            side=Side.BUY,
            entry_price=_round_tick(last.close),
            stop_loss=sl,
            target_price=_round_tick(min(vw[-1], last.close + target_r * risk)),
            confidence=0.76,
            regime=regime,
            reason=f"Mean-reversion LONG stretch (z={z:.2f}, RSI={rsi_vals[-1]:.1f})",
            indicators={"vwap_zscore": round(z, 2), "rsi": round(rsi_vals[-1], 1)},
        )
    if (bias_dir is None or bias_dir == Side.SELL) and z >= z_entry and rsi_vals[-1] >= rsi_ob:
        sl = _round_tick(last.close + sl_mult * last_atr)
        risk = max(0.10, sl - last.close)
        return StrategySignal(
            symbol=symbol,
            strategy_id="vwap_mean_reversion",
            side=Side.SELL,
            entry_price=_round_tick(last.close),
            stop_loss=sl,
            target_price=_round_tick(max(vw[-1], last.close - target_r * risk)),
            confidence=0.76,
            regime=regime,
            reason=f"Mean-reversion SHORT stretch (z={z:.2f}, RSI={rsi_vals[-1]:.1f})",
            indicators={"vwap_zscore": round(z, 2), "rsi": round(rsi_vals[-1], 1)},
        )
    return None


BUILTIN_STRATEGIES: dict[str, StrategyFn] = {
    "orb_vwap": eval_orb_vwap,
    "vwap_pullback": eval_vwap_pullback,
    "bb_squeeze_breakout": eval_bb_squeeze_breakout,
    "supertrend_adx": eval_supertrend_adx,
    "vwap_mean_reversion": eval_vwap_mean_reversion,
}


class StrategyRegistry:
    def __init__(self, strategy_configs: list[dict[str, Any]]):
        self.configs = {s["id"]: s for s in strategy_configs}

    def list_enabled(self) -> list[dict[str, Any]]:
        return [s for s in self.configs.values() if s.get("enabled", True)]

    def evaluate(
        self,
        strategy_id: str,
        symbol: str,
        candles: Sequence[Candle],
        regime: MarketRegime,
        bias_dir: Optional[Side] = None,
    ) -> Optional[StrategySignal]:
        cfg = self.configs.get(strategy_id)
        if not cfg or not cfg.get("enabled", True):
            return None
        fn = BUILTIN_STRATEGIES.get(strategy_id)
        if not fn:
            return None
        sig = fn(symbol, candles, cfg.get("params", {}), regime, bias_dir)
        if sig and sig.confidence >= float(cfg.get("min_confidence", 0.70)):
            return sig
        return None
