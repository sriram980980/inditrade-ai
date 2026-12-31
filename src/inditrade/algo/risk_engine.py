"""Deterministic non-overridable risk firewall and position sizing math engine."""

from __future__ import annotations

import math
from typing import Any

from inditrade.fees import ZerodhaFeeCalculator
from inditrade.models import RiskMath, Side, StrategySignal


class RiskEngine:
    """Hard algorithmic risk guardrails. The LLM agent CANNOT bypass these checks."""

    def __init__(self, risk_cfg: dict[str, Any], fee_calc: ZerodhaFeeCalculator):
        self.cfg = risk_cfg
        self.fee_calc = fee_calc
        self.max_stocks_per_day = int(risk_cfg.get("max_stocks_per_day", 3))
        self.max_trades_per_day = int(risk_cfg.get("max_trades_per_day", 3))
        self.max_trades_per_symbol = int(risk_cfg.get("max_trades_per_symbol", 1))
        self.max_concurrent_positions = int(risk_cfg.get("max_concurrent_positions", 2))
        self.risk_per_trade_pct = float(risk_cfg.get("risk_per_trade_pct", 0.008))
        self.max_daily_loss_pct = float(risk_cfg.get("max_daily_loss_pct", 0.020))
        self.max_daily_profit_lock_pct = float(risk_cfg.get("max_daily_profit_lock_pct", 0.040))
        self.max_consecutive_losses = int(risk_cfg.get("max_consecutive_losses", 2))
        self.intraday_leverage = float(risk_cfg.get("intraday_leverage", 4.0))
        self.max_position_capital_pct = float(risk_cfg.get("max_position_capital_pct", 0.45))
        self.min_rr_ratio = float(risk_cfg.get("min_risk_reward_ratio", 1.6))
        self.min_confidence = float(risk_cfg.get("min_confidence_to_trade", 0.70))
        self.min_net_expectancy_inr = float(risk_cfg.get("min_net_expectancy_inr", 150.0))
        self.circuit_buffer_pct = float(risk_cfg.get("circuit_buffer_pct", 0.015))
        self.use_fractional_kelly = bool(risk_cfg.get("use_fractional_kelly", True))
        self.kelly_fraction = float(risk_cfg.get("kelly_fraction", 0.25))
        self.trailing_activation_r = float(risk_cfg.get("trailing_stop_activation_r", 1.0))
        self.trailing_distance_r = float(risk_cfg.get("trailing_stop_distance_r", 0.8))

    def _effective_risk_pct(self, confidence: float, gross_rr: float, requested_risk_pct: float | None) -> float:
        base = min(self.risk_per_trade_pct, requested_risk_pct) if requested_risk_pct else self.risk_per_trade_pct
        if not self.use_fractional_kelly:
            return base
        # Conservative probability proxy mapped from confidence (0.50-0.90 -> p in 0.40-0.62)
        p = max(0.35, min(0.65, confidence * 0.68))
        q = 1.0 - p
        b = max(0.5, gross_rr)
        kelly = max(0.0, (p * b - q) / b)
        frac_kelly = kelly * self.kelly_fraction
        # Never exceed configured hard risk_per_trade_pct
        return max(0.0025, min(base, frac_kelly if frac_kelly > 0 else base * 0.5))

    def evaluate_signal(
        self,
        signal: StrategySignal,
        equity_inr: float,
        available_margin_inr: float,
        daily_realized_pnl_inr: float,
        trades_today: int,
        trades_for_symbol: int,
        open_positions: int,
        consecutive_losses: int,
        kill_switch_active: bool,
        requested_risk_pct: float | None = None,
        distance_to_circuit_pct: float = 5.0,
    ) -> RiskMath:
        entry = signal.entry_price
        sl = signal.stop_loss
        tgt = signal.target_price
        per_share_risk = abs(entry - sl)
        per_share_reward = abs(tgt - entry)
        gross_rr = per_share_reward / max(1e-6, per_share_risk)

        def _reject(reason: str, qty: int = 0) -> RiskMath:
            return RiskMath(
                symbol=signal.symbol,
                side=signal.side,
                entry_price=entry,
                stop_loss=sl,
                target_price=tgt,
                quantity=qty,
                notional_value=round(entry * qty, 2),
                margin_required=round((entry * qty) / max(1.0, self.intraday_leverage), 2),
                max_loss_gross_inr=round(per_share_risk * qty, 2),
                max_loss_net_inr=round(per_share_risk * qty, 2),
                max_profit_gross_inr=round(per_share_reward * qty, 2),
                max_profit_net_inr=round(per_share_reward * qty, 2),
                estimated_round_trip_charges_inr=0.0,
                risk_reward_gross=round(gross_rr, 2),
                risk_reward_net=0.0,
                risk_pct_of_equity=0.0,
                approved=False,
                rejection_reason=reason,
            )

        if kill_switch_active:
            return _reject("Kill-switch is ACTIVE")
        if equity_inr <= 0:
            return _reject("Account equity is zero")
        if signal.confidence < self.min_confidence:
            return _reject(f"Confidence {signal.confidence:.2f} below min {self.min_confidence:.2f}")
        if daily_realized_pnl_inr <= -(equity_inr * self.max_daily_loss_pct):
            return _reject(f"Daily loss kill-switch hit (₹{daily_realized_pnl_inr:,.2f})")
        if daily_realized_pnl_inr >= (equity_inr * self.max_daily_profit_lock_pct):
            return _reject(f"Daily profit lock reached (+₹{daily_realized_pnl_inr:,.2f})")
        if consecutive_losses >= self.max_consecutive_losses:
            return _reject(f"Consecutive loss lockout ({consecutive_losses}/{self.max_consecutive_losses})")
        if trades_today >= self.max_trades_per_day:
            return _reject(f"Max daily trades reached ({trades_today}/{self.max_trades_per_day})")
        if trades_for_symbol >= self.max_trades_per_symbol:
            return _reject(f"Max trades for {signal.symbol} reached ({trades_for_symbol})")
        if open_positions >= self.max_concurrent_positions:
            return _reject(f"Max concurrent positions reached ({open_positions}/{self.max_concurrent_positions})")
        if distance_to_circuit_pct < (self.circuit_buffer_pct * 100.0):
            return _reject(f"Too close to NSE circuit limit ({distance_to_circuit_pct:.2f}% away)")
        if per_share_risk <= 0.05:
            return _reject("Stop-loss distance too tight / invalid")
        if (signal.side == Side.BUY and (sl >= entry or tgt <= entry)) or (
            signal.side == Side.SELL and (sl <= entry or tgt >= entry)
        ):
            return _reject("Invalid stop-loss / target direction relative to entry")

        # Remaining daily loss budget
        max_day_loss_inr = equity_inr * self.max_daily_loss_pct
        remaining_loss_budget = max(0.0, max_day_loss_inr + daily_realized_pnl_inr)
        eff_risk_pct = self._effective_risk_pct(signal.confidence, gross_rr, requested_risk_pct)
        rupee_risk_budget = min(equity_inr * eff_risk_pct, remaining_loss_budget)
        if rupee_risk_budget < 50.0:
            return _reject("Remaining daily loss budget exhausted")

        qty_by_risk = int(math.floor(rupee_risk_budget / per_share_risk))
        max_notional = min(
            equity_inr * self.max_position_capital_pct * self.intraday_leverage,
            available_margin_inr * self.intraday_leverage * 0.90,
        )
        qty_by_margin = int(math.floor(max_notional / max(0.01, entry)))
        qty = min(qty_by_risk, qty_by_margin)
        if qty < 1:
            return _reject("Calculated position size < 1 share within risk/margin caps")

        notional = entry * qty
        margin_req = notional / max(1.0, self.intraday_leverage)

        fees_sl = self.fee_calc.calculate_round_trip(signal.side, entry, sl, qty).total_charges
        fees_tgt = self.fee_calc.calculate_round_trip(signal.side, entry, tgt, qty).total_charges
        max_loss_gross = per_share_risk * qty
        max_loss_net = max_loss_gross + fees_sl
        max_profit_gross = per_share_reward * qty
        max_profit_net = max_profit_gross - fees_tgt
        net_rr = max_profit_net / max(1e-6, max_loss_net)

        if max_profit_net < self.min_net_expectancy_inr:
            return _reject(
                f"Expected net profit ₹{max_profit_net:.2f} below min ₹{self.min_net_expectancy_inr:.2f} after Zerodha charges",
                qty=qty,
            )
        if net_rr < self.min_rr_ratio:
            return _reject(
                f"Net R:R {net_rr:.2f} (after ₹{fees_tgt:.2f} fees) below min {self.min_rr_ratio:.2f}",
                qty=qty,
            )

        return RiskMath(
            symbol=signal.symbol,
            side=signal.side,
            entry_price=round(entry, 2),
            stop_loss=round(sl, 2),
            target_price=round(tgt, 2),
            quantity=qty,
            notional_value=round(notional, 2),
            margin_required=round(margin_req, 2),
            max_loss_gross_inr=round(max_loss_gross, 2),
            max_loss_net_inr=round(max_loss_net, 2),
            max_profit_gross_inr=round(max_profit_gross, 2),
            max_profit_net_inr=round(max_profit_net, 2),
            estimated_round_trip_charges_inr=round(fees_tgt, 2),
            risk_reward_gross=round(gross_rr, 2),
            risk_reward_net=round(net_rr, 2),
            risk_pct_of_equity=round((max_loss_net / equity_inr) * 100.0, 2),
            approved=True,
            rejection_reason="",
        )

    def compute_trailing_stop(
        self,
        direction: Side,
        entry_price: float,
        initial_stop: float,
        current_stop: float,
        high_price: float,
        low_price: float,
    ) -> tuple[float, bool]:
        """Moves SL to breakeven at +1R, then trails behind extreme price."""
        one_r = max(0.10, abs(entry_price - initial_stop))
        if direction == Side.BUY:
            favorable = high_price - entry_price
            if favorable >= self.trailing_activation_r * one_r:
                candidate = max(entry_price, high_price - self.trailing_distance_r * one_r)
                candidate = round(round(candidate / 0.05) * 0.05, 2)
                if candidate > current_stop:
                    return candidate, True
        else:
            favorable = entry_price - low_price
            if favorable >= self.trailing_activation_r * one_r:
                candidate = min(entry_price, low_price + self.trailing_distance_r * one_r)
                candidate = round(round(candidate / 0.05) * 0.05, 2)
                if candidate < current_stop:
                    return candidate, True
        return current_stop, False
