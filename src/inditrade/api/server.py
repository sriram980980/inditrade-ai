"""FastAPI backend server for IndiTrade AI autonomous trading dashboard."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel

from inditrade.config import load_config, save_yaml_file
from inditrade.engine.runner import TradingEngine
from inditrade.models import MarketRegime

WEB_DIR = Path(__file__).resolve().parent.parent / "web"


class CashFlowRequest(BaseModel):
    flow_type: str  # "DEPOSIT" or "WITHDRAWAL"
    amount_inr: float
    note: str = ""


class KillSwitchRequest(BaseModel):
    active: bool
    reason: str = "Manual operator action"


class SimulateDayRequest(BaseModel):
    trading_date: Optional[str] = None
    force_regime: Optional[str] = None


class SoakRequest(BaseModel):
    days: int = 15
    start_date: Optional[str] = None
    reset_first: bool = False


class StrategyToggleRequest(BaseModel):
    enabled: bool


class LiveApprovalRequest(BaseModel):
    approved: bool


def create_app(engine: TradingEngine | None = None) -> FastAPI:
    cfg = load_config()
    eng = engine or TradingEngine(cfg)

    app = FastAPI(title="IndiTrade AI", version="0.1.0")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.state.engine = eng

    @app.get("/", response_class=HTMLResponse)
    def serve_dashboard() -> Any:
        index_file = WEB_DIR / "index.html"
        if index_file.exists():
            return FileResponse(index_file)
        return HTMLResponse("<h1>IndiTrade AI Dashboard not found</h1>", status_code=404)

    @app.get("/api/dashboard")
    def get_dashboard() -> dict[str, Any]:
        return eng.dashboard_snapshot()

    @app.post("/api/simulate/day")
    def simulate_day(req: SimulateDayRequest) -> dict[str, Any]:
        summaries = eng.storage.list_daily_summaries(limit=1)
        if req.trading_date:
            t_date = req.trading_date
        elif summaries:
            cur = date.fromisoformat(summaries[0].trading_date) + timedelta(days=1)
            while not eng.clock.is_trading_day(cur):
                cur += timedelta(days=1)
            t_date = cur.isoformat()
        else:
            t_date = "2026-12-01"

        forced = MarketRegime(req.force_regime) if req.force_regime else None
        summary = eng.simulate_trading_day(t_date, force_regime=forced)
        return {"summary": summary.model_dump(), "dashboard": eng.dashboard_snapshot()}

    @app.post("/api/simulate/soak")
    def simulate_soak(req: SoakRequest) -> dict[str, Any]:
        days = max(1, min(60, req.days))
        if req.reset_first:
            eng.storage.reset_paper_data(eng.config.env.initial_capital_inr)
        summaries = eng.storage.list_daily_summaries(limit=1)
        if req.start_date:
            start = req.start_date
        elif summaries and not req.reset_first:
            nxt = date.fromisoformat(summaries[0].trading_date) + timedelta(days=1)
            start = nxt.isoformat()
        else:
            start = "2026-12-01"
        results = eng.run_paper_soak(num_days=days, start_date=start)
        return {
            "days_simulated": len(results),
            "summaries": [r.model_dump() for r in results],
            "dashboard": eng.dashboard_snapshot(),
        }

    @app.post("/api/paper/reset")
    def reset_paper() -> dict[str, Any]:
        eng.storage.reset_paper_data(eng.config.env.initial_capital_inr)
        return {"ok": True, "dashboard": eng.dashboard_snapshot()}

    @app.post("/api/cashflow")
    def add_cash_flow(req: CashFlowRequest) -> dict[str, Any]:
        try:
            rec = eng.storage.record_cash_flow(req.flow_type, req.amount_inr, req.note)
            eng.storage.log_event(
                date.today().isoformat(),
                "INFO",
                "CASH_FLOW",
                f"Human cash flow: {rec.flow_type} ₹{rec.amount_inr:,.2f} ({rec.note}) -> Equity ₹{rec.equity_after_inr:,.2f}",
            )
            return {"record": rec.model_dump(), "dashboard": eng.dashboard_snapshot()}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/kill-switch")
    def toggle_kill_switch(req: KillSwitchRequest) -> dict[str, Any]:
        eng.storage.set_state("kill_switch_active", "true" if req.active else "false")
        eng.storage.log_event(
            date.today().isoformat(),
            "RISK" if req.active else "INFO",
            "KILL_SWITCH",
            f"Kill-switch {'ACTIVATED' if req.active else 'RELEASED'}: {req.reason}",
        )
        return {"kill_switch_active": req.active, "dashboard": eng.dashboard_snapshot()}

    @app.post("/api/promotion/approve")
    def approve_live(req: LiveApprovalRequest) -> dict[str, Any]:
        eng.storage.set_state("human_live_approved", "true" if req.approved else "false")
        eng.storage.log_event(
            date.today().isoformat(),
            "WARN" if req.approved else "INFO",
            "PROMOTION",
            f"Human live-trading approval set to {req.approved}",
        )
        return {"promotion_gate": eng.promotion.evaluate(), "dashboard": eng.dashboard_snapshot()}

    @app.post("/api/strategies/{strategy_id}/toggle")
    def toggle_strategy(strategy_id: str, req: StrategyToggleRequest) -> dict[str, Any]:
        found = False
        for s in eng.config.strategies:
            if s.get("id") == strategy_id:
                s["enabled"] = req.enabled
                found = True
                break
        if not found:
            raise HTTPException(status_code=404, detail=f"Strategy '{strategy_id}' not found")
        eng.strategies.configs[strategy_id]["enabled"] = req.enabled
        save_yaml_file(eng.config.root_dir / "config" / "strategies.yaml", {"strategies": eng.config.strategies})
        return {"ok": True, "strategies": eng.config.strategies}

    @app.get("/api/sops")
    def list_sops() -> dict[str, Any]:
        sop_dir = eng.config.root_dir / "sops"
        items = []
        if sop_dir.exists():
            for p in sorted(sop_dir.glob("*.md")):
                items.append({"filename": p.name, "title": p.stem.replace("_", " ").title(), "content": p.read_text(encoding="utf-8")})
        return {"sops": items}

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "mode": eng.current_mode().value}

    return app


app = create_app()
