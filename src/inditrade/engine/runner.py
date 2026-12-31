"""Autonomous Intraday Trading Engine & Multi-Day Paper Soak Runner."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta
from typing import Any

from inditrade.algo.regime import classify_regime
from inditrade.algo.risk_engine import RiskEngine
from inditrade.algo.screener import VolatilityScreener
from inditrade.algo.strategies import StrategyRegistry
from inditrade.broker.base import BrokerAdapter
from inditrade.broker.paper import PaperBroker
from inditrade.broker.zerodha_kite import ZerodhaKiteBroker
from inditrade.broker.zerodha_mcp import KiteMCPClient
from inditrade.clock import IST, MarketClock
from inditrade.config import AppConfig
from inditrade.engine.promotion_gate import PromotionGateEvaluator
from inditrade.fees import ZerodhaFeeCalculator
from inditrade.llm.governor import LLMGovernor
from inditrade.llm.orchestrator import LLMOrchestrator
from inditrade.llm.providers import build_llm_provider
from inditrade.market_data.simulator import SimulatedMarketDataProvider
from inditrade.models import (
    DailySummary,
    MarketRegime,
    Side,
    TradeRecord,
    TradeStatus,
    TradingMode,
)
from inditrade.storage import Storage


class TradingEngine:
    def __init__(self, config: AppConfig, seed: int = 42):
        self.config = config
        self.storage = Storage(
            db_path=config.db_file,
            initial_capital_inr=config.env.initial_capital_inr,
        )
        self.clock = MarketClock(config.schedule)
        self.fee_calc = ZerodhaFeeCalculator(config.fees)
        self.risk_engine = RiskEngine(config.risk, self.fee_calc)
        self.screener = VolatilityScreener(config.screener)
        self.strategies = StrategyRegistry(config.strategies)
        self.simulator = SimulatedMarketDataProvider(config.universe, seed=seed)

        self.paper_broker = PaperBroker(
            self.storage,
            self.fee_calc,
            intraday_leverage=float(config.risk.get("intraday_leverage", 4.0)),
        )
        self.kite_broker = ZerodhaKiteBroker(
            api_key=config.env.kite_api_key,
            access_token=config.env.kite_access_token,
            algo_id=config.env.kite_algo_id,
            exchange=str(config.system.get("system", {}).get("exchange", "NSE")),
            live_enabled=config.env.live_trading_approved,
        )
        self.kite_mcp = KiteMCPClient(
            mcp_url=config.env.kite_mcp_url,
            bearer_token=config.env.kite_mcp_bearer_token,
            enabled=config.env.kite_mcp_enabled,
        )

        self.llm_governor = LLMGovernor(
            storage=self.storage,
            max_daily_calls=config.env.llm_max_daily_calls,
            max_daily_tokens=config.env.llm_max_daily_tokens,
            max_daily_cost_usd=config.env.llm_max_daily_cost_usd,
            usd_to_inr=float(config.llm_cfg.get("usd_to_inr", 85.0)),
            allowed_triggers=config.llm_cfg.get("allowed_event_triggers"),
            event_cooldown_seconds=int(config.llm_cfg.get("event_cooldown_seconds", 900)),
        )
        llm_provider = build_llm_provider(
            provider_name=config.env.llm_provider,
            model=config.env.llm_model,
            api_key=config.env.llm_api_key,
            base_url=config.env.llm_base_url,
        )
        enabled_strat_ids = [
            s["id"] for s in self.strategies.list_enabled() if s["id"] != "no_trade_defensive"
        ]
        self.llm = LLMOrchestrator(
            provider=llm_provider,
            governor=self.llm_governor,
            storage=self.storage,
            max_stocks_per_day=int(config.risk.get("max_stocks_per_day", 3)),
            min_confidence=float(config.risk.get("min_confidence_to_trade", 0.70)),
            available_strategies=enabled_strat_ids,
        )
        self.promotion = PromotionGateEvaluator(config.promotion, self.storage, config.env)
        self._last_candidates: list[dict[str, Any]] = []

    def current_mode(self) -> TradingMode:
        raw = self.storage.get_state("mode", TradingMode.PAPER.value)
        return TradingMode.LIVE if raw == TradingMode.LIVE.value else TradingMode.PAPER

    def active_broker(self) -> BrokerAdapter:
        if self.current_mode() == TradingMode.LIVE:
            gate = self.promotion.evaluate()
            if not gate["ready_for_live"]:
                raise RuntimeError("LIVE mode requested, but Paper-to-Live Promotion Gate is NOT passed.")
            return self.kite_broker
        return self.paper_broker

    def _close_trade(
        self,
        broker: BrokerAdapter,
        trade: TradeRecord,
        trading_date: str,
        timestamp: str,
        exit_ref_price: float,
        reason: str,
    ) -> TradeRecord:
        exit_side = Side.SELL if trade.direction == Side.BUY else Side.BUY
        order = broker.place_order(
            trading_date=trading_date,
            timestamp=timestamp,
            symbol=trade.symbol,
            side=exit_side,
            quantity=trade.quantity,
            reference_price=exit_ref_price,
            strategy_id=trade.strategy_id,
            reason=reason,
            client_tag=f"EXIT_{trade.trade_id[-6:]}",
        )
        if trade.direction == Side.BUY:
            gross = (order.fill_price - trade.entry_price) * trade.quantity
        else:
            gross = (trade.entry_price - order.fill_price) * trade.quantity

        rt_fees = self.fee_calc.calculate_round_trip(
            trade.direction, trade.entry_price, order.fill_price, trade.quantity
        )
        net = gross - rt_fees.total_charges
        one_r = max(1.0, abs(trade.entry_price - trade.initial_stop_loss) * trade.quantity)

        trade.exit_time = timestamp
        trade.exit_price = order.fill_price
        trade.exit_reason = reason
        trade.gross_pnl_inr = round(gross, 2)
        trade.total_charges_inr = round(rt_fees.total_charges, 2)
        trade.net_pnl_inr = round(net, 2)
        trade.r_multiple = round(net / one_r, 2)
        trade.status = TradeStatus.CLOSED
        trade.exit_order_id = order.order_id
        self.storage.save_trade(trade)

        new_equity = self.storage.get_equity() + net
        self.storage.set_equity(new_equity)

        self.storage.log_event(
            trading_date,
            "TRADE",
            "EXIT",
            f"CLOSED {trade.symbol} ({trade.direction.value} x{trade.quantity}) @ ₹{order.fill_price:.2f} | {reason} | Net ₹{net:+.2f} (Fees ₹{rt_fees.total_charges:.2f}, {trade.r_multiple:+.2f}R)",
            payload={"trade_id": trade.trade_id, "net_pnl": trade.net_pnl_inr, "fees": trade.total_charges_inr},
            timestamp=timestamp,
        )
        return trade

    def simulate_trading_day(
        self,
        trading_date: str,
        force_regime: MarketRegime | None = None,
    ) -> DailySummary:
        """Runs a complete autonomous NSE intraday session (08:55–15:40 IST)."""
        broker = self.paper_broker
        mode = TradingMode.PAPER
        sim_day = self.simulator.generate_day(trading_date, force_regime=force_regime)
        start_equity = self.storage.get_equity()
        y, m, d = [int(x) for x in trading_date.split("-")]
        pre_ts = datetime(y, m, d, 8, 58, tzinfo=IST).isoformat()
        eod_ts = datetime(y, m, d, 15, 40, tzinfo=IST).isoformat()

        # 1. Pre-market volatility screening (pure algorithmic, 0 LLM tokens)
        candidates = self.screener.rank_candidates(sim_day.snapshots, sim_day.news)
        self._last_candidates = [c.model_dump() for c in candidates]
        self.storage.log_event(
            trading_date,
            "INFO",
            "SCREENER",
            f"Ranked {len(candidates)} volatile NSE candidates (regime hint: {sim_day.archetype.value}). Top: {', '.join(c.symbol for c in candidates[:3])}",
            timestamp=pre_ts,
        )

        # 2. ONE compact LLM call to select 0..3 stocks or abstain (NO_TRADE)
        plan = self.llm.create_daily_plan(
            trading_date=trading_date,
            mode=mode,
            equity_inr=start_equity,
            candidates=candidates,
            news=sim_day.news,
            timestamp=pre_ts,
        )
        self.storage.log_event(
            trading_date,
            "LLM",
            "PLAN",
            (
                f"LLM Plan [{plan.market_bias}, conf={plan.market_confidence:.2f}]: "
                + (
                    f"Selected {', '.join(f'{s.symbol}({s.strategy_id}/{s.direction.value})' for s in plan.selected_stocks)}"
                    if plan.should_trade
                    else f"NO_TRADE — {plan.no_trade_reason}"
                )
            ),
            payload={"tokens": plan.llm_tokens_used, "cost_usd": plan.llm_cost_usd},
            timestamp=pre_ts,
        )

        daily_realized = 0.0
        trades_today = 0
        trades_per_symbol: dict[str, int] = {}
        consecutive_losses = 0
        halted_for_day = False
        kill_switch_hit = False
        open_trades: dict[str, TradeRecord] = {}
        closed_trades: list[TradeRecord] = []
        blocked_symbols: set[str] = set()
        cand_map = {c.symbol: c for c in candidates}
        drawdown_warned = False
        regime_shift_alerted = False

        # 3. Bar-by-bar autonomous execution loop (75 x 5-min bars = 09:15–15:30 IST)
        # Normal bars consume 0 LLM tokens!
        if plan.should_trade:
            for bar_idx in range(75):
                sample_sym = plan.selected_stocks[0].symbol
                bar_ts = sim_day.candles_by_symbol[sample_sym][bar_idx].timestamp
                bar_dt = datetime.fromisoformat(bar_ts)
                hhmm = bar_dt.strftime("%H:%M")
                epoch_sec = bar_dt.timestamp()

                # Check mid-day news shock interrupt -> wakes LLM once
                if (
                    sim_day.shock_bar_index is not None
                    and bar_idx == sim_day.shock_bar_index
                    and sim_day.shock_news is not None
                ):
                    sn = sim_day.shock_news
                    self.storage.log_event(
                        trading_date,
                        "ALERT",
                        "NEWS_SHOCK",
                        f"{sn.symbol}: {sn.headline} (sent={sn.sentiment:+.2f})",
                        timestamp=bar_ts,
                    )
                    resp = self.llm.handle_event_interrupt(
                        trading_date=trading_date,
                        trigger_type="NEWS_SHOCK",
                        details={"symbol": sn.symbol, "headline": sn.headline, "sentiment": sn.sentiment},
                        timestamp=bar_ts,
                        sim_epoch_seconds=epoch_sec,
                    )
                    action = resp["decision"].get("action", "HOLD_AND_MONITOR")
                    self.storage.log_event(
                        trading_date,
                        "LLM",
                        "EVENT_ACTION",
                        f"LLM News Shock decision -> {action} ({resp['call'].total_tokens} tokens)",
                        timestamp=bar_ts,
                    )
                    if action == "FLATTEN_AFFECTED":
                        blocked_symbols.add(sn.symbol)
                        if sn.symbol in open_trades:
                            bar_close = sim_day.candles_by_symbol[sn.symbol][bar_idx].close
                            tr = self._close_trade(
                                broker, open_trades.pop(sn.symbol), trading_date, bar_ts, bar_close, "LLM_NEWS_SHOCK_EXIT"
                            )
                            closed_trades.append(tr)
                            daily_realized += tr.net_pnl_inr
                            consecutive_losses = consecutive_losses + 1 if tr.net_pnl_inr <= 0 else 0
                    elif action == "HALT_NEW_ENTRIES":
                        halted_for_day = True

                # 3a. Manage open positions (trailing SL, SL/Target hit, 15:15 IST square-off)
                for sym in list(open_trades.keys()):
                    tr = open_trades[sym]
                    candle = sim_day.candles_by_symbol[sym][bar_idx]

                    # Mandatory intraday auto-square-off at 15:15 IST
                    if hhmm >= self.config.schedule.get("force_square_off", "15:15"):
                        closed = self._close_trade(
                            broker, tr, trading_date, bar_ts, candle.close, "EOD_AUTO_SQUARE_OFF"
                        )
                        open_trades.pop(sym)
                        closed_trades.append(closed)
                        daily_realized += closed.net_pnl_inr
                        consecutive_losses = consecutive_losses + 1 if closed.net_pnl_inr <= 0 else 0
                        continue

                    # Check stop-loss / target execution inside bar
                    exit_price: float | None = None
                    exit_reason = ""
                    if tr.direction == Side.BUY:
                        if candle.low <= tr.stop_loss:
                            exit_price = tr.stop_loss
                            exit_reason = "TRAILING_SL" if tr.trailing_activated else "STOP_LOSS"
                        elif candle.high >= tr.target_price:
                            exit_price = tr.target_price
                            exit_reason = "TARGET_HIT"
                    else:
                        if candle.high >= tr.stop_loss:
                            exit_price = tr.stop_loss
                            exit_reason = "TRAILING_SL" if tr.trailing_activated else "STOP_LOSS"
                        elif candle.low <= tr.target_price:
                            exit_price = tr.target_price
                            exit_reason = "TARGET_HIT"

                    if exit_price is not None:
                        closed = self._close_trade(broker, tr, trading_date, bar_ts, exit_price, exit_reason)
                        open_trades.pop(sym)
                        closed_trades.append(closed)
                        daily_realized += closed.net_pnl_inr
                        if closed.net_pnl_inr <= 0:
                            consecutive_losses += 1
                        else:
                            consecutive_losses = 0

                        # Hard risk kill-switch check
                        if daily_realized <= -(start_equity * self.risk_engine.max_daily_loss_pct):
                            kill_switch_hit = True
                            halted_for_day = True
                            self.storage.log_event(
                                trading_date,
                                "RISK",
                                "KILL_SWITCH",
                                f"Daily loss kill-switch triggered at ₹{daily_realized:,.2f}! Flattening remaining positions.",
                                timestamp=bar_ts,
                            )
                        elif not drawdown_warned and daily_realized <= -(start_equity * self.risk_engine.max_daily_loss_pct * 0.65):
                            drawdown_warned = True
                            self.llm.handle_event_interrupt(
                                trading_date,
                                "DRAWDOWN_WARNING",
                                {"daily_pnl_inr": round(daily_realized, 2), "limit_pct": self.risk_engine.max_daily_loss_pct},
                                timestamp=bar_ts,
                                sim_epoch_seconds=epoch_sec,
                            )
                        if consecutive_losses >= self.risk_engine.max_consecutive_losses and not halted_for_day:
                            halted_for_day = True
                            self.llm.handle_event_interrupt(
                                trading_date,
                                "CONSECUTIVE_LOSS",
                                {"consecutive_losses": consecutive_losses, "daily_pnl_inr": round(daily_realized, 2)},
                                timestamp=bar_ts,
                                sim_epoch_seconds=epoch_sec,
                            )
                        continue

                    # Update trailing stop (0 LLM tokens!)
                    new_sl, moved = self.risk_engine.compute_trailing_stop(
                        direction=tr.direction,
                        entry_price=tr.entry_price,
                        initial_stop=tr.initial_stop_loss,
                        current_stop=tr.stop_loss,
                        high_price=candle.high,
                        low_price=candle.low,
                    )
                    if moved:
                        tr.stop_loss = new_sl
                        tr.trailing_activated = True
                        self.storage.save_trade(tr)

                # Flatten everything if kill switch fired
                if kill_switch_hit and open_trades:
                    for sym in list(open_trades.keys()):
                        c_price = sim_day.candles_by_symbol[sym][bar_idx].close
                        cl = self._close_trade(
                            broker, open_trades.pop(sym), trading_date, bar_ts, c_price, "KILL_SWITCH_FLATTEN"
                        )
                        closed_trades.append(cl)
                        daily_realized += cl.net_pnl_inr

                # 3b. Evaluate entry signals during ACTIVE_TRADING window (09:30–14:45 IST)
                entry_start = self.config.schedule.get("entry_start", "09:30")
                entry_end = self.config.schedule.get("no_new_entries_after", "14:45")
                if halted_for_day or not (entry_start <= hhmm < entry_end):
                    continue

                for pick in plan.selected_stocks:
                    sym = pick.symbol
                    if sym in open_trades or sym in blocked_symbols:
                        continue
                    if trades_per_symbol.get(sym, 0) >= self.risk_engine.max_trades_per_symbol:
                        continue
                    if trades_today >= self.risk_engine.max_trades_per_day:
                        continue

                    history = sim_day.candles_by_symbol[sym][: bar_idx + 1]
                    cur_regime, _ = classify_regime(history)

                    # Detect unexpected regime shift mid-session on first selected stock
                    if (
                        not regime_shift_alerted
                        and bar_idx > 18
                        and cur_regime == MarketRegime.CHOPPY_AVOID
                        and sym in open_trades
                    ):
                        regime_shift_alerted = True
                        self.llm.handle_event_interrupt(
                            trading_date,
                            "REGIME_SHIFT",
                            {"symbol": sym, "from": sim_day.archetype.value, "to": cur_regime.value},
                            timestamp=bar_ts,
                            sim_epoch_seconds=epoch_sec,
                        )

                    # Evaluate LLM-assigned strategy first; only use trend fallback when regime & direction strictly align
                    signal = self.strategies.evaluate(pick.strategy_id, sym, history, cur_regime, pick.direction)
                    if (
                        signal is None
                        and pick.strategy_id != "vwap_mean_reversion"
                        and (
                            (cur_regime == MarketRegime.TRENDING_UP and pick.direction == Side.BUY)
                            or (cur_regime == MarketRegime.TRENDING_DOWN and pick.direction == Side.SELL)
                        )
                    ):
                        fallback_strat = "vwap_pullback" if pick.strategy_id != "vwap_pullback" else "supertrend_adx"
                        signal = self.strategies.evaluate(fallback_strat, sym, history, cur_regime, pick.direction)
                    if signal is None:
                        continue

                    dist_circuit = cand_map[sym].distance_to_circuit_pct if sym in cand_map else 5.0
                    risk_math = self.risk_engine.evaluate_signal(
                        signal=signal,
                        equity_inr=self.storage.get_equity(),
                        available_margin_inr=broker.get_available_margin(),
                        daily_realized_pnl_inr=daily_realized,
                        trades_today=trades_today,
                        trades_for_symbol=trades_per_symbol.get(sym, 0),
                        open_positions=len(open_trades),
                        consecutive_losses=consecutive_losses,
                        kill_switch_active=self.storage.get_state("kill_switch_active", "false") == "true",
                        requested_risk_pct=pick.max_risk_pct,
                        distance_to_circuit_pct=dist_circuit,
                    )
                    if not risk_math.approved:
                        self.storage.log_event(
                            trading_date,
                            "RISK",
                            "REJECTED",
                            f"Blocked {sym} {signal.strategy_id} {signal.side.value}: {risk_math.rejection_reason}",
                            timestamp=bar_ts,
                        )
                        continue

                    order = broker.place_order(
                        trading_date=trading_date,
                        timestamp=bar_ts,
                        symbol=sym,
                        side=signal.side,
                        quantity=risk_math.quantity,
                        reference_price=signal.entry_price,
                        strategy_id=signal.strategy_id,
                        reason=signal.reason,
                    )
                    trade = TradeRecord(
                        trade_id=f"TRD-{uuid.uuid4().hex[:8].upper()}",
                        trading_date=trading_date,
                        mode=mode,
                        symbol=sym,
                        strategy_id=signal.strategy_id,
                        direction=signal.side,
                        quantity=risk_math.quantity,
                        entry_time=bar_ts,
                        entry_price=order.fill_price,
                        stop_loss=signal.stop_loss,
                        initial_stop_loss=signal.stop_loss,
                        target_price=signal.target_price,
                        max_loss_planned_inr=risk_math.max_loss_net_inr,
                        max_profit_planned_inr=risk_math.max_profit_net_inr,
                        status=TradeStatus.OPEN,
                        entry_order_id=order.order_id,
                    )
                    self.storage.save_trade(trade)
                    open_trades[sym] = trade
                    trades_today += 1
                    trades_per_symbol[sym] = trades_per_symbol.get(sym, 0) + 1
                    self.storage.log_event(
                        trading_date,
                        "TRADE",
                        "ENTRY",
                        f"ENTER {sym} {signal.side.value} x{risk_math.quantity} @ ₹{order.fill_price:.2f} | SL ₹{signal.stop_loss:.2f} | TGT ₹{signal.target_price:.2f} | MaxLoss ₹{risk_math.max_loss_net_inr:.0f} | MaxProfit ₹{risk_math.max_profit_net_inr:.0f} | Net R:R {risk_math.risk_reward_net:.2f}",
                        payload={"strategy": signal.strategy_id, "risk_math": risk_math.model_dump()},
                        timestamp=bar_ts,
                    )

        # Safety check: guarantee zero overnight open positions
        for sym in list(open_trades.keys()):
            c_price = sim_day.candles_by_symbol[sym][-1].close
            cl = self._close_trade(
                broker, open_trades.pop(sym), trading_date, eod_ts, c_price, "SAFETY_EOD_FLAT"
            )
            closed_trades.append(cl)
            daily_realized += cl.net_pnl_inr

        end_equity = self.storage.get_equity()
        gross_pnl = round(sum(t.gross_pnl_inr for t in closed_trades), 2)
        total_charges = round(sum(t.total_charges_inr for t in closed_trades), 2)
        net_pnl = round(sum(t.net_pnl_inr for t in closed_trades), 2)
        wins = sum(1 for t in closed_trades if t.net_pnl_inr > 0)
        losses = sum(1 for t in closed_trades if t.net_pnl_inr <= 0)
        llm_usage = self.storage.get_llm_usage_for_date(trading_date)

        # 4. ONE compact EOD post-mortem LLM call
        eod_resp = self.llm.review_end_of_day(
            trading_date=trading_date,
            metrics={
                "regime": sim_day.archetype.value,
                "trades_count": len(closed_trades),
                "wins": wins,
                "losses": losses,
                "net_pnl_inr": net_pnl,
                "total_charges_inr": total_charges,
                "should_trade": plan.should_trade,
            },
            timestamp=eod_ts,
        )
        llm_usage = self.storage.get_llm_usage_for_date(trading_date)
        post_mortem = str(eod_resp["decision"].get("summary", ""))

        summary = DailySummary(
            trading_date=trading_date,
            mode=mode,
            regime=sim_day.archetype.value,
            should_trade=plan.should_trade,
            no_trade_reason=plan.no_trade_reason,
            starting_equity_inr=round(start_equity, 2),
            ending_equity_inr=round(end_equity, 2),
            gross_pnl_inr=gross_pnl,
            total_charges_inr=total_charges,
            net_pnl_inr=net_pnl,
            trades_count=len(closed_trades),
            wins=wins,
            losses=losses,
            llm_calls=llm_usage["calls"],
            llm_tokens=llm_usage["tokens"],
            llm_cost_usd=llm_usage["cost_usd"],
            kill_switch_triggered=kill_switch_hit,
            post_mortem=post_mortem,
            selected_symbols=[s.symbol for s in plan.selected_stocks],
        )
        self.storage.save_daily_summary(summary)
        self.storage.log_event(
            trading_date,
            "INFO",
            "EOD",
            f"Day complete | Net ₹{net_pnl:+.2f} | Fees ₹{total_charges:.2f} | Trades {len(closed_trades)} ({wins}W/{losses}L) | LLM {llm_usage['calls']} calls ({llm_usage['tokens']} toks)",
            timestamp=eod_ts,
        )
        return summary

    def run_paper_soak(self, num_days: int = 15, start_date: str | None = None) -> list[DailySummary]:
        """Simulates `num_days` consecutive NSE trading days (skipping weekends/holidays)."""
        cur = date.fromisoformat(start_date) if start_date else date(2026, 12, 1)
        results: list[DailySummary] = []
        while len(results) < num_days:
            if self.clock.is_trading_day(cur):
                results.append(self.simulate_trading_day(cur.isoformat()))
            cur += timedelta(days=1)
        return results

    def dashboard_snapshot(self) -> dict[str, Any]:
        summaries = self.storage.list_daily_summaries(limit=30)
        latest_date = summaries[0].trading_date if summaries else date.today().isoformat()
        latest_plan = self.storage.get_latest_plan()
        open_trades = self.storage.list_trades(status=TradeStatus.OPEN, limit=20)
        recent_trades = self.storage.list_trades(limit=40)
        recent_orders = self.storage.list_orders(limit=40)
        events = self.storage.list_events(limit=60)
        llm_calls = self.storage.list_llm_calls(limit=30)
        cash_flows = self.storage.list_cash_flows(limit=25)
        gate = self.promotion.evaluate()
        equity = self.storage.get_equity()
        peak = float(self.storage.get_state("peak_equity_inr", str(equity)))
        dd_pct = round(((peak - equity) / max(1.0, peak)) * 100.0, 2) if peak > equity else 0.0

        total_deposits = sum(c.amount_inr for c in cash_flows if c.flow_type == "DEPOSIT")
        total_withdrawals = sum(c.amount_inr for c in cash_flows if c.flow_type == "WITHDRAWAL")

        return {
            "system": {
                "name": self.config.system.get("system", {}).get("name", "IndiTrade AI"),
                "mode": self.current_mode().value,
                "exchange": "NSE",
                "product": "MIS",
                "ist_time": datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S IST"),
                "market_phase": self.clock.phase().value,
                "kill_switch_active": self.storage.get_state("kill_switch_active", "false") == "true",
                "llm_provider": self.llm.provider.name,
                "llm_model": self.llm.provider.model,
            },
            "account": {
                "equity_inr": round(equity, 2),
                "available_margin_inr": self.paper_broker.get_available_margin(),
                "peak_equity_inr": round(peak, 2),
                "current_drawdown_pct": dd_pct,
                "total_deposits_inr": round(total_deposits, 2),
                "total_withdrawals_inr": round(total_withdrawals, 2),
                "net_trading_pnl_inr": round(gate["metrics"]["total_net_pnl_inr"], 2),
                "total_zerodha_charges_inr": round(gate["metrics"]["total_charges_inr"], 2),
            },
            "llm_budget": self.llm_governor.budget_status(latest_date),
            "latest_plan": latest_plan.model_dump() if latest_plan else None,
            "screener_candidates": self._last_candidates,
            "open_trades": [t.model_dump() for t in open_trades],
            "recent_trades": [t.model_dump() for t in recent_trades],
            "recent_orders": [o.model_dump() for o in recent_orders],
            "daily_summaries": [s.model_dump() for s in summaries],
            "llm_calls": [c.model_dump() for c in llm_calls],
            "events": [e.model_dump() for e in events],
            "cash_flows": [c.model_dump() for c in cash_flows],
            "promotion_gate": gate,
            "integrations": {
                "kite_connect_v3": self.kite_broker.health_check(),
                "kite_mcp": self.kite_mcp.status(),
            },
            "strategies": self.config.strategies,
        }
