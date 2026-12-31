"""Official Zerodha Kite MCP client adapter (Streamable HTTP JSON-RPC).

Connects to Zerodha's hosted MCP server (`https://mcp.kite.trade/mcp`) or a
self-hosted `zerodha/kite-mcp-server` instance for read-only portfolio,
position, margin, quote, historical OHLC, and GTT reconciliation.

Per Zerodha documentation, regular intraday order placement is intentionally
read-only on the hosted MCP server; autonomous MIS execution runs through
`ZerodhaKiteBroker` (Kite Connect API v3).
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any


class KiteMCPClient:
    def __init__(
        self,
        mcp_url: str = "https://mcp.kite.trade/mcp",
        bearer_token: str = "",
        enabled: bool = False,
    ):
        self.mcp_url = mcp_url
        self.bearer_token = bearer_token
        self.enabled = enabled
        self._req_id = 0

    def _call_jsonrpc(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        if not self.enabled:
            return {"skipped": True, "reason": "KITE_MCP_ENABLED=false"}
        self._req_id += 1
        payload = {
            "jsonrpc": "2.0",
            "id": self._req_id,
            "method": method,
            "params": params or {},
        }
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        if self.bearer_token:
            headers["Authorization"] = f"Bearer {self.bearer_token}"
        req = urllib.request.Request(
            self.mcp_url,
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw)
        except (urllib.error.HTTPError, urllib.error.URLError, json.JSONDecodeError) as exc:
            return {"error": str(exc)}

    def list_tools(self) -> dict[str, Any]:
        return self._call_jsonrpc("tools/list")

    def call_tool(self, tool_name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        return self._call_jsonrpc("tools/call", {"name": tool_name, "arguments": arguments or {}})

    def get_positions(self) -> dict[str, Any]:
        return self.call_tool("get_positions")

    def get_margins(self) -> dict[str, Any]:
        return self.call_tool("get_margins")

    def get_quotes(self, instruments: list[str]) -> dict[str, Any]:
        return self.call_tool("get_quotes", {"instruments": instruments})

    def status(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "url": self.mcp_url,
            "auth_configured": bool(self.bearer_token),
            "capabilities": [
                "get_positions",
                "get_holdings",
                "get_margins",
                "get_quotes",
                "get_historical_data",
                "gtt_orders",
            ],
            "note": "Read-only for regular MIS orders; live intraday orders route via Kite Connect API v3.",
        }
