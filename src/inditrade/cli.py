"""Command-line interface for IndiTrade AI."""

from __future__ import annotations

import argparse
import json
import sys

from inditrade.config import load_config
from inditrade.engine.runner import TradingEngine
from inditrade.models import MarketRegime


def _print_json(data: object) -> None:
    print(json.dumps(data, indent=2, default=str))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="inditrade", description="IndiTrade AI Autonomous NSE Intraday System")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_sim = sub.add_parser("simulate", help="Simulate one full intraday NSE session")
    p_sim.add_argument("--date", default="2026-12-01", help="Trading date YYYY-MM-DD")
    p_sim.add_argument("--regime", default=None, choices=[r.value for r in MarketRegime])

    p_soak = sub.add_parser("soak", help="Run multi-day paper trading soak test")
    p_soak.add_argument("--days", type=int, default=15)
    p_soak.add_argument("--start-date", default="2026-12-01")
    p_soak.add_argument("--reset", action="store_true")

    sub.add_parser("status", help="Show current account, LLM budget, and gate status")
    sub.add_parser("check-promotion", help="Evaluate Paper-to-Live Promotion Gate")

    p_dep = sub.add_parser("deposit", help="Record human cash inflow (INR)")
    p_dep.add_argument("amount", type=float)
    p_dep.add_argument("--note", default="Capital deposit")

    p_wd = sub.add_parser("withdraw", help="Record human cash outflow (INR)")
    p_wd.add_argument("amount", type=float)
    p_wd.add_argument("--note", default="Capital withdrawal")

    p_srv = sub.add_parser("server", help="Launch FastAPI dashboard server")
    p_srv.add_argument("--host", default=None)
    p_srv.add_argument("--port", type=int, default=None)

    args = parser.parse_args(argv)
    cfg = load_config()
    engine = TradingEngine(cfg)

    if args.cmd == "simulate":
        forced = MarketRegime(args.regime) if args.regime else None
        res = engine.simulate_trading_day(args.date, force_regime=forced)
        _print_json(res.model_dump())
        return 0

    if args.cmd == "soak":
        if args.reset:
            engine.storage.reset_paper_data(cfg.env.initial_capital_inr)
        results = engine.run_paper_soak(num_days=args.days, start_date=args.start_date)
        net_total = sum(r.net_pnl_inr for r in results)
        fees_total = sum(r.total_charges_inr for r in results)
        tok_total = sum(r.llm_tokens for r in results)
        calls_total = sum(r.llm_calls for r in results)
        _print_json(
            {
                "days": len(results),
                "net_pnl_inr": round(net_total, 2),
                "total_zerodha_charges_inr": round(fees_total, 2),
                "ending_equity_inr": engine.storage.get_equity(),
                "total_llm_calls": calls_total,
                "total_llm_tokens": tok_total,
                "avg_llm_calls_per_day": round(calls_total / max(1, len(results)), 2),
                "promotion_gate": engine.promotion.evaluate(),
            }
        )
        return 0

    if args.cmd == "status":
        snap = engine.dashboard_snapshot()
        _print_json(
            {
                "system": snap["system"],
                "account": snap["account"],
                "llm_budget": snap["llm_budget"],
                "integrations": snap["integrations"],
            }
        )
        return 0

    if args.cmd == "check-promotion":
        _print_json(engine.promotion.evaluate())
        return 0

    if args.cmd == "deposit":
        _print_json(engine.storage.record_cash_flow("DEPOSIT", args.amount, args.note).model_dump())
        return 0

    if args.cmd == "withdraw":
        _print_json(engine.storage.record_cash_flow("WITHDRAWAL", args.amount, args.note).model_dump())
        return 0

    if args.cmd == "server":
        import uvicorn

        host = args.host or cfg.env.api_host
        port = args.port or cfg.env.api_port
        uvicorn.run("inditrade.api.server:app", host=host, port=port, reload=False)
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
