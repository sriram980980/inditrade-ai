"""Pre-market & opening-range volatility screener for NSE intraday stocks."""

from __future__ import annotations

from typing import Any

from inditrade.models import MarketRegime, NewsItem, SymbolCandidate


class VolatilityScreener:
    """Filters liquid NSE stocks and ranks the most volatile tradable candidates."""

    def __init__(self, screener_cfg: dict[str, Any] | None = None):
        cfg = screener_cfg or {}
        self.top_n = int(cfg.get("top_candidates_for_llm", 6))
        self.min_price = float(cfg.get("min_price_inr", 120.0))
        self.max_price = float(cfg.get("max_price_inr", 8000.0))
        self.min_atr_pct = float(cfg.get("min_atr_pct", 1.2))
        self.min_rvol = float(cfg.get("min_rvol", 1.25))
        self.max_spread_bps = float(cfg.get("max_spread_bps", 12.0))
        self.max_gap_pct = float(cfg.get("max_gap_pct", 6.0))

    def rank_candidates(
        self,
        snapshots: list[dict[str, Any]],
        news_items: list[NewsItem] | None = None,
    ) -> list[SymbolCandidate]:
        news_by_sym: dict[str, list[NewsItem]] = {}
        for n in news_items or []:
            news_by_sym.setdefault(n.symbol, []).append(n)

        candidates: list[SymbolCandidate] = []
        for s in snapshots:
            ltp = float(s["ltp"])
            prev_close = float(s["prev_close"])
            gap_pct = ((ltp - prev_close) / max(0.01, prev_close)) * 100.0
            atr_pct = float(s["atr_pct"])
            rvol = float(s["rvol"])
            spread_bps = float(s.get("spread_bps", 5.0))
            circuit_pct = float(s.get("circuit_pct", 10.0))
            dist_to_circuit = max(0.0, circuit_pct - abs(gap_pct))

            # Hard quality & liquidity gates
            if ltp < self.min_price or ltp > self.max_price:
                continue
            if spread_bps > self.max_spread_bps:
                continue
            if abs(gap_pct) > self.max_gap_pct:
                continue
            if dist_to_circuit < 2.0:
                continue
            if atr_pct < self.min_atr_pct or rvol < self.min_rvol:
                continue

            sym_news = news_by_sym.get(s["symbol"], [])
            if sym_news:
                sentiment = sum(n.sentiment for n in sym_news) / len(sym_news)
                summary = sym_news[0].headline[:100]
            else:
                sentiment = 0.0
                summary = "No material news"

            # Composite volatility + liquidity + catalyst score (0-100)
            vol_score = (
                min(40.0, atr_pct * 12.0)
                + min(30.0, (rvol - 1.0) * 20.0)
                + min(15.0, abs(gap_pct) * 4.0)
                + min(15.0, abs(sentiment) * 15.0)
                - max(0.0, (spread_bps - 4.0) * 1.2)
            )
            vol_score = round(max(0.0, min(100.0, vol_score)), 2)

            candidates.append(
                SymbolCandidate(
                    symbol=s["symbol"],
                    sector=s.get("sector", "General"),
                    ltp=round(ltp, 2),
                    prev_close=round(prev_close, 2),
                    gap_pct=round(gap_pct, 2),
                    atr_pct=round(atr_pct, 2),
                    rvol=round(rvol, 2),
                    spread_bps=round(spread_bps, 2),
                    beta=float(s.get("beta", 1.0)),
                    circuit_pct=circuit_pct,
                    distance_to_circuit_pct=round(dist_to_circuit, 2),
                    volatility_score=vol_score,
                    news_sentiment=round(sentiment, 2),
                    news_summary=summary,
                    regime_hint=MarketRegime(s.get("regime_hint", MarketRegime.CHOPPY_AVOID.value)),
                )
            )

        candidates.sort(key=lambda c: c.volatility_score, reverse=True)
        return candidates[: self.top_n]
