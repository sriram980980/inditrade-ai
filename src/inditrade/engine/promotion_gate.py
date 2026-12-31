"""Quantitative Paper-to-Live Promotion Gate."""

from __future__ import annotations

from typing import Any

from inditrade.config import EnvSettings
from inditrade.models import TradeStatus, TradingMode
from inditrade.storage import Storage


class PromotionGateEvaluator:
    def __init__(self, gate_cfg: dict[str, Any], storage: Storage, env: EnvSettings):
        self.cfg = gate_cfg
        self.storage = storage
        self.env = env

    def evaluate(self) -> dict[str, Any]:
        summaries = self.storage.list_daily_summaries(mode=TradingMode.PAPER, limit=200)
        trades = [
            t
            for t in self.storage.list_trades(status=TradeStatus.CLOSED, mode=TradingMode.PAPER, limit=500)
        ]

        paper_days = len(summaries)
        closed_trades = len(trades)
        wins = [t for t in trades if t.net_pnl_inr > 0]
        losses = [t for t in trades if t.net_pnl_inr <= 0]
        win_rate = (len(wins) / closed_trades * 100.0) if closed_trades else 0.0
        gross_win = sum(t.net_pnl_inr for t in wins)
        gross_loss = abs(sum(t.net_pnl_inr for t in losses))
        profit_factor = (gross_win / gross_loss) if gross_loss > 0 else (9.99 if gross_win > 0 else 0.0)
        total_net = sum(t.net_pnl_inr for t in trades)
        total_charges = sum(t.total_charges_inr for t in trades)
        avg_net = (total_net / closed_trades) if closed_trades else 0.0

        # Compute max equity drawdown % across chronological paper summaries
        ordered = list(reversed(summaries))
        peak = ordered[0].starting_equity_inr if ordered else self.storage.get_equity()
        max_dd_pct = 0.0
        for s in ordered:
            if s.starting_equity_inr > peak:
                peak = s.starting_equity_inr
            if s.ending_equity_inr > peak:
                peak = s.ending_equity_inr
            if peak > 0:
                dd = (peak - s.ending_equity_inr) / peak * 100.0
                if dd > max_dd_pct:
                    max_dd_pct = dd

        no_trade_days = sum(1 for s in summaries if not s.should_trade)
        no_trade_ratio = (no_trade_days / paper_days * 100.0) if paper_days else 0.0
        kite_creds_ok = bool(self.env.kite_api_key and self.env.kite_access_token)
        human_approved = self.storage.get_state("human_live_approved", "false") == "true" or self.env.live_trading_approved

        min_days = int(self.cfg.get("min_paper_days", 15))
        min_trades = int(self.cfg.get("min_closed_trades", 20))
        min_pf = float(self.cfg.get("min_profit_factor", 1.35))
        min_wr = float(self.cfg.get("min_win_rate_pct", 42.0))
        max_dd = float(self.cfg.get("max_drawdown_pct", 6.0))
        min_avg = float(self.cfg.get("min_avg_net_trade_inr", 50.0))
        max_nt = float(self.cfg.get("max_no_trade_ratio_pct", 65.0))

        checks = [
            {
                "id": "paper_days",
                "label": "Minimum Paper Trading Days",
                "actual": paper_days,
                "target": f">= {min_days}",
                "passed": paper_days >= min_days,
            },
            {
                "id": "closed_trades",
                "label": "Minimum Closed Trades",
                "actual": closed_trades,
                "target": f">= {min_trades}",
                "passed": closed_trades >= min_trades,
            },
            {
                "id": "profit_factor",
                "label": "Net Profit Factor (after Zerodha fees)",
                "actual": round(profit_factor, 2),
                "target": f">= {min_pf:.2f}",
                "passed": profit_factor >= min_pf,
            },
            {
                "id": "win_rate",
                "label": "Win Rate %",
                "actual": round(win_rate, 1),
                "target": f">= {min_wr:.1f}%",
                "passed": win_rate >= min_wr,
            },
            {
                "id": "max_drawdown",
                "label": "Max Drawdown %",
                "actual": round(max_dd_pct, 2),
                "target": f"<= {max_dd:.1f}%",
                "passed": max_dd_pct <= max_dd and paper_days > 0,
            },
            {
                "id": "avg_net_trade",
                "label": "Avg Net Expectancy / Trade (INR)",
                "actual": round(avg_net, 2),
                "target": f">= ₹{min_avg:.0f}",
                "passed": avg_net >= min_avg,
            },
            {
                "id": "no_trade_ratio",
                "label": "No-Trade Abstention Ratio %",
                "actual": round(no_trade_ratio, 1),
                "target": f"<= {max_nt:.0f}%",
                "passed": paper_days > 0 and no_trade_ratio <= max_nt,
            },
            {
                "id": "kite_credentials",
                "label": "Zerodha Kite Connect Credentials",
                "actual": "Configured" if kite_creds_ok else "Missing",
                "target": "API Key + Access Token",
                "passed": kite_creds_ok,
            },
            {
                "id": "human_approval",
                "label": "Human Live Go-Ahead",
                "actual": "Approved" if human_approved else "Pending",
                "target": "Explicit Sign-off",
                "passed": human_approved,
            },
        ]

        ready = all(c["passed"] for c in checks)
        quant_ready = all(c["passed"] for c in checks if c["id"] not in ("kite_credentials", "human_approval"))

        return {
            "ready_for_live": ready,
            "quant_criteria_passed": quant_ready,
            "metrics": {
                "paper_days": paper_days,
                "closed_trades": closed_trades,
                "wins": len(wins),
                "losses": len(losses),
                "win_rate_pct": round(win_rate, 1),
                "profit_factor": round(profit_factor, 2),
                "total_net_pnl_inr": round(total_net, 2),
                "total_charges_inr": round(total_charges, 2),
                "avg_net_trade_inr": round(avg_net, 2),
                "max_drawdown_pct": round(max_dd_pct, 2),
                "no_trade_days": no_trade_days,
                "no_trade_ratio_pct": round(no_trade_ratio, 1),
            },
            "checks": checks,
        }
