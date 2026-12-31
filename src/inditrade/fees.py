"""Zerodha NSE Equity Intraday (MIS) statutory fee and tax calculator."""

from __future__ import annotations

from inditrade.models import FeeBreakdown, Side


class ZerodhaFeeCalculator:
    """Computes exact brokerage, STT, NSE ETC+IPFT, SEBI fee, stamp duty, and GST."""

    def __init__(self, fee_cfg: dict[str, float] | None = None):
        cfg = fee_cfg or {}
        self.brokerage_cap = float(cfg.get("brokerage_per_order_cap_inr", 20.0))
        self.brokerage_pct = float(cfg.get("brokerage_pct", 0.0003))
        self.stt_sell_pct = float(cfg.get("stt_sell_pct", 0.00025))
        self.exchange_txn_pct = float(cfg.get("exchange_txn_pct", 0.0000297))
        self.sebi_turnover_pct = float(cfg.get("sebi_turnover_pct", 0.000001))
        self.stamp_duty_buy_pct = float(cfg.get("stamp_duty_buy_pct", 0.00003))
        self.gst_pct = float(cfg.get("gst_pct", 0.18))
        self.slippage_bps_paper = float(cfg.get("slippage_bps_paper", 3.0))

    def calculate_leg(self, side: Side, price: float, quantity: int) -> FeeBreakdown:
        turnover = max(0.0, price * quantity)
        if turnover == 0 or quantity <= 0:
            return FeeBreakdown(
                turnover=0,
                brokerage=0,
                stt=0,
                exchange_txn=0,
                sebi_fee=0,
                stamp_duty=0,
                gst=0,
                total_charges=0,
                breakeven_points=0,
            )

        brokerage = min(self.brokerage_cap, turnover * self.brokerage_pct)
        stt = turnover * self.stt_sell_pct if side == Side.SELL else 0.0
        exchange_txn = turnover * self.exchange_txn_pct
        sebi_fee = turnover * self.sebi_turnover_pct
        stamp_duty = turnover * self.stamp_duty_buy_pct if side == Side.BUY else 0.0
        gst = (brokerage + exchange_txn + sebi_fee) * self.gst_pct
        total = brokerage + stt + exchange_txn + sebi_fee + stamp_duty + gst
        return FeeBreakdown(
            turnover=round(turnover, 2),
            brokerage=round(brokerage, 2),
            stt=round(stt, 2),
            exchange_txn=round(exchange_txn, 2),
            sebi_fee=round(sebi_fee, 2),
            stamp_duty=round(stamp_duty, 2),
            gst=round(gst, 2),
            total_charges=round(total, 2),
            breakeven_points=round(total / quantity, 4),
        )

    def calculate_round_trip(
        self,
        direction: Side,
        entry_price: float,
        exit_price: float,
        quantity: int,
    ) -> FeeBreakdown:
        if quantity <= 0:
            return self.calculate_leg(direction, 0.0, 0)
        entry_leg = self.calculate_leg(direction, entry_price, quantity)
        exit_side = Side.SELL if direction == Side.BUY else Side.BUY
        exit_leg = self.calculate_leg(exit_side, exit_price, quantity)
        total = entry_leg.total_charges + exit_leg.total_charges
        return FeeBreakdown(
            turnover=round(entry_leg.turnover + exit_leg.turnover, 2),
            brokerage=round(entry_leg.brokerage + exit_leg.brokerage, 2),
            stt=round(entry_leg.stt + exit_leg.stt, 2),
            exchange_txn=round(entry_leg.exchange_txn + exit_leg.exchange_txn, 2),
            sebi_fee=round(entry_leg.sebi_fee + exit_leg.sebi_fee, 2),
            stamp_duty=round(entry_leg.stamp_duty + exit_leg.stamp_duty, 2),
            gst=round(entry_leg.gst + exit_leg.gst, 2),
            total_charges=round(total, 2),
            breakeven_points=round(total / quantity, 4),
        )

    def apply_paper_slippage(self, side: Side, price: float, extra_bps: float = 0.0) -> float:
        bps = (self.slippage_bps_paper + extra_bps) / 10000.0
        if side == Side.BUY:
            slipped = price * (1.0 + bps)
        else:
            slipped = price * (1.0 - bps)
        # Round to NSE tick size Rs 0.05
        return round(round(slipped / 0.05) * 0.05, 2)
