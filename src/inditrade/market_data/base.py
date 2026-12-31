"""Abstract market data provider interface."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from inditrade.models import Candle, NewsItem


class MarketDataProvider(ABC):
    @abstractmethod
    def get_premarket_snapshots(self, trading_date: str) -> list[dict[str, Any]]:
        """Return pre-market/opening snapshot dicts for universe screening."""

    @abstractmethod
    def get_news_feed(self, trading_date: str) -> list[NewsItem]:
        """Return relevant market/stock news items for the session."""

    @abstractmethod
    def get_intraday_candles(self, trading_date: str, symbol: str) -> list[Candle]:
        """Return ordered 5-min intraday candles (09:15 to 15:30 IST)."""
