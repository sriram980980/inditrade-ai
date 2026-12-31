"""Comprehensive unit and integration tests for IndiTrade AI."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from inditrade.algo.indicators import (
    adx,
    atr,
    bollinger_bands,
    cpr_levels,
    ema,
    latest_snapshot,
    rsi,
    supertrend,
    vwap_with_bands,
)
from inditrade.algo.risk_engine import RiskEngine
from inditrade.algo.screener import VolatilityScreener
from inditrade.config import load_config
from inditrade.engine.runner import TradingEngine
from inditrade.fees import ZerodhaFeeCalculator
from inditrade.llm.governor import LLMGovernor
from inditrade.models import Candle, MarketRegime, Side, StrategySignal, TradeStatus
from inditrade.storage import Storage


class TestZerodhaFees(unittest.TestCase):
    def setUp(self) -> None:
        self.calc = ZerodhaFeeCalculator()

    def test_brokerage_capped_at_20_per_leg(self) -> None:
        # Turnover = 1000 * 100 = 100,000 => 0.03% = 30 => capped at 20
        leg = self.calc.calculate_leg(Side.BUY, 1000.0, 100)
        self.assertEqual(leg.brokerage, 20.0)
        self.assertEqual(leg.stt, 0.0)  # STT sell-side only
        self.assertGreater(leg.stamp_duty, 0.0)

    def test_stt_sell_only(self) -> None:
        leg = self.calc.calculate_leg(Side.SELL, 1000.0, 100)
        self.assertEqual(leg.stt, 25.0)  # 0.025% of 100,000
        self.assertEqual(leg.stamp_duty, 0.0)

    def test_round_trip_breakeven_positive(self) -> None:
        rt = self.calc.calculate_round_trip(Side.BUY, 1000.0, 1010.0, 100)
        self.assertGreater(rt.total_charges, 60.0)
        self.assertGreater(rt.breakeven_points, 0.6)


class TestRiskEngine(unittest.TestCase):
    def setUp(self) -> None:
        self.fee_calc = ZerodhaFeeCalculator()
        self.risk = RiskEngine(
            {
                "risk_per_trade_pct": 0.01,
                "max_daily_loss_pct": 0.02,
                "max_consecutive_losses": 2,
                "min_risk_reward_ratio": 1.6,
                "min_confidence_to_trade": 0.70,
                "min_net_expectancy_inr": 150.0,
                "intraday_leverage": 4.0,
            },
            self.fee_calc,
        )

    def _sig(self, entry=1000.0, sl=990.0, tgt=1025.0, conf=0.80) -> StrategySignal:
        return StrategySignal(
            symbol="SBIN",
            strategy_id="orb_vwap",
            side=Side.BUY,
            entry_price=entry,
            stop_loss=sl,
            target_price=tgt,
            confidence=conf,
            regime=MarketRegime.TRENDING_UP,
            reason="test",
        )

    def test_approves_valid_setup_and_computes_net_math(self) -> None:
        res = self.risk.evaluate_signal(self._sig(), 100000, 100000, 0, 0, 0, 0, 0, False)
        self.assertTrue(res.approved, res.rejection_reason)
        self.assertGreater(res.quantity, 0)
        self.assertGreater(res.max_profit_net_inr, res.max_loss_net_inr)
        self.assertGreaterEqual(res.risk_reward_net, 1.6)

    def test_blocks_kill_switch_and_low_confidence_and_circuit(self) -> None:
        r1 = self.risk.evaluate_signal(self._sig(), 100000, 100000, 0, 0, 0, 0, 0, True)
        self.assertFalse(r1.approved)
        r2 = self.risk.evaluate_signal(self._sig(conf=0.55), 100000, 100000, 0, 0, 0, 0, 0, False)
        self.assertFalse(r2.approved)
        r3 = self.risk.evaluate_signal(
            self._sig(), 100000, 100000, 0, 0, 0, 0, 0, False, distance_to_circuit_pct=0.5
        )
        self.assertFalse(r3.approved)
        r4 = self.risk.evaluate_signal(self._sig(), 100000, 100000, -2000, 2, 0, 0, 2, False)
        self.assertFalse(r4.approved)

    def test_trailing_stop_moves_to_breakeven(self) -> None:
        new_sl, moved = self.risk.compute_trailing_stop(Side.BUY, 1000.0, 990.0, 990.0, 1012.0, 999.0)
        self.assertTrue(moved)
        self.assertGreaterEqual(new_sl, 1000.0)


class TestIndicatorsAndScreener(unittest.TestCase):
    def test_indicators_compute_cleanly(self) -> None:
        candles = [
            Candle(
                timestamp=f"2026-12-01T09:{15+i:02d}:00+05:30",
                open=100.0 + i * 0.5,
                high=101.2 + i * 0.5,
                low=99.5 + i * 0.5,
                close=100.4 + i * 0.5,
                volume=10000 + i * 200,
            )
            for i in range(30)
        ]
        self.assertEqual(len(ema([c.close for c in candles], 9)), 30)
        self.assertEqual(len(rsi([c.close for c in candles], 14)), 30)
        self.assertEqual(len(atr(candles, 14)), 30)
        adx_v, _, _ = adx(candles, 14)
        self.assertEqual(len(adx_v), 30)
        vw, _, _ = vwap_with_bands(candles)
        self.assertGreater(vw[-1], vw[0])
        bb_u, _, bb_l = bollinger_bands([c.close for c in candles], 20, 2.0)
        self.assertGreater(bb_u[-1], bb_l[-1])
        _, st_dir = supertrend(candles, 10, 2.5)
        self.assertEqual(st_dir[-1], 1)
        snap = latest_snapshot(candles)
        self.assertIn("vwap_zscore", snap)
        cpr = cpr_levels(105, 95, 100)
        self.assertEqual(cpr["pivot"], 100.0)

    def test_screener_filters_and_ranks(self) -> None:
        sc = VolatilityScreener({"top_candidates_for_llm": 3, "min_atr_pct": 1.2, "min_rvol": 1.2})
        cands = sc.rank_candidates(
            [
                {"symbol": "A", "ltp": 500, "prev_close": 495, "atr_pct": 2.4, "rvol": 2.1, "spread_bps": 4.0},
                {"symbol": "B", "ltp": 500, "prev_close": 498, "atr_pct": 0.6, "rvol": 1.0, "spread_bps": 4.0},
                {"symbol": "C", "ltp": 1000, "prev_close": 990, "atr_pct": 1.9, "rvol": 1.8, "spread_bps": 5.0},
            ]
        )
        self.assertEqual([c.symbol for c in cands], ["A", "C"])


class TestLLMGovernor(unittest.TestCase):
    def test_caps_and_cooldown(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = Storage(Path(tmp) / "t.db", 100000)
            gov = LLMGovernor(store, max_daily_calls=2, max_daily_tokens=5000, max_daily_cost_usd=0.05, event_cooldown_seconds=900)
            ok, _ = gov.can_call("2026-12-01", "NEWS_SHOCK", sim_epoch_seconds=1000)
            self.assertTrue(ok)
            # Inside cooldown window
            ok2, _ = gov.can_call("2026-12-01", "NEWS_SHOCK", sim_epoch_seconds=1200)
            self.assertFalse(ok2)
            # Outside cooldown window
            ok3, _ = gov.can_call("2026-12-01", "NEWS_SHOCK", sim_epoch_seconds=2000)
            self.assertTrue(ok3)


class TestTradingEngineE2E(unittest.TestCase):
    def test_no_trade_on_choppy_day_and_zero_overnight_positions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = load_config()
            cfg.env.db_path = str(Path(tmp) / "inditrade.db")
            eng = TradingEngine(cfg, seed=7)

            # Choppy day MUST abstain (0 trades, minimal LLM calls)
            chop = eng.simulate_trading_day("2026-12-01", force_regime=MarketRegime.CHOPPY_AVOID)
            self.assertFalse(chop.should_trade)
            self.assertEqual(chop.trades_count, 0)
            self.assertLessEqual(chop.llm_calls, 2)

            # Cash flow deposit updates equity & ledger properly
            cf = eng.storage.record_cash_flow("DEPOSIT", 50000.0, "Top-up")
            self.assertEqual(cf.equity_after_inr, 150000.0)

            # 15-day soak test runs cleanly across regimes with zero open positions left
            summaries = eng.run_paper_soak(num_days=15, start_date="2026-12-02")
            self.assertEqual(len(summaries), 15)
            self.assertEqual(len(eng.storage.list_trades(status=TradeStatus.OPEN)), 0)
            avg_calls = sum(s.llm_calls for s in summaries) / len(summaries)
            self.assertLessEqual(avg_calls, 4.0)

            # Promotion gate safely blocks live mode without Kite creds & approval
            gate = eng.promotion.evaluate()
            self.assertFalse(gate["ready_for_live"])
            self.assertEqual(gate["metrics"]["paper_days"], 16)


if __name__ == "__main__":
    unittest.main()
