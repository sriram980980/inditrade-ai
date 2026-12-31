"""Realistic multi-regime NSE 5-minute intraday session simulator.

Generates 75 five-minute bars (09:15–15:30 IST) per stock across realistic
market archetypes: TRENDING_UP, TRENDING_DOWN, VOLATILE_BREAKOUT,
MEAN_REVERTING, and CHOPPY_AVOID — including mid-day news shock events so the
LLM event-interrupt handler and NO_TRADE abstention can be rigorously tested.
"""

from __future__ import annotations

import hashlib
import math
import random
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from inditrade.clock import IST
from inditrade.market_data.base import MarketDataProvider
from inditrade.models import Candle, MarketRegime, NewsItem

ARCHETYPES = [
    MarketRegime.TRENDING_UP,
    MarketRegime.TRENDING_DOWN,
    MarketRegime.VOLATILE_BREAKOUT,
    MarketRegime.TRENDING_UP,
    MarketRegime.CHOPPY_AVOID,
    MarketRegime.MEAN_REVERTING,
    MarketRegime.TRENDING_DOWN,
    MarketRegime.CHOPPY_AVOID,
]

NEWS_TEMPLATES = {
    MarketRegime.TRENDING_UP: [
        ("{sym} wins large domestic institutional order; street raises FY27 margin outlook", 0.72, "HIGH"),
        ("Nifty opens firm on strong FII cash inflows and soft crude prices", 0.58, "MEDIUM"),
        ("{sym} reports better-than-expected quarterly volume growth", 0.65, "HIGH"),
    ],
    MarketRegime.TRENDING_DOWN: [
        ("{sym} faces near-term margin headwinds after sharp input-cost spike", -0.68, "HIGH"),
        ("Weak global cues weigh on Indian equities; FIIs net sellers in early trade", -0.55, "MEDIUM"),
        ("{sym} brokerage downgrade citing stretched valuation", -0.60, "HIGH"),
    ],
    MarketRegime.VOLATILE_BREAKOUT: [
        ("{sym} sees heavy pre-open block deals and unusual derivatives OI buildup", 0.42, "HIGH"),
        ("RBI liquidity commentary keeps bank and high-beta counters active", 0.25, "HIGH"),
    ],
    MarketRegime.MEAN_REVERTING: [
        ("Range-bound Nifty expected ahead of weekly expiry; stock-specific moves dominate", 0.05, "LOW"),
        ("{sym} trading inside multi-day range with balanced institutional flow", 0.08, "LOW"),
    ],
    MarketRegime.CHOPPY_AVOID: [
        ("Mixed global handover; high intraday whipsaw risk ahead of macro data release", -0.05, "MEDIUM"),
        ("Indecisive pre-market signals across sectors; low institutional conviction", 0.0, "LOW"),
    ],
}


def _round_tick(p: float) -> float:
    return round(max(1.0, round(p / 0.05) * 0.05), 2)


@dataclass
class SimulatedDay:
    trading_date: str
    archetype: MarketRegime
    snapshots: list[dict[str, Any]]
    news: list[NewsItem]
    candles_by_symbol: dict[str, list[Candle]]
    shock_bar_index: int | None = None
    shock_news: NewsItem | None = None


class SimulatedMarketDataProvider(MarketDataProvider):
    def __init__(self, universe: list[dict[str, Any]], seed: int = 42):
        self.universe = universe
        self.base_seed = seed
        self._cache: dict[str, SimulatedDay] = {}

    def _rng_for_date(self, trading_date: str, extra: str = "") -> random.Random:
        digest = hashlib.sha256(f"{self.base_seed}:{trading_date}:{extra}".encode()).hexdigest()
        return random.Random(int(digest[:12], 16))

    def generate_day(self, trading_date: str, force_regime: MarketRegime | None = None) -> SimulatedDay:
        cache_key = f"{trading_date}:{force_regime.value if force_regime else 'auto'}"
        if cache_key in self._cache:
            return self._cache[cache_key]

        rng = self._rng_for_date(trading_date)
        archetype = force_regime or ARCHETYPES[rng.randrange(len(ARCHETYPES))]

        y, m, d = [int(x) for x in trading_date.split("-")]
        start_dt = datetime(y, m, d, 9, 15, tzinfo=IST)

        # Occasional mid-day shock event (~28% of days)
        shock_bar = rng.randint(24, 48) if rng.random() < 0.28 else None
        shock_news: NewsItem | None = None

        snapshots: list[dict[str, Any]] = []
        candles_by_symbol: dict[str, list[Candle]] = {}
        news_items: list[NewsItem] = []

        # Market-level opening news
        mkt_tpl, mkt_sent, mkt_imp = rng.choice(NEWS_TEMPLATES[archetype])
        news_items.append(
            NewsItem(
                timestamp=(start_dt - timedelta(minutes=18)).isoformat(),
                symbol="MARKET",
                headline=mkt_tpl.format(sym="NIFTY50"),
                sentiment=mkt_sent,
                impact=mkt_imp,
            )
        )

        # Pick 3-4 stocks to have extra catalyst/volatility today
        hot_symbols = {
            row["symbol"] for row in rng.sample(self.universe, k=min(4, len(self.universe)))
        }

        for row in self.universe:
            sym = row["symbol"]
            srng = self._rng_for_date(trading_date, sym)
            prev_close = float(row["ref_price"]) * srng.uniform(0.97, 1.03)
            base_atr_pct = float(row.get("base_atr_pct", 1.8))
            is_hot = sym in hot_symbols
            effective_atr_pct = base_atr_pct * (srng.uniform(1.15, 1.55) if is_hot else srng.uniform(0.82, 1.15))

            if archetype == MarketRegime.TRENDING_UP:
                gap_pct = srng.uniform(0.25, 1.85) if is_hot else srng.uniform(-0.3, 0.9)
            elif archetype == MarketRegime.TRENDING_DOWN:
                gap_pct = srng.uniform(-1.95, -0.30) if is_hot else srng.uniform(-0.9, 0.3)
            elif archetype == MarketRegime.VOLATILE_BREAKOUT:
                gap_pct = srng.uniform(-1.2, 1.2)
            else:
                gap_pct = srng.uniform(-0.85, 0.85)

            open_price = _round_tick(prev_close * (1.0 + gap_pct / 100.0))
            rvol = srng.uniform(1.45, 2.75) if is_hot else srng.uniform(0.85, 1.40)
            spread_bps = srng.uniform(2.5, 6.5) if is_hot else srng.uniform(3.5, 9.5)

            if is_hot:
                tpl, sent, imp = srng.choice(NEWS_TEMPLATES[archetype])
                news_items.append(
                    NewsItem(
                        timestamp=(start_dt - timedelta(minutes=srng.randint(8, 25))).isoformat(),
                        symbol=sym,
                        headline=tpl.format(sym=sym),
                        sentiment=round(max(-1.0, min(1.0, sent + srng.uniform(-0.12, 0.12))), 2),
                        impact=imp,
                    )
                )

            # Generate 75 five-minute bars
            per_bar_sigma = (effective_atr_pct / 100.0) / math.sqrt(36.0)
            avg_bar_vol = int((float(row["avg_daily_vol"]) / 75.0) * rvol)
            candles: list[Candle] = []
            price = open_price
            # Slight directional bias sign for breakout stocks
            brk_dir = 1.0 if srng.random() > 0.45 else -1.0

            for i in range(75):
                bar_dt = start_dt + timedelta(minutes=5 * i)
                # U-shaped NSE intraday volume profile (higher open & close)
                u_mult = 1.0 + 1.1 * ((i - 37) / 37.0) ** 2
                drift = 0.0
                vol_scale = 1.0

                if archetype == MarketRegime.TRENDING_UP:
                    if i < 3:
                        drift = 0.0007
                        vol_scale = 1.15
                    elif i < 55:
                        drift = 0.00055 if is_hot else 0.0003
                        # occasional pullback bar for VWAP pullback entries
                        if i in (10, 11, 22, 23, 36):
                            drift = -0.00065
                        vol_scale = 1.05
                    else:
                        drift = 0.0001
                elif archetype == MarketRegime.TRENDING_DOWN:
                    if i < 3:
                        drift = -0.0007
                        vol_scale = 1.15
                    elif i < 55:
                        drift = -0.00055 if is_hot else -0.0003
                        if i in (10, 11, 22, 23, 36):
                            drift = 0.00065
                        vol_scale = 1.05
                    else:
                        drift = -0.0001
                elif archetype == MarketRegime.VOLATILE_BREAKOUT:
                    if i < 14:
                        # Tight squeeze coil
                        drift = 0.00005 * math.sin(i * 1.4)
                        vol_scale = 0.48
                    elif i < 48:
                        drift = brk_dir * (0.00085 if is_hot else 0.00045)
                        vol_scale = 1.45
                        u_mult *= 1.35
                    else:
                        drift = brk_dir * 0.00015
                elif archetype == MarketRegime.MEAN_REVERTING:
                    anchor = open_price
                    drift = -0.14 * ((price - anchor) / max(1.0, anchor))
                    vol_scale = 0.85
                else:  # CHOPPY_AVOID
                    drift = 0.0004 * math.sin(i * 1.7)
                    vol_scale = 0.72

                # Inject sudden mid-day news shock if triggered
                if shock_bar is not None and i == shock_bar and is_hot and shock_news is None:
                    shock_sign = -1.0 if archetype == MarketRegime.TRENDING_UP else 1.0
                    drift += shock_sign * 0.0085
                    vol_scale = 2.6
                    u_mult *= 2.4
                    shock_news = NewsItem(
                        timestamp=bar_dt.isoformat(),
                        symbol=sym,
                        headline=f"FLASH: Unexpected intraday regulatory/order headline hits {sym}",
                        sentiment=round(shock_sign * 0.82, 2),
                        impact="HIGH",
                    )

                ret = drift + srng.gauss(0.0, per_bar_sigma * vol_scale)
                bar_open = price
                bar_close = _round_tick(bar_open * (1.0 + ret))
                wick_up = abs(srng.gauss(0.0, per_bar_sigma * vol_scale * 0.65)) * bar_open
                wick_dn = abs(srng.gauss(0.0, per_bar_sigma * vol_scale * 0.65)) * bar_open
                bar_high = _round_tick(max(bar_open, bar_close) + wick_up)
                bar_low = _round_tick(min(bar_open, bar_close) - wick_dn)
                bar_vol = max(1000, int(avg_bar_vol * u_mult * srng.uniform(0.7, 1.55)))
                if (archetype == MarketRegime.VOLATILE_BREAKOUT and 14 <= i <= 26) or (
                    i == 3 and archetype in (MarketRegime.TRENDING_UP, MarketRegime.TRENDING_DOWN)
                ):
                    bar_vol = int(bar_vol * 1.95)

                candles.append(
                    Candle(
                        timestamp=bar_dt.isoformat(),
                        open=bar_open,
                        high=bar_high,
                        low=bar_low,
                        close=bar_close,
                        volume=bar_vol,
                    )
                )
                price = bar_close

            candles_by_symbol[sym] = candles
            snapshots.append(
                {
                    "symbol": sym,
                    "sector": row.get("sector", "General"),
                    "ltp": open_price,
                    "prev_close": round(prev_close, 2),
                    "atr_pct": round(effective_atr_pct, 2),
                    "rvol": round(rvol, 2),
                    "spread_bps": round(spread_bps, 2),
                    "beta": float(row.get("beta", 1.0)),
                    "circuit_pct": float(row.get("circuit_pct", 10.0)),
                    "regime_hint": archetype.value,
                }
            )

        day = SimulatedDay(
            trading_date=trading_date,
            archetype=archetype,
            snapshots=snapshots,
            news=news_items,
            candles_by_symbol=candles_by_symbol,
            shock_bar_index=shock_bar,
            shock_news=shock_news,
        )
        self._cache[cache_key] = day
        return day

    def get_premarket_snapshots(self, trading_date: str) -> list[dict[str, Any]]:
        return self.generate_day(trading_date).snapshots

    def get_news_feed(self, trading_date: str) -> list[NewsItem]:
        return self.generate_day(trading_date).news

    def get_intraday_candles(self, trading_date: str, symbol: str) -> list[Candle]:
        return self.generate_day(trading_date).candles_by_symbol.get(symbol, [])
