"""Realistic Paper Trading Broker with slippage, Zerodha charges, and SQLite ledger."""

from __future__ import annotations

import uuid
from typing import Any

from inditrade.broker.base import BrokerAdapter
from inditrade.fees import ZerodhaFeeCalculator
from inditrade.models import OrderRecord, OrderStatus, Side, TradeStatus, TradingMode
from inditrade.storage import Storage


class PaperBroker(BrokerAdapter):
    mode = TradingMode.PAPER

    def __init__(self, storage: Storage, fee_calc: ZerodhaFeeCalculator, intraday_leverage: float = 4.0):
        self.storage = storage
        self.fee_calc = fee_calc
        self.intraday_leverage = intraday_leverage

    def get_available_margin(self) -> float:
        equity = self.storage.get_equity()
        open_trades = self.storage.list_trades(status=TradeStatus.OPEN, mode=TradingMode.PAPER)
        used_margin = sum((t.entry_price * t.quantity) / max(1.0, self.intraday_leverage) for t in open_trades)
        return round(max(0.0, equity - used_margin), 2)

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
        if quantity <= 0:
            raise ValueError("Order quantity must be positive")

        fill_price = self.fee_calc.apply_paper_slippage(side, reference_price)
        slippage_inr = round(abs(fill_price - reference_price) * quantity, 2)
        leg_fee = self.fee_calc.calculate_leg(side, fill_price, quantity)
        oid = f"PPR-{uuid.uuid4().hex[:10].upper()}"
        order = OrderRecord(
            order_id=oid,
            client_tag=client_tag or oid[:16],
            trading_date=trading_date,
            timestamp=timestamp,
            mode=TradingMode.PAPER,
            symbol=symbol,
            side=side,
            quantity=quantity,
            requested_price=round(reference_price, 2),
            fill_price=fill_price,
            slippage_inr=slippage_inr,
            status=OrderStatus.COMPLETE,
            product="MIS",
            strategy_id=strategy_id,
            reason=reason,
            charges=leg_fee.total_charges,
            broker_order_id=f"SIM-{oid}",
        )
        self.storage.save_order(order)
        return order

    def get_positions(self) -> list[dict[str, Any]]:
        open_trades = self.storage.list_trades(status=TradeStatus.OPEN, mode=TradingMode.PAPER)
        return [
            {
                "symbol": t.symbol,
                "direction": t.direction.value,
                "quantity": t.quantity,
                "entry_price": t.entry_price,
                "stop_loss": t.stop_loss,
                "target_price": t.target_price,
                "product": "MIS",
            }
            for t in open_trades
        ]

    def health_check(self) -> dict[str, Any]:
        return {
            "broker": "PaperBroker",
            "mode": self.mode.value,
            "connected": True,
            "equity_inr": self.storage.get_equity(),
            "available_margin_inr": self.get_available_margin(),
        }
