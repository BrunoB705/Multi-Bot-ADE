from __future__ import annotations

from typing import Any

import httpx


class McpClientError(RuntimeError):
    """Error al comunicarse con un servidor MCP externo."""


class McpHttpBridge:
    """Cliente liviano MCP sobre Streamable HTTP (JSON-RPC 2.0) detrás del ToolGateway."""

    def __init__(
        self,
        *,
        url: str,
        bearer_token: str | None = None,
        timeout_seconds: float = 30.0,
        http_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._url = url
        self._bearer_token = bearer_token
        self._timeout = timeout_seconds
        self._transport = http_transport

    def _headers(self) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        if self._bearer_token:
            headers["Authorization"] = f"Bearer {self._bearer_token}"
        return headers

    async def _rpc(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": method,
            "params": params or {},
        }
        kwargs: dict[str, Any] = {"headers": self._headers(), "timeout": self._timeout}
        if self._transport is not None:
            kwargs["transport"] = self._transport
        async with httpx.AsyncClient(**kwargs) as client:
            resp = await client.post(self._url, json=payload)
            resp.raise_for_status()
            body = resp.json()
        if "error" in body and body["error"]:
            raise McpClientError(f"MCP error ({method}): {body['error']}")
        result = body.get("result", {})
        return result if isinstance(result, dict) else {"value": result}

    async def list_tools(self) -> list[dict[str, Any]]:
        result = await self._rpc("tools/list")
        tools = result.get("tools", [])
        return [t for t in tools if isinstance(t, dict)]

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        return await self._rpc("tools/call", {"name": name, "arguments": arguments})
