from __future__ import annotations

import asyncio
import json
import os
import subprocess
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any, Protocol

import httpx

from app.core.network import resolve_container_url_for_host

DEFAULT_STDIO_ALLOWED_BINARIES = frozenset({"npx", "uvx", "node", "python", "python3"})
_SAFE_STDIO_ENV_KEYS = (
    "PATH",
    "PATHEXT",
    "SYSTEMROOT",
    "COMSPEC",
    "HOME",
    "USERPROFILE",
    "APPDATA",
    "LOCALAPPDATA",
    "TEMP",
    "TMP",
    "TMPDIR",
    "LANG",
    "LC_ALL",
    "NODE_ENV",
    "SSL_CERT_FILE",
    "REQUESTS_CA_BUNDLE",
    "UV_CACHE_DIR",
    "NPM_CONFIG_CACHE",
)


class McpClientError(RuntimeError):
    """Error al comunicarse con un servidor MCP externo."""


class McpBridge(Protocol):
    """Contrato común para clientes MCP (`streamable_http` y `stdio`)."""

    async def list_tools(self) -> list[dict[str, Any]]: ...

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]: ...

    async def aclose(self) -> None: ...


def validate_stdio_command(
    command: str,
    allowed_binaries: set[str] | frozenset[str] | None = None,
) -> str:
    """Valida el binario de un servidor MCP stdio contra una allowlist estricta (fail-closed)."""
    cleaned = (command or "").strip()
    if not cleaned or any(ch in cleaned for ch in ("\r", "\n", "\x00")):
        raise PermissionError("Comando MCP stdio inválido o vacío.")
    allowed = (
        {b.strip().lower() for b in allowed_binaries if b.strip()}
        if allowed_binaries is not None
        else set(DEFAULT_STDIO_ALLOWED_BINARIES)
    )
    base = Path(cleaned).name.lower()
    for suffix in (".exe", ".cmd", ".bat", ".sh"):
        if base.endswith(suffix):
            base = base[: -len(suffix)]
            break
    if not base or base not in allowed:
        raise PermissionError(
            f"Binario MCP stdio '{base or cleaned}' no permitido. "
            f"Permitidos: {', '.join(sorted(allowed))}"
        )
    return cleaned


def _build_safe_stdio_env(extra_env: dict[str, str] | None = None) -> dict[str, str]:
    """Construye un entorno mínimo seguro sin propagar secretos `ADE_*` ni `POSTGRES_*`."""
    env: dict[str, str] = {}
    for key in _SAFE_STDIO_ENV_KEYS:
        val = os.environ.get(key)
        if val is not None:
            env[key] = val
    env["PYTHONUTF8"] = "1"
    env["PYTHONUNBUFFERED"] = "1"
    if extra_env:
        for k, v in extra_env.items():
            clean_k = str(k).strip()
            if clean_k and "=" not in clean_k and "\x00" not in clean_k:
                env[clean_k] = str(v)
    return env


def _terminate_stdio_process(proc: subprocess.Popen[str]) -> None:
    """Cierra limpiamente el subproceso MCP y su árbol de procesos."""
    if proc.stdin is not None:
        try:
            proc.stdin.close()
        except OSError:
            pass
    if proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True,
                timeout=5.0,
                check=False,
            )
            proc.wait(timeout=2.0)
        else:
            proc.terminate()
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2.0)
    except Exception:
        try:
            proc.kill()
        except OSError:
            pass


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
    """Cliente MCP persistente sobre Streamable HTTP (JSON-RPC 2.0) detrás del ToolGateway."""

    def __init__(
        self,
        *,
        url: str,
        bearer_token: str | None = None,
        timeout_seconds: float = 30.0,
        http_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._url = url if http_transport is not None else resolve_container_url_for_host(url)
        self._bearer_token = bearer_token
        self._timeout = timeout_seconds
        self._transport = http_transport
        self._session_id: str | None = None
        self._initialized: bool = False
        self._client: httpx.AsyncClient | None = None
        self._lock = asyncio.Lock()
        self._next_id: int = 1
        self._last_used_at: float = 0.0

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

    def _ensure_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            kwargs: dict[str, Any] = {"timeout": self._timeout}
            if self._transport is not None:
                kwargs["transport"] = self._transport
            self._client = httpx.AsyncClient(**kwargs)
        return self._client

    async def aclose(self) -> None:
        """Cierra el cliente HTTP persistente y reinicia el estado de sesión MCP."""
        client = self._client
        self._client = None
        self._session_id = None
        self._initialized = False
        if client is not None and not client.is_closed:
            await client.aclose()

    async def __aenter__(self) -> McpHttpBridge:
        self._ensure_client()
        return self

    async def __aexit__(self, *args: object) -> None:
        await self.aclose()

    async def _initialize_session(self, client: httpx.AsyncClient) -> None:
        self._session_id = None
        self._initialized = False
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

    async def _send_with_session_recovery(
        self, client: httpx.AsyncClient, payload: dict[str, Any]
    ) -> httpx.Response:
        resp = await client.post(self._url, headers=self._headers(), json=payload)
        if resp.status_code in (400, 404):
            await self._initialize_session(client)
            resp = await client.post(self._url, headers=self._headers(), json=payload)
        return resp

    async def _rpc(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        async with self._lock:
            req_id = self._next_id
            self._next_id += 1
            payload = {
                "jsonrpc": "2.0",
                "id": req_id,
                "method": method,
                "params": params or {},
            }
            client = self._ensure_client()
            try:
                resp = await self._send_with_session_recovery(client, payload)
            except httpx.TransportError:
                old_client = self._client
                self._client = None
                self._session_id = None
                self._initialized = False
                if old_client is not None and not old_client.is_closed:
                    await old_client.aclose()
                client = self._ensure_client()
                resp = await self._send_with_session_recovery(client, payload)

            resp.raise_for_status()
            sid = resp.headers.get("mcp-session-id")
            if sid:
                self._session_id = sid
            self._last_used_at = time.monotonic()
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


class McpStdioBridge:
    """Cliente MCP persistente sobre subproceso `stdio` (JSON-RPC 2.0 por líneas)."""

    def __init__(
        self,
        *,
        command: str,
        args: list[str] | None = None,
        env: dict[str, str] | None = None,
        allowed_binaries: set[str] | frozenset[str] | None = None,
        timeout_seconds: float = 30.0,
    ) -> None:
        self._command = validate_stdio_command(command, allowed_binaries)
        self._args = [str(a) for a in (args or [])]
        self._env = _build_safe_stdio_env(env)
        self._timeout = timeout_seconds
        self._proc: subprocess.Popen[str] | None = None
        self._stderr_tail: deque[str] = deque(maxlen=25)
        self._initialized: bool = False
        self._lock = asyncio.Lock()
        self._next_id: int = 1
        self._last_used_at: float = 0.0

    def _drain_stderr(self, proc: subprocess.Popen[str]) -> None:
        if proc.stderr is None:
            return
        try:
            for line in proc.stderr:
                clean = line.rstrip()
                if clean:
                    self._stderr_tail.append(clean[:400])
        except Exception:
            pass

    def _close_proc_sync(self) -> None:
        proc = self._proc
        self._proc = None
        self._initialized = False
        if proc is not None:
            _terminate_stdio_process(proc)

    def _start_proc_sync(self) -> subprocess.Popen[str]:
        self._close_proc_sync()
        self._stderr_tail.clear()
        proc = subprocess.Popen(
            [self._command, *self._args],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            env=self._env,
            shell=False,
        )
        t = threading.Thread(target=self._drain_stderr, args=(proc,), daemon=True)
        t.start()
        self._proc = proc
        return proc

    def _write_and_read_sync(
        self,
        proc: subprocess.Popen[str],
        payload: dict[str, Any],
        expected_id: int | None,
    ) -> dict[str, Any]:
        if proc.stdin is None or proc.stdout is None:
            raise McpClientError("Subproceso MCP stdio sin pipes stdin/stdout")
        try:
            proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
            proc.stdin.flush()
        except OSError as exc:
            raise McpClientError(f"Error escribiendo en stdin MCP stdio: {exc}") from exc

        if expected_id is None:
            return {}

        while True:
            raw_line = proc.stdout.readline()
            if raw_line == "":
                tail = " | ".join(self._stderr_tail)
                raise McpClientError(
                    f"Subproceso MCP stdio cerró stdout (code={proc.poll()}). {tail}".strip()
                )
            stripped = raw_line.strip()
            if not stripped:
                continue
            try:
                msg = json.loads(stripped)
            except json.JSONDecodeError:
                continue
            if isinstance(msg, dict) and msg.get("id") == expected_id:
                return msg

    def _ensure_initialized_sync(self) -> subprocess.Popen[str]:
        proc = self._proc
        if proc is None or proc.poll() is not None or not self._initialized:
            proc = self._start_proc_sync()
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
            init_resp = self._write_and_read_sync(proc, init_payload, 0)
            if "error" in init_resp and init_resp["error"]:
                raise McpClientError(f"MCP stdio initialize error: {init_resp['error']}")
            notif_payload = {
                "jsonrpc": "2.0",
                "method": "notifications/initialized",
                "params": {},
            }
            self._write_and_read_sync(proc, notif_payload, None)
            self._initialized = True
        return proc

    def _rpc_sync(self, method: str, params: dict[str, Any] | None, req_id: int) -> dict[str, Any]:
        proc = self._ensure_initialized_sync()
        payload = {
            "jsonrpc": "2.0",
            "id": req_id,
            "method": method,
            "params": params or {},
        }
        return self._write_and_read_sync(proc, payload, req_id)

    async def _rpc(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        async with self._lock:
            req_id = self._next_id
            self._next_id += 1
            try:
                body = await asyncio.wait_for(
                    asyncio.to_thread(self._rpc_sync, method, params, req_id),
                    timeout=self._timeout,
                )
            except TimeoutError as exc:
                await asyncio.to_thread(self._close_proc_sync)
                raise McpClientError(
                    f"Timeout en MCP stdio ({method}) tras {self._timeout:g}s"
                ) from exc
            except Exception:
                await asyncio.to_thread(self._close_proc_sync)
                raise
            self._last_used_at = time.monotonic()

        if "error" in body and body["error"]:
            raise McpClientError(f"MCP error ({method}): {body['error']}")
        result = body.get("result", {})
        return result if isinstance(result, dict) else {"value": result}

    async def aclose(self) -> None:
        await asyncio.to_thread(self._close_proc_sync)

    async def __aenter__(self) -> McpStdioBridge:
        return self

    async def __aexit__(self, *args: object) -> None:
        await self.aclose()

    async def list_tools(self) -> list[dict[str, Any]]:
        result = await self._rpc("tools/list")
        tools = result.get("tools", [])
        return [t for t in tools if isinstance(t, dict)]

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        return await self._rpc("tools/call", {"name": name, "arguments": arguments})


def build_mcp_bridge(
    *,
    transport: str,
    url: str | None = None,
    command: str | None = None,
    args: list[str] | None = None,
    env: dict[str, str] | None = None,
    bearer_token: str | None = None,
    allowed_stdio_binaries: set[str] | frozenset[str] | None = None,
    timeout_seconds: float = 30.0,
    http_transport: httpx.AsyncBaseTransport | None = None,
) -> McpBridge:
    """Construye el puente MCP adecuado (`streamable_http` o `stdio`)."""
    if transport == "stdio":
        return McpStdioBridge(
            command=command or "",
            args=args or [],
            env=env or {},
            allowed_binaries=allowed_stdio_binaries,
            timeout_seconds=timeout_seconds,
        )
    if not url:
        raise McpClientError("El servidor MCP HTTP requiere una `url` válida.")
    return McpHttpBridge(
        url=url,
        bearer_token=bearer_token,
        timeout_seconds=timeout_seconds,
        http_transport=http_transport,
    )
