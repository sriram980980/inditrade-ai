"""Abstract broker execution adapter interface."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from inditrade.models import OrderRecord, Side, TradingMode


class BrokerAdapter(ABC):
    mode: TradingMode

    @abstractmethod
    def get_available_margin(self) -> float:
        """Return available intraday MIS margin (pre-leverage cash equity in INR)."""

    @abstractmethod
    def place_order(
        self,
        trading_date: str,
        timestamp: str,
        symbol: str,
        side: Side,
        quantity: int,
        reference_price: float,
        strategy_id: str = "",
        reason: str = "",
        client_tag: str = "",
    ) -> OrderRecord:
        """Place a market/limit MIS intraday order."""

    @abstractmethod
    def get_positions(self) -> list[dict[str, Any]]:
        """Return live broker positions for reconciliation."""

    @abstractmethod
    def health_check(self) -> dict[str, Any]:
        """Return adapter readiness/connectivity details."""
