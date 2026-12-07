"""Adaptador ACP (Agent Client Protocol) para `gemini --acp`.

Gemini CLI actúa como *Agent* y `mb-ade` como *Client*: hablamos JSON-RPC 2.0 sobre
stdio (NDJSON, un mensaje por línea). Flujo de un turno:

1. `initialize` -> negocia versión y capacidades (`loadSession`).
2. `session/load` (si hay sesión previa y el agente lo soporta) o `session/new`.
   - Si el agente pide autenticación, se invoca `authenticate` una vez y se reintenta.
3. `session/prompt` -> el agente transmite `session/update` (chunks de texto, tool calls)
   y puede pedir `session/request_permission`, que resolvemos con `permission_handler`.
4. La respuesta de `session/prompt` (`stopReason`) cierra el turno.

El proceso vive un turno por vez; la continuidad se logra con `session/load`. Si el
agente no soporta `loadSession`, se lanza `GeminiAcpSessionNotResumableError` para que
el runner reintente con el contexto completo (mismo mecanismo que OpenCode CLI).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import subprocess
import threading
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.infrastructure.llm.opencode_cli import (
    OpenCodeCliCancelledError,
    OpenCodeCliError,
    OpenCodeCliResult,
    OpenCodeToolEvent,
    _terminate_process_tree,
)

logger = logging.getLogger(__name__)

ACP_PROTOCOL_VERSION = 1
_METHOD_NOT_FOUND = -32601


class GeminiAcpError(OpenCodeCliError):
    """Error controlado al ejecutar un turno de Gemini CLI vía ACP."""


class GeminiAcpCancelledError(OpenCodeCliCancelledError):
    """El turno de Gemini CLI fue cancelado por el usuario."""


class GeminiAcpSessionNotResumableError(GeminiAcpError):
    """La sesión previa no puede reanudarse (agente sin `loadSession` o sesión inválida)."""


class _RpcError(Exception):
    def __init__(self, code: int, message: str, data: Any = None) -> None:
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message
        self.data = data


@dataclass(slots=True)
class AcpPermissionOption:
    option_id: str
    name: str
    kind: str  # allow_once | allow_always | reject_once | reject_always


@dataclass(slots=True)
class AcpPermissionRequest:
    """Solicitud `session/request_permission` normalizada."""

    tool_call_id: str
    title: str
    kind: str
    raw_input: dict[str, Any] = field(default_factory=dict)
    locations: list[str] = field(default_factory=list)
    options: list[AcpPermissionOption] = field(default_factory=list)

    def pick_option(self, *, allow: bool) -> str | None:
        """Devuelve el `optionId` de una sola vez (`*_once`) para permitir o rechazar."""
        wanted = ("allow_once", "allow_always") if allow else ("reject_once", "reject_always")
        for kind in wanted:
            for opt in self.options:
                if opt.kind == kind:
                    return opt.option_id
        return None


# Respuesta del handler: "allow" | "reject" (el adaptador elige el optionId adecuado)
PermissionHandler = Callable[[AcpPermissionRequest], Awaitable[str]]


def parse_permission_request(params: dict[str, Any]) -> AcpPermissionRequest:
    raw_tc = params.get("toolCall")
    tool_call: dict[str, Any] = raw_tc if isinstance(raw_tc, dict) else {}
    raw_in = tool_call.get("rawInput")
    raw_input: dict[str, Any] = raw_in if isinstance(raw_in, dict) else {}
    locations: list[str] = []
    for loc in tool_call.get("locations") or []:
        if isinstance(loc, dict) and isinstance(loc.get("path"), str):
            locations.append(loc["path"])
    options: list[AcpPermissionOption] = []
    for opt in params.get("options") or []:
        if isinstance(opt, dict) and opt.get("optionId"):
            options.append(
                AcpPermissionOption(
                    option_id=str(opt["optionId"]),
                    name=str(opt.get("name") or opt["optionId"]),
                    kind=str(opt.get("kind") or ""),
                )
            )
    return AcpPermissionRequest(
        tool_call_id=str(tool_call.get("toolCallId") or ""),
        title=str(tool_call.get("title") or ""),
        kind=str(tool_call.get("kind") or "other"),
        raw_input=raw_input,
        locations=locations,
        options=options,
    )


def _content_to_text(content: Any) -> str:
    """Extrae texto de bloques ACP (`ContentBlock` o `ToolCallContent`)."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(t for t in (_content_to_text(c) for c in content) if t)
    if isinstance(content, dict):
        ctype = content.get("type")
        if ctype == "text":
            return str(content.get("text") or "")
        if ctype == "content":
            return _content_to_text(content.get("content"))
        if ctype == "diff":
            path = content.get("path") or ""
            return f"[diff] {path}"
        if ctype == "terminal":
            return f"[terminal] {content.get('terminalId', '')}"
    return ""


@dataclass(slots=True)
class _PooledAcpEntry:
    session: _AcpProcess
    session_id: str
    model_id: str
    last_used: float


_ACP_POOL: dict[tuple[str, str, str, str], _PooledAcpEntry] = {}
_ACP_POOL_IDLE_TTL_SECONDS = 600.0


async def close_all_acp_sessions() -> None:
    """Cierra todos los procesos ACP cacheados en el pool."""
    entries = list(_ACP_POOL.values())
    _ACP_POOL.clear()
    for entry in entries:
        await entry.session.close()


async def _evict_expired_acp_entries() -> None:
    now = time.monotonic()
    expired_keys = [
        k
        for k, entry in _ACP_POOL.items()
        if entry.session.exited or (now - entry.last_used) > _ACP_POOL_IDLE_TTL_SECONDS
    ]
    for k in expired_keys:
        entry = _ACP_POOL.pop(k, None)
        if entry is not None:
            await entry.session.close()


@dataclass(slots=True)
class _PendingToolCall:
    title: str
    kind: str
    raw_input: dict[str, Any]
    started: float
    output_parts: list[str] = field(default_factory=list)


_ANTIGRAVITY_FALLBACK_MODELS: tuple[tuple[str, str], ...] = (
    ("gemini-4-neon-high", "Gemini 4 Neon (High)"),
    ("gemini-4-neon-xhigh", "Gemini 4 Neon (XHigh)"),
    ("gemini-4-neon-medium", "Gemini 4 Neon (Medium)"),
    ("gemini-4-neon-low", "Gemini 4 Neon (Low)"),
    ("gemini-4-carbon-high", "Gemini 4 Carbon (High)"),
    ("gemini-4-carbon-medium", "Gemini 4 Carbon (Medium)"),
    ("gemini-4-carbon-low", "Gemini 4 Carbon (Low)"),
    ("gemini-4-hydrogen-high", "Gemini 4 Hydrogen (High)"),
    ("gemini-4-hydrogen-xhigh", "Gemini 4 Hydrogen (XHigh)"),
    ("gemini-4-hydrogen-medium", "Gemini 4 Hydrogen (Medium)"),
    ("gemini-4-hydrogen-low", "Gemini 4 Hydrogen (Low)"),
    ("gemini-pro-orchestrator-neon", "Orchestrator (Neon)"),
    ("gemini-pro-orchestrator", "Orchestrator (Carbon)"),
    ("gemini-pro-orchestrator-argon", "Orchestrator (Argon)"),
    ("claude-opus-5-5-low", "Claude Opus 5.5 (Low)"),
    ("claude-opus-5-5-medium", "Claude Opus 5.5 (Medium)"),
    ("claude-opus-5-5-high", "Claude Opus 5.5 (High)"),
    ("claude-sonnet-5-5-low", "Claude Sonnet 5.5 (Low)"),
    ("claude-sonnet-5-5-medium", "Claude Sonnet 5.5 (Medium)"),
    ("claude-sonnet-5-5-high", "Claude Sonnet 5.5 (High)"),
)
_ANTIGRAVITY_MODELS_CACHE: tuple[float, list[tuple[str, str]]] | None = None
_ANTIGRAVITY_MODELS_CACHE_TTL_SECONDS = 60.0


def resolve_antigravity_binary(binary_path: str | None = None) -> str | None:
    """Resuelve el ejecutable `agy` en PATH o en la ruta por defecto de Windows."""
    candidate = (binary_path or "").strip() or "agy"
    resolved = shutil.which(candidate)
    if resolved:
        return resolved
    if Path(candidate).exists():
        return candidate
    if os.name == "nt" and candidate.lower() in ("agy", "agy.exe"):
        win_default = Path.home() / "AppData" / "Local" / "agy" / "bin" / "agy.exe"
        if win_default.exists():
            return str(win_default)
    return None


def parse_antigravity_models_output(raw: str) -> list[tuple[str, str]]:
    """Extrae pares `(model_id, label)` desde la salida de `agy models`."""
    parsed: list[tuple[str, str]] = []
    seen: set[str] = set()
    for line in (raw or "").splitlines():
        clean = line.strip()
        if not clean or clean.lower().startswith("fetching "):
            continue
        if "\t" in clean:
            model_id, label = clean.split("\t", 1)
        else:
            parts = clean.split(None, 1)
            model_id = parts[0]
            label = parts[1] if len(parts) > 1 else parts[0]
        mid = model_id.strip()
        if not mid or mid in seen:
            continue
        seen.add(mid)
        parsed.append((mid, label.strip() or mid))
    return parsed


async def list_antigravity_cli_models(binary_path: str | None = None) -> list[tuple[str, str]]:
    """Lista los modelos disponibles en `agy models` con cache corto y fallback curado."""
    global _ANTIGRAVITY_MODELS_CACHE
    now = time.monotonic()
    if (
        _ANTIGRAVITY_MODELS_CACHE is not None
        and (now - _ANTIGRAVITY_MODELS_CACHE[0]) < _ANTIGRAVITY_MODELS_CACHE_TTL_SECONDS
    ):
        return list(_ANTIGRAVITY_MODELS_CACHE[1])

    resolved = resolve_antigravity_binary(binary_path)
    if resolved is None:
        return list(_ANTIGRAVITY_FALLBACK_MODELS)

    try:
        completed = await asyncio.to_thread(
            subprocess.run,
            [resolved, "models"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=8.0,
            check=False,
        )
        if completed.returncode == 0:
            items = parse_antigravity_models_output(completed.stdout or "")
            if items:
                _ANTIGRAVITY_MODELS_CACHE = (now, items)
                return list(items)
    except Exception:
        logger.debug("No se pudo consultar `agy models` en vivo; usando fallback curado.")
    return list(_ANTIGRAVITY_FALLBACK_MODELS)


class GeminiAcpAdapter:
    """Ejecuta turnos de CLI compatibles con ACP (`gemini --acp` o `agy acp`) con streaming."""

    def __init__(
        self,
        binary_path: str | None = None,
        acp_flag: str = "--acp",
        extra_env: dict[str, str] | None = None,
        cli_model_flag: bool = True,
        set_model_via_rpc: bool = False,
        provider_label: str = "Gemini CLI",
    ) -> None:
        self._binary = binary_path or shutil.which("gemini") or "gemini"
        self._acp_flag = acp_flag
        self._extra_env = dict(extra_env or {})
        self._cli_model_flag = cli_model_flag
        self._set_model_via_rpc = set_model_via_rpc
        self._provider_label = provider_label

    def _resolve_binary(self) -> str:
        resolved = shutil.which(self._binary)
        if resolved:
            return resolved
        if Path(self._binary).exists():
            return self._binary
        if not self._cli_model_flag:
            agy_resolved = resolve_antigravity_binary(self._binary)
            if agy_resolved:
                return agy_resolved
            raise GeminiAcpError(
                f"No se encontró el binario '{self._binary}'. Verificá que Antigravity CLI "
                "(`agy`) esté instalado en el host."
            )
        raise GeminiAcpError(
            f"No se encontró el binario '{self._binary}'. Instalá Gemini CLI "
            "(`npm install -g @google/gemini-cli`) en el contenedor worker."
        )

    async def run_turn(
        self,
        *,
        prompt: str,
        cwd: Path,
        provider_name: str = "gemini_acp",
        base_url: str = "",
        api_key: str | None = None,
        model_id: str = "",
        external_session_id: str | None = None,
        conversation_id: str | None = None,
        reasoning_effort: str | None = None,
        timeout_seconds: float = 600.0,
        cancel_poll_interval_seconds: float = 0.4,
        should_cancel: Callable[[], Awaitable[bool]] | None = None,
        on_text_delta: Callable[[str], Awaitable[None]] | None = None,
        on_tool_event: Callable[[OpenCodeToolEvent], Awaitable[None]] | None = None,
        permission_handler: PermissionHandler | None = None,
        auth_timeout_seconds: float = 45.0,
    ) -> OpenCodeCliResult:
        del provider_name, base_url, reasoning_effort  # no aplican a ACP
        if should_cancel is not None and await should_cancel():
            raise GeminiAcpCancelledError("Ejecución cancelada antes de iniciar Gemini CLI.")

        binary = self._resolve_binary()
        cwd.mkdir(parents=True, exist_ok=True)
        cwd_str = str(cwd.resolve())
        clean_model = (model_id or "").strip()
        cmd = [binary, self._acp_flag]
        if self._cli_model_flag and clean_model and clean_model not in ("default", "mock-default"):
            cmd.extend(["--model", clean_model])

        env = dict(os.environ)
        env.update(self._extra_env)
        if api_key:
            env["GEMINI_API_KEY"] = api_key

        await _evict_expired_acp_entries()
        pool_key = (
            (conversation_id, binary, self._acp_flag, cwd_str)
            if conversation_id
            else None
        )
        pooled: _PooledAcpEntry | None = None
        if pool_key is not None:
            candidate = _ACP_POOL.pop(pool_key, None)
            if (
                candidate is not None
                and not candidate.session.exited
                and (not external_session_id or candidate.session_id == external_session_id)
                and (not self._cli_model_flag or candidate.model_id == clean_model)
            ):
                pooled = candidate
            elif candidate is not None:
                await candidate.session.close()

        reused_pooled = pooled is not None
        if pooled is not None:
            session = pooled.session
        else:
            session = _AcpProcess(cmd=cmd, cwd=cwd, env=env)
            await session.start()

        started = time.perf_counter()
        paused_seconds = 0.0  # tiempo esperando aprobación humana (no cuenta para timeout)
        ttft_ms: int | None = None
        text_parts: list[str] = []
        tool_events: list[OpenCodeToolEvent] = []
        pending_tools: dict[str, _PendingToolCall] = {}
        streaming_enabled = False  # ignora el replay de historial durante `session/load`
        session_id: str | None = None
        in_tokens = out_tokens = cached_tokens = reasoning_tokens = 0

        async def _finish_tool(tool_call_id: str, status: str, extra_output: str = "") -> None:
            pending = pending_tools.pop(tool_call_id, None)
            if pending is None:
                return
            if extra_output:
                pending.output_parts.append(extra_output)
            tev = OpenCodeToolEvent(
                tool_name=(pending.kind or "tool")[:60]
                + (f": {pending.title}" if pending.title else ""),
                status="completed" if status == "completed" else "failed",
                arguments=pending.raw_input,
                output="\n".join(p for p in pending.output_parts if p)[:4000],
                duration_ms=max(0, int((time.perf_counter() - pending.started) * 1000)),
            )
            tool_events.append(tev)
            if on_tool_event is not None:
                await on_tool_event(tev)

        async def _on_notification(method: str, params: dict[str, Any]) -> None:
            nonlocal ttft_ms
            if method != "session/update" or not streaming_enabled:
                return
            update = params.get("update")
            if not isinstance(update, dict):
                return
            kind = update.get("sessionUpdate")
            if kind == "agent_message_chunk":
                chunk = _content_to_text(update.get("content"))
                if chunk:
                    if ttft_ms is None:
                        ttft_ms = max(1, int((time.perf_counter() - started) * 1000))
                    text_parts.append(chunk)
                    if on_text_delta is not None:
                        await on_text_delta(chunk)
            elif kind == "tool_call":
                tcid = str(update.get("toolCallId") or f"tc-{len(pending_tools)}")
                raw_input = update.get("rawInput")
                pending_tools[tcid] = _PendingToolCall(
                    title=str(update.get("title") or ""),
                    kind=str(update.get("kind") or "other"),
                    raw_input=raw_input if isinstance(raw_input, dict) else {},
                    started=time.perf_counter(),
                    output_parts=[_content_to_text(update.get("content"))],
                )
                status = str(update.get("status") or "")
                if status in ("completed", "failed"):
                    await _finish_tool(tcid, status)
            elif kind == "tool_call_update":
                tcid = str(update.get("toolCallId") or "")
                pending = pending_tools.get(tcid)
                if pending is not None:
                    if update.get("title"):
                        pending.title = str(update["title"])
                    if isinstance(update.get("rawInput"), dict):
                        pending.raw_input = update["rawInput"]
                    text = _content_to_text(update.get("content"))
                    if text:
                        pending.output_parts.append(text)
                status = str(update.get("status") or "")
                if status in ("completed", "failed"):
                    await _finish_tool(tcid, status)

        async def _on_request(method: str, params: dict[str, Any]) -> Any:
            nonlocal paused_seconds
            if method == "session/request_permission":
                req = parse_permission_request(params)
                decision = "reject"
                if permission_handler is not None:
                    pause_start = time.perf_counter()
                    try:
                        decision = await permission_handler(req)
                    finally:
                        paused_seconds += time.perf_counter() - pause_start
                option_id = req.pick_option(allow=decision == "allow")
                if option_id is None:
                    return {"outcome": {"outcome": "cancelled"}}
                return {"outcome": {"outcome": "selected", "optionId": option_id}}
            raise _RpcError(_METHOD_NOT_FOUND, f"Método no soportado por mb-ade: {method}")

        session.on_notification = _on_notification
        session.on_request = _on_request

        async def _call(method: str, params: dict[str, Any], timeout: float | None = None) -> Any:
            """Llama un método y vigila cancelación/timeout mientras espera la respuesta."""
            fut = session.send_request(method, params)
            poll = max(0.05, float(cancel_poll_interval_seconds))
            local_deadline = time.perf_counter() + timeout if timeout else None
            while True:
                try:
                    return await asyncio.wait_for(asyncio.shield(fut), timeout=poll)
                except TimeoutError:
                    pass
                if session.exited and not fut.done():
                    tail = session.stderr_tail() or "sin stderr"
                    raise GeminiAcpError(f"Gemini CLI terminó inesperadamente: {tail}")
                if should_cancel is not None and await should_cancel():
                    if session_id:
                        session.send_notification("session/cancel", {"sessionId": session_id})
                    raise GeminiAcpCancelledError(
                        "Ejecución de Gemini CLI detenida por el usuario."
                    )
                now = time.perf_counter()
                if local_deadline is not None and now >= local_deadline:
                    raise GeminiAcpError(f"Gemini CLI no respondió `{method}` a tiempo.")
                if (now - started - paused_seconds) >= timeout_seconds:
                    raise GeminiAcpError(f"Gemini CLI superó el timeout de {timeout_seconds}s")

        turn_succeeded = False
        try:
            if reused_pooled and pooled is not None:
                session_id = pooled.session_id
                if (
                    self._set_model_via_rpc
                    and clean_model
                    and clean_model not in ("default", "mock-default", "auto")
                    and pooled.model_id != clean_model
                ):
                    try:
                        await _call(
                            "session/set_model",
                            {"sessionId": session_id, "modelId": clean_model},
                            timeout=30.0,
                        )
                    except _RpcError as exc:
                        if exc.code != _METHOD_NOT_FOUND:
                            raise
            else:
                init_result = await _call(
                    "initialize",
                    {
                        "protocolVersion": ACP_PROTOCOL_VERSION,
                        "clientCapabilities": {
                            "fs": {"readTextFile": False, "writeTextFile": False},
                            "terminal": False,
                        },
                    },
                    timeout=60.0,
                )
                agent_caps = (init_result or {}).get("agentCapabilities") or {}
                auth_methods = [
                    str(m.get("id"))
                    for m in (init_result or {}).get("authMethods") or []
                    if isinstance(m, dict) and m.get("id")
                ]
                can_load = bool(agent_caps.get("loadSession"))

                async def _authenticate() -> None:
                    preferred = (
                        ["gemini-api-key", "oauth-personal"] if api_key else ["oauth-personal"]
                    )
                    method_id = next((m for m in preferred if m in auth_methods), None)
                    if method_id is None and auth_methods:
                        method_id = auth_methods[0]
                    if method_id is None:
                        raise GeminiAcpError(
                            "Gemini CLI requiere autenticación y no ofreció métodos."
                        )
                    try:
                        await _call(
                            "authenticate", {"methodId": method_id}, timeout=auth_timeout_seconds
                        )
                    except (GeminiAcpError, _RpcError) as exc:
                        raise GeminiAcpError(
                            "Gemini CLI no está autenticado. Ejecutá una vez "
                            "`docker compose exec -it worker gemini` y elegí 'Sign in with Google' "
                            f"(o asociá una GEMINI_API_KEY al proveedor). Detalle: {exc}"
                        ) from exc

                async def _with_auth_retry(method: str, params: dict[str, Any]) -> Any:
                    try:
                        return await _call(method, params, timeout=90.0)
                    except _RpcError as exc:
                        if exc.code == _METHOD_NOT_FOUND:
                            raise
                        msg = (exc.message or "").lower()
                        if "auth" not in msg and exc.code not in (-32000, -32001):
                            raise
                        await _authenticate()
                        return await _call(method, params, timeout=90.0)

                if external_session_id:
                    if not can_load:
                        raise GeminiAcpSessionNotResumableError(
                            "Gemini CLI no soporta `session/load`; "
                            "se reinicia con contexto completo."
                        )
                    try:
                        await _with_auth_retry(
                            "session/load",
                            {"sessionId": external_session_id, "cwd": cwd_str, "mcpServers": []},
                        )
                    except _RpcError as exc:
                        raise GeminiAcpSessionNotResumableError(
                            f"No se pudo reanudar la sesión {external_session_id}: {exc}"
                        ) from exc
                    session_id = external_session_id
                else:
                    new_result = await _with_auth_retry(
                        "session/new", {"cwd": cwd_str, "mcpServers": []}
                    )
                    session_id = str((new_result or {}).get("sessionId") or "") or None
                    if not session_id:
                        raise GeminiAcpError(
                            f"{self._provider_label} no devolvió `sessionId` en `session/new`."
                        )

                if (
                    self._set_model_via_rpc
                    and clean_model
                    and clean_model not in ("default", "mock-default", "auto")
                ):
                    try:
                        await _call(
                            "session/set_model",
                            {"sessionId": session_id, "modelId": clean_model},
                            timeout=30.0,
                        )
                    except _RpcError as exc:
                        if exc.code != _METHOD_NOT_FOUND:
                            raise

            # Desde acá los `session/update` pertenecen al turno actual.
            streaming_enabled = True
            prompt_result = await _call(
                "session/prompt",
                {"sessionId": session_id, "prompt": [{"type": "text", "text": prompt}]},
            )
            stop_reason = str((prompt_result or {}).get("stopReason") or "end_turn")
            usage = (prompt_result or {}).get("usage") or (
                (prompt_result or {}).get("_meta") or {}
            ).get("usage")
            if isinstance(usage, dict):
                in_tokens = int(usage.get("inputTokens") or usage.get("input_tokens") or 0)
                out_tokens = int(usage.get("outputTokens") or usage.get("output_tokens") or 0)
                cached_tokens = int(
                    usage.get("cachedReadTokens") or usage.get("cached_tokens") or 0
                )
                reasoning_tokens = int(
                    usage.get("thoughtTokens") or usage.get("reasoning_tokens") or 0
                )
            if stop_reason == "cancelled":
                raise GeminiAcpCancelledError("Gemini CLI canceló el turno.")
            for tcid in list(pending_tools):
                await _finish_tool(tcid, "completed")
            turn_succeeded = True
        except _RpcError as exc:
            raise GeminiAcpError(f"Gemini CLI devolvió un error ACP: {exc}") from exc
        finally:
            session.on_notification = None
            session.on_request = None
            if turn_succeeded and pool_key is not None and session_id and not session.exited:
                _ACP_POOL[pool_key] = _PooledAcpEntry(
                    session=session,
                    session_id=session_id,
                    model_id=clean_model,
                    last_used=time.monotonic(),
                )
            else:
                await session.close()

        content = "".join(text_parts).strip()
        if not content and stop_reason == "refusal":
            content = "(Gemini se negó a responder esta solicitud.)"
        return OpenCodeCliResult(
            content=content,
            external_session_id=session_id,
            input_tokens=in_tokens,
            output_tokens=out_tokens,
            cached_input_tokens=cached_tokens,
            reasoning_tokens=reasoning_tokens,
            ttft_ms=ttft_ms,
            tool_events=tool_events,
            model_id=clean_model or "gemini-cli",
        )


class _AcpProcess:
    """Proceso `gemini --acp` con lectura en hilo (compatible con Windows) y JSON-RPC."""

    def __init__(self, *, cmd: list[str], cwd: Path, env: dict[str, str]) -> None:
        self._cmd = cmd
        self._cwd = cwd
        self._env = env
        self._proc: subprocess.Popen[str] | None = None
        self._write_lock = threading.Lock()
        self._next_id = 0
        self._pending: dict[int, asyncio.Future[Any]] = {}
        self._loop: asyncio.AbstractEventLoop | None = None
        self._dispatch_task: asyncio.Task[None] | None = None
        self._queue: asyncio.Queue[str | None] = asyncio.Queue()
        self._stderr_lines: list[str] = []
        self.exited = False
        self.on_notification: Callable[[str, dict[str, Any]], Awaitable[None]] | None = None
        self.on_request: Callable[[str, dict[str, Any]], Awaitable[Any]] | None = None

    async def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        popen_kwargs: dict[str, Any] = {
            "cwd": str(self._cwd),
            "env": self._env,
            "stdin": subprocess.PIPE,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "bufsize": 1,
        }
        if os.name != "nt":
            popen_kwargs["start_new_session"] = True
        try:
            self._proc = await asyncio.to_thread(
                lambda: subprocess.Popen(self._cmd, **popen_kwargs)
            )
        except OSError as exc:
            raise GeminiAcpError(f"No se pudo iniciar Gemini CLI: {exc}") from exc
        threading.Thread(target=self._read_stdout, daemon=True).start()
        threading.Thread(target=self._read_stderr, daemon=True).start()
        self._dispatch_task = asyncio.create_task(self._dispatch_loop())

    def _read_stdout(self) -> None:
        assert self._proc is not None and self._proc.stdout is not None and self._loop is not None
        try:
            for line in self._proc.stdout:
                self._loop.call_soon_threadsafe(self._queue.put_nowait, line)
        except Exception:  # pragma: no cover - cierre abrupto del pipe
            pass
        finally:
            self._loop.call_soon_threadsafe(self._queue.put_nowait, None)

    def _read_stderr(self) -> None:
        assert self._proc is not None and self._proc.stderr is not None
        try:
            for line in self._proc.stderr:
                self._stderr_lines.append(line.rstrip())
                if len(self._stderr_lines) > 60:
                    del self._stderr_lines[:20]
        except Exception:  # pragma: no cover
            pass

    def stderr_tail(self) -> str:
        return " | ".join(line for line in self._stderr_lines[-6:] if line)[:600]

    def _write(self, payload: dict[str, Any]) -> None:
        if self._proc is None or self._proc.stdin is None or self.exited:
            return
        data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n"
        with self._write_lock:
            try:
                self._proc.stdin.write(data)
                self._proc.stdin.flush()
            except (BrokenPipeError, OSError, ValueError):
                self.exited = True

    def send_request(self, method: str, params: dict[str, Any]) -> asyncio.Future[Any]:
        assert self._loop is not None
        self._next_id += 1
        req_id = self._next_id
        fut: asyncio.Future[Any] = self._loop.create_future()
        self._pending[req_id] = fut
        self._write({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params})
        return fut

    def send_notification(self, method: str, params: dict[str, Any]) -> None:
        self._write({"jsonrpc": "2.0", "method": method, "params": params})

    async def _dispatch_loop(self) -> None:
        while True:
            line = await self._queue.get()
            if line is None:
                self.exited = True
                err = GeminiAcpError(
                    f"Gemini CLI cerró la conexión ACP: {self.stderr_tail() or 'sin detalle'}"
                )
                for fut in self._pending.values():
                    if not fut.done():
                        fut.set_exception(err)
                self._pending.clear()
                return
            text = line.strip()
            if not text or not text.startswith("{"):
                continue
            try:
                msg = json.loads(text)
            except json.JSONDecodeError:
                continue
            if not isinstance(msg, dict):
                continue
            try:
                await self._handle_message(msg)
            except Exception:
                logger.exception("Error procesando mensaje ACP")

    async def _handle_message(self, msg: dict[str, Any]) -> None:
        method = msg.get("method")
        msg_id = msg.get("id")
        raw_params = msg.get("params")
        params: dict[str, Any] = raw_params if isinstance(raw_params, dict) else {}
        if method is None and msg_id is not None:
            fut = self._pending.pop(int(msg_id), None) if isinstance(msg_id, int) else None
            if fut is None or fut.done():
                return
            if isinstance(msg.get("error"), dict):
                err = msg["error"]
                fut.set_exception(
                    _RpcError(
                        int(err.get("code", -32603)), str(err.get("message", "")), err.get("data")
                    )
                )
            else:
                fut.set_result(msg.get("result"))
            return
        if not isinstance(method, str):
            return
        if msg_id is None:
            if self.on_notification is not None:
                await self.on_notification(method, params)
            return
        # Request entrante del agente: responder siempre (resultado o error).
        try:
            if self.on_request is None:
                raise _RpcError(_METHOD_NOT_FOUND, f"Método no soportado: {method}")
            result = await self.on_request(method, params)
            self._write({"jsonrpc": "2.0", "id": msg_id, "result": result})
        except _RpcError as exc:
            self._write(
                {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "error": {"code": exc.code, "message": exc.message},
                }
            )
        except Exception as exc:  # pragma: no cover - defensivo
            self._write(
                {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32603, "message": str(exc)}}
            )

    async def close(self) -> None:
        proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                if proc.stdin is not None:
                    proc.stdin.close()
            except Exception:
                pass
            await asyncio.to_thread(_terminate_process_tree, proc)
        self.exited = True
        if self._dispatch_task is not None:
            self._dispatch_task.cancel()
            await asyncio.gather(self._dispatch_task, return_exceptions=True)
