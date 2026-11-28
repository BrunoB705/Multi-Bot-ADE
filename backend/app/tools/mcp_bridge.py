from __future__ import annotations

import json
from typing import Any

import httpx


class McpClientError(RuntimeError):
    """Error al comunicarse con un servidor MCP externo."""


def _parse_rpc_body(resp: httpx.Response) -> dict[str, Any]:
    """Parsea respuestas MCP tanto JSON directo como Streamable HTTP (SSE)."""
    content_type = resp.headers.get("content-type", "").lower()
    if "text/event-stream" in content_type:
        last_obj: dict[str, Any] | None = None
        for raw_line in resp.text.splitlines():
            line = raw_line.strip()
            if not line.startswith("data:"):
                continue
            data_str = line[5:].strip()
            if not data_str or data_str == "[DONE]":
                continue
            try:
                parsed = json.loads(data_str)
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict):
                last_obj = parsed
                if "result" in parsed or "error" in parsed:
                    return parsed
        if last_obj is not None:
            return last_obj
        raise McpClientError("Respuesta SSE de MCP sin payload JSON válido")
    body = resp.json()
    return body if isinstance(body, dict) else {"result": body}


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
        self._session_id: str | None = None
        self._initialized: bool = False

    def _headers(self) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        if self._bearer_token:
            headers["Authorization"] = f"Bearer {self._bearer_token}"
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        return headers

    async def _initialize_session(self, client: httpx.AsyncClient) -> None:
        init_payload = {
            "jsonrpc": "2.0",
            "id": 0,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "multi-bot-ade", "version": "1.0"},
            },
        }
        init_resp = await client.post(self._url, headers=self._headers(), json=init_payload)
        init_resp.raise_for_status()
        _ = _parse_rpc_body(init_resp)
        sid = init_resp.headers.get("mcp-session-id")
        if sid:
            self._session_id = sid
        self._initialized = True
        notif_payload = {
            "jsonrpc": "2.0",
            "method": "notifications/initialized",
            "params": {},
        }
        await client.post(self._url, headers=self._headers(), json=notif_payload)

    async def _rpc(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": method,
            "params": params or {},
        }
        kwargs: dict[str, Any] = {"timeout": self._timeout}
        if self._transport is not None:
            kwargs["transport"] = self._transport
        async with httpx.AsyncClient(**kwargs) as client:
            resp = await client.post(self._url, headers=self._headers(), json=payload)
            if resp.status_code == 400 and not self._initialized:
                await self._initialize_session(client)
                resp = await client.post(self._url, headers=self._headers(), json=payload)
            resp.raise_for_status()
            body = _parse_rpc_body(resp)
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
