"""Pure-Python technical indicator suite for intraday NSE trading."""

from __future__ import annotations

import math
from typing import Sequence

from inditrade.models import Candle


def sma(values: Sequence[float], period: int) -> list[float]:
    out: list[float] = []
    if period <= 0:
        return out
    for i in range(len(values)):
        if i + 1 < period:
            out.append(sum(values[: i + 1]) / (i + 1))
        else:
            out.append(sum(values[i + 1 - period : i + 1]) / period)
    return out


def ema(values: Sequence[float], period: int) -> list[float]:
    if not values:
        return []
    k = 2.0 / (period + 1)
    out = [values[0]]
    for val in values[1:]:
        out.append(val * k + out[-1] * (1.0 - k))
    return out


def rsi(closes: Sequence[float], period: int = 14) -> list[float]:
    if len(closes) < 2:
        return [50.0] * len(closes)
    gains: list[float] = [0.0]
    losses: list[float] = [0.0]
    for i in range(1, len(closes)):
        delta = closes[i] - closes[i - 1]
        gains.append(max(delta, 0.0))
        losses.append(max(-delta, 0.0))
    out = [50.0]
    avg_gain = sum(gains[1 : min(period + 1, len(gains))]) / max(1, min(period, len(gains) - 1))
    avg_loss = sum(losses[1 : min(period + 1, len(losses))]) / max(1, min(period, len(losses) - 1))
    for i in range(1, len(closes)):
        if i < period:
            g = sum(gains[1 : i + 1]) / i
            lo = sum(losses[1 : i + 1]) / i
        elif i == period:
            g, lo = avg_gain, avg_loss
        else:
            avg_gain = (avg_gain * (period - 1) + gains[i]) / period
            avg_loss = (avg_loss * (period - 1) + losses[i]) / period
            g, lo = avg_gain, avg_loss
        if lo == 0:
            out.append(100.0 if g > 0 else 50.0)
        else:
            rs = g / lo
            out.append(100.0 - (100.0 / (1.0 + rs)))
    return out


def true_range(candles: Sequence[Candle]) -> list[float]:
    if not candles:
        return []
    tr = [candles[0].high - candles[0].low]
    for i in range(1, len(candles)):
        c = candles[i]
        prev_close = candles[i - 1].close
        tr.append(max(c.high - c.low, abs(c.high - prev_close), abs(c.low - prev_close)))
    return tr


def atr(candles: Sequence[Candle], period: int = 14) -> list[float]:
    tr = true_range(candles)
    if not tr:
        return []
    out: list[float] = []
    running = tr[0]
    for i, val in enumerate(tr):
        if i < period:
            running = sum(tr[: i + 1]) / (i + 1)
        else:
            running = (running * (period - 1) + val) / period
        out.append(running)
    return out


def adx(candles: Sequence[Candle], period: int = 14) -> tuple[list[float], list[float], list[float]]:
    """Returns (adx_list, plus_di_list, minus_di_list)."""
    n = len(candles)
    if n < 2:
        return [0.0] * n, [0.0] * n, [0.0] * n

    tr = true_range(candles)
    plus_dm = [0.0]
    minus_dm = [0.0]
    for i in range(1, n):
        up_move = candles[i].high - candles[i - 1].high
        down_move = candles[i - 1].low - candles[i].low
        plus_dm.append(up_move if (up_move > down_move and up_move > 0) else 0.0)
        minus_dm.append(down_move if (down_move > up_move and down_move > 0) else 0.0)

    tr_s = tr[0]
    p_s = plus_dm[0]
    m_s = minus_dm[0]
    plus_di = [0.0]
    minus_di = [0.0]
    dx = [0.0]

    for i in range(1, n):
        if i <= period:
            tr_s = sum(tr[1 : i + 1])
            p_s = sum(plus_dm[1 : i + 1])
            m_s = sum(minus_dm[1 : i + 1])
        else:
            tr_s = tr_s - (tr_s / period) + tr[i]
            p_s = p_s - (p_s / period) + plus_dm[i]
            m_s = m_s - (m_s / period) + minus_dm[i]

        pdi = (100.0 * p_s / tr_s) if tr_s > 0 else 0.0
        mdi = (100.0 * m_s / tr_s) if tr_s > 0 else 0.0
        plus_di.append(pdi)
        minus_di.append(mdi)
        denom = pdi + mdi
        dx.append((100.0 * abs(pdi - mdi) / denom) if denom > 0 else 0.0)

    adx_vals = [0.0]
    running_adx = 0.0
    for i in range(1, n):
        if i <= period:
            running_adx = sum(dx[1 : i + 1]) / i
        else:
            running_adx = (running_adx * (period - 1) + dx[i]) / period
        adx_vals.append(running_adx)

    return adx_vals, plus_di, minus_di


def vwap_with_bands(candles: Sequence[Candle]) -> tuple[list[float], list[float], list[float]]:
    """Intraday VWAP plus +/- 1 std dev band."""
    cum_pv = 0.0
    cum_v = 0.0
    cum_pv2 = 0.0
    vwap_list: list[float] = []
    upper_list: list[float] = []
    lower_list: list[float] = []

    for c in candles:
        tp = (c.high + c.low + c.close) / 3.0
        v = max(1, c.volume)
        cum_pv += tp * v
        cum_v += v
        cum_pv2 += (tp * tp) * v
        vw = cum_pv / cum_v
        var = max(0.0, (cum_pv2 / cum_v) - (vw * vw))
        sd = math.sqrt(var)
        vwap_list.append(vw)
        upper_list.append(vw + sd)
        lower_list.append(vw - sd)

    return vwap_list, upper_list, lower_list


def bollinger_bands(
    closes: Sequence[float], period: int = 20, num_std: float = 2.0
) -> tuple[list[float], list[float], list[float]]:
    mid = sma(closes, period)
    upper: list[float] = []
    lower: list[float] = []
    for i in range(len(closes)):
        start = max(0, i + 1 - period)
        window = closes[start : i + 1]
        m = mid[i]
        var = sum((x - m) ** 2 for x in window) / max(1, len(window))
        sd = math.sqrt(var)
        upper.append(m + num_std * sd)
        lower.append(m - num_std * sd)
    return upper, mid, lower


def keltner_channels(
    candles: Sequence[Candle], period: int = 20, atr_mult: float = 1.5
) -> tuple[list[float], list[float], list[float]]:
    closes = [c.close for c in candles]
    mid = ema(closes, period)
    atr_vals = atr(candles, period)
    upper = [m + atr_mult * a for m, a in zip(mid, atr_vals)]
    lower = [m - atr_mult * a for m, a in zip(mid, atr_vals)]
    return upper, mid, lower


def supertrend(
    candles: Sequence[Candle], period: int = 10, multiplier: float = 2.5
) -> tuple[list[float], list[int]]:
    """Returns (supertrend_line, direction) where direction is +1 (bullish) or -1 (bearish)."""
    n = len(candles)
    if n == 0:
        return [], []
    atr_vals = atr(candles, period)
    final_upper = [0.0] * n
    final_lower = [0.0] * n
    st = [0.0] * n
    direction = [1] * n

    for i, c in enumerate(candles):
        hl2 = (c.high + c.low) / 2.0
        basic_upper = hl2 + multiplier * atr_vals[i]
        basic_lower = hl2 - multiplier * atr_vals[i]
        if i == 0:
            final_upper[i] = basic_upper
            final_lower[i] = basic_lower
            direction[i] = 1
            st[i] = final_lower[i]
            continue

        prev_close = candles[i - 1].close
        final_upper[i] = (
            basic_upper if (basic_upper < final_upper[i - 1] or prev_close > final_upper[i - 1]) else final_upper[i - 1]
        )
        final_lower[i] = (
            basic_lower if (basic_lower > final_lower[i - 1] or prev_close < final_lower[i - 1]) else final_lower[i - 1]
        )

        if st[i - 1] == final_upper[i - 1]:
            if c.close <= final_upper[i]:
                direction[i] = -1
                st[i] = final_upper[i]
            else:
                direction[i] = 1
                st[i] = final_lower[i]
        else:
            if c.close >= final_lower[i]:
                direction[i] = 1
                st[i] = final_lower[i]
            else:
                direction[i] = -1
                st[i] = final_upper[i]

    return st, direction


def obv(candles: Sequence[Candle]) -> list[float]:
    if not candles:
        return []
    out = [0.0]
    for i in range(1, len(candles)):
        if candles[i].close > candles[i - 1].close:
            out.append(out[-1] + candles[i].volume)
        elif candles[i].close < candles[i - 1].close:
            out.append(out[-1] - candles[i].volume)
        else:
            out.append(out[-1])
    return out


def opening_range(candles: Sequence[Candle], orb_bars: int = 3) -> tuple[float, float]:
    """Opening range high/low from first `orb_bars` candles (e.g., 3 x 5-min = 15 min)."""
    subset = candles[: max(1, min(orb_bars, len(candles)))]
    return max(c.high for c in subset), min(c.low for c in subset)


def relative_volume(candles: Sequence[Candle], lookback: int = 10) -> float:
    if len(candles) < 2:
        return 1.0
    hist = candles[max(0, len(candles) - 1 - lookback) : len(candles) - 1]
    avg_v = sum(c.volume for c in hist) / max(1, len(hist))
    return candles[-1].volume / max(1.0, avg_v)


def cpr_levels(prev_high: float, prev_low: float, prev_close: float) -> dict[str, float]:
    """Central Pivot Range (popular among NSE intraday traders)."""
    pivot = (prev_high + prev_low + prev_close) / 3.0
    bc = (prev_high + prev_low) / 2.0
    tc = (pivot - bc) + pivot
    r1 = 2 * pivot - prev_low
    s1 = 2 * pivot - prev_high
    return {
        "pivot": round(pivot, 2),
        "tc": round(max(tc, bc), 2),
        "bc": round(min(tc, bc), 2),
        "r1": round(r1, 2),
        "s1": round(s1, 2),
    }


def latest_snapshot(candles: Sequence[Candle]) -> dict[str, float]:
    """Compact numeric indicator snapshot — zero-bloat format for strategies & LLM digests."""
    if not candles:
        return {}
    closes = [c.close for c in candles]
    e9 = ema(closes, 9)
    e21 = ema(closes, 21)
    e50 = ema(closes, 50)
    rsi_vals = rsi(closes, 14)
    atr_vals = atr(candles, 14)
    adx_vals, pdi, mdi = adx(candles, 14)
    vw, vw_up, vw_lo = vwap_with_bands(candles)
    bb_up, bb_mid, bb_lo = bollinger_bands(closes, 20, 2.0)
    kc_up, _, kc_lo = keltner_channels(candles, 20, 1.5)
    st_vals, st_dir = supertrend(candles, 10, 2.5)

    last_close = closes[-1]
    last_vw = vw[-1]
    vw_sd = max(1e-6, vw_up[-1] - last_vw)
    zscore = (last_close - last_vw) / vw_sd if vw_sd > 1e-4 else 0.0
    squeeze_on = 1.0 if (bb_up[-1] < kc_up[-1] and bb_lo[-1] > kc_lo[-1]) else 0.0

    return {
        "close": round(last_close, 2),
        "vwap": round(last_vw, 2),
        "vwap_zscore": round(zscore, 2),
        "ema9": round(e9[-1], 2),
        "ema21": round(e21[-1], 2),
        "ema50": round(e50[-1], 2),
        "rsi14": round(rsi_vals[-1], 2),
        "atr14": round(atr_vals[-1], 2),
        "atr_pct": round((atr_vals[-1] / max(0.01, last_close)) * 100.0, 2),
        "adx14": round(adx_vals[-1], 2),
        "plus_di": round(pdi[-1], 2),
        "minus_di": round(mdi[-1], 2),
        "bb_upper": round(bb_up[-1], 2),
        "bb_mid": round(bb_mid[-1], 2),
        "bb_lower": round(bb_lo[-1], 2),
        "squeeze_on": squeeze_on,
        "supertrend": round(st_vals[-1], 2),
        "supertrend_dir": float(st_dir[-1]),
        "rvol": round(relative_volume(candles, 10), 2),
    }
