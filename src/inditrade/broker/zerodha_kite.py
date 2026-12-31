"""Production Zerodha Kite Connect API v3 adapter (MIS intraday execution).

Important architectural note (2026):
- Zerodha's hosted Kite MCP (`https://mcp.kite.trade/mcp`) is read-only for
  regular intraday orders (only GTT orders allowed via MCP).
- Autonomous intraday MIS execution uses Kite Connect REST API v3
  (`https://api.kite.trade`) with daily OAuth/2FA `access_token`, order rate
  limiting, idempotency `tag`, and SEBI algo identifier tagging.
- This adapter uses pure stdlib `urllib` so it works with zero extra packages,
  and never submits live orders unless TRADING_MODE=LIVE and LIVE_TRADING_APPROVED=true.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import Any

from inditrade.broker.base import BrokerAdapter
from inditrade.models import OrderRecord, OrderStatus, Side, TradingMode

KITE_API_BASE = "https://api.kite.trade"


class ZerodhaKiteBroker(BrokerAdapter):
    mode = TradingMode.LIVE

    def __init__(
        self,
        api_key: str,
        access_token: str,
        algo_id: str = "INDITRADE_AI_V1",
        exchange: str = "NSE",
        min_request_interval_sec: float = 0.12,
        live_enabled: bool = False,
    ):
        self.api_key = api_key
        self.access_token = access_token
        self.algo_id = algo_id
        self.exchange = exchange
        self.min_request_interval_sec = min_request_interval_sec
        self.live_enabled = live_enabled
        self._last_req_ts = 0.0

    def _throttle(self) -> None:
        elapsed = time.monotonic() - self._last_req_ts
        if elapsed < self.min_request_interval_sec:
            time.sleep(self.min_request_interval_sec - elapsed)
        self._last_req_ts = time.monotonic()

    def _headers(self) -> dict[str, str]:
        return {
            "X-Kite-Version": "3",
            "Authorization": f"token {self.api_key}:{self.access_token}",
            "Content-Type": "application/x-www-form-urlencoded",
        }

    def _request(self, method: str, path: str, form_data: dict[str, Any] | None = None) -> dict[str, Any]:
        if not self.api_key or not self.access_token:
            raise RuntimeError("Zerodha Kite Connect credentials (KITE_API_KEY, KITE_ACCESS_TOKEN) are missing")
        self._throttle()
        url = f"{KITE_API_BASE}{path}"
        data = urllib.parse.urlencode(form_data).encode("utf-8") if form_data else None
        req = urllib.request.Request(url, data=data, headers=self._headers(), method=method)
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"Kite API {method} {path} failed ({exc.code}): {body}") from exc

    def get_available_margin(self) -> float:
        res = self._request("GET", "/user/margins/equity")
        data = res.get("data", {})
        return float(data.get("available", {}).get("live_balance", 0.0))

    def get_quote(self, symbols: list[str]) -> dict[str, Any]:
        query = "&".join(f"i={urllib.parse.quote(f'{self.exchange}:{s}')}" for s in symbols)
        return self._request("GET", f"/quote?{query}").get("data", {})

    def get_positions(self) -> list[dict[str, Any]]:
        res = self._request("GET", "/portfolio/positions")
        return res.get("data", {}).get("day", [])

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
        if not self.live_enabled:
            raise RuntimeError("Refusing live order placement: LIVE_TRADING_APPROVED is false")
        if quantity <= 0:
            raise ValueError("Order quantity must be positive")

        tag = (client_tag or f"{self.algo_id[:8]}_{uuid.uuid4().hex[:6]}")[:20]
        payload = {
            "tradingsymbol": symbol,
            "exchange": self.exchange,
            "transaction_type": side.value,
            "order_type": "MARKET",
            "quantity": str(quantity),
            "product": "MIS",
            "validity": "DAY",
            "tag": tag,
        }
        res = self._request("POST", "/orders/regular", form_data=payload)
        broker_oid = str(res.get("data", {}).get("order_id", ""))
        return OrderRecord(
            order_id=f"KITE-{uuid.uuid4().hex[:8].upper()}",
            client_tag=tag,
            trading_date=trading_date,
            timestamp=timestamp,
            mode=TradingMode.LIVE,
            symbol=symbol,
            side=side,
            quantity=quantity,
            requested_price=round(reference_price, 2),
            fill_price=round(reference_price, 2),  # Reconciled from order history webhook/poll
            slippage_inr=0.0,
            status=OrderStatus.PENDING,
            product="MIS",
            strategy_id=strategy_id,
            reason=reason,
            broker_order_id=broker_oid,
        )

    def cancel_order(self, broker_order_id: str) -> dict[str, Any]:
        return self._request("DELETE", f"/orders/regular/{broker_order_id}")

    def health_check(self) -> dict[str, Any]:
        configured = bool(self.api_key and self.access_token)
        connected = False
        error = ""
        if configured:
            try:
                self._request("GET", "/user/profile")
                connected = True
            except Exception as exc:
                error = str(exc)
        return {
            "broker": "ZerodhaKiteBroker",
            "mode": self.mode.value,
            "configured": configured,
            "connected": connected,
            "live_enabled": self.live_enabled,
            "algo_id": self.algo_id,
            "error": error,
        }
