from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import shutil
import signal
import socket
import subprocess
import threading
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.core.network import resolve_container_url_for_host

logger = logging.getLogger(__name__)

_FENCED_BLOCK_RE = re.compile(r"(```[^\n]*\n)(.*?)(\n```)", re.DOTALL)


def compact_cli_output(
    text: str,
    *,
    max_chars: int = 8000,
    max_block_chars: int = 2500,
) -> str:
    """Compacta bloques grandes de código/diff/stdout y recorta salidas excesivas."""
    raw = (text or "").strip()
    if not raw:
        return ""

    if max_block_chars > 200:

        def _shrink_block(match: re.Match[str]) -> str:
            opener, body, closer = match.group(1), match.group(2), match.group(3)
            if len(body) <= max_block_chars:
                return match.group(0)
            head_len = int(max_block_chars * 0.6)
            tail_len = int(max_block_chars * 0.25)
            omitted = len(body) - head_len - tail_len
            omitted_lines = body[head_len : len(body) - tail_len].count("\n")
            marker = (
                f"\n... [{omitted} chars / ~{max(1, omitted_lines)} líneas omitidas "
                "para ahorrar contexto] ...\n"
            )
            return f"{opener}{body[:head_len].rstrip()}{marker}{body[-tail_len:].lstrip()}{closer}"

        raw = _FENCED_BLOCK_RE.sub(_shrink_block, raw)

    if max_chars > 300 and len(raw) > max_chars:
        head_len = int(max_chars * 0.72)
        tail_len = int(max_chars * 0.2)
        omitted = len(raw) - head_len - tail_len
        notice = (
            f"\n\n... [{omitted} caracteres omitidos para ahorrar contexto; "
            "los cambios completos quedan en el worktree/Activity] ...\n\n"
        )
        raw = f"{raw[:head_len].rstrip()}{notice}{raw[-tail_len:].lstrip()}"

    return raw


class OpenCodeCliError(RuntimeError):
    """Error controlado al ejecutar una sesión de OpenCode CLI."""


class OpenCodeCliCancelledError(RuntimeError):
    """La ejecución de OpenCode CLI fue cancelada explícitamente por el usuario."""


def _normalize_reasoning_effort(value: str | None) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip().lower()
    if not cleaned or cleaned == "default":
        return None
    return cleaned


def _terminate_process_tree(proc: subprocess.Popen[str]) -> None:
    """Detiene limpiamente el proceso CLI y sus subprocesos hijos (Linux/Windows)."""
    if proc.poll() is not None:
        return
    killpg = getattr(os, "killpg", None)
    getpgid = getattr(os, "getpgid", None)
    sigkill = getattr(signal, "SIGKILL", signal.SIGTERM)
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True,
                timeout=5.0,
                check=False,
            )
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                proc.kill()
            return
        if callable(killpg) and callable(getpgid):
            try:
                killpg(getpgid(proc.pid), signal.SIGTERM)
            except ProcessLookupError:
                return
            except Exception:
                proc.terminate()
        else:
            proc.terminate()
        try:
            proc.wait(timeout=2.0)
            return
        except subprocess.TimeoutExpired:
            pass
        if callable(killpg) and callable(getpgid):
            try:
                killpg(getpgid(proc.pid), sigkill)
            except ProcessLookupError:
                return
            except Exception:
                proc.kill()
        else:
            proc.kill()
        proc.wait(timeout=2.0)
    except Exception:
        pass


@dataclass(slots=True)
class OpenCodeToolEvent:
    tool_name: str
    status: str
    arguments: dict[str, Any] = field(default_factory=dict)
    output: str = ""
    duration_ms: int | None = None


@dataclass(slots=True)
class OpenCodeCliResult:
    content: str
    external_session_id: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    cached_input_tokens: int = 0
    reasoning_tokens: int = 0
    ttft_ms: int | None = None
    tool_events: list[OpenCodeToolEvent] = field(default_factory=list)
    model_id: str = ""


def build_opencode_config_content(
    *,
    provider_name: str,
    base_url: str,
    api_key: str | None,
    model_id: str,
    conversation_id: str | None = None,
    reasoning_effort: str | None = None,
) -> tuple[str, str]:
    """Construye `OPENCODE_CONFIG_CONTENT` inline y devuelve `(config_json, cli_model_ref)`.

    Permite reutilizar cualquier proveedor OpenCode Go o OpenAI-compatible ya configurado en ADE
    sin escribir archivos de configuración permanentes en disco.
    """
    clean_url = resolve_container_url_for_host((base_url or "").strip())
    clean_model = (model_id or "default").strip()
    clean_effort = _normalize_reasoning_effort(reasoning_effort)
    headers: dict[str, str] = {}
    if conversation_id:
        headers["x-opencode-session"] = f"ade-{conversation_id}"

    # Si el usuario ya pasó `provider/model` y no hay base_url custom, respetarlo directo
    if "/" in clean_model and not clean_url:
        cfg: dict[str, Any] = {
            "agent": {"title": {"disable": True}},
            "permission": {"*": "allow"},
        }
        prov_key, raw_model_id = clean_model.split("/", 1)
        prov_entry: dict[str, Any] = {}
        if api_key:
            prov_entry["options"] = {"apiKey": api_key}
        if clean_effort and raw_model_id:
            prov_entry["models"] = {
                raw_model_id: {
                    "reasoning": True,
                    "options": {"reasoningEffort": clean_effort},
                    "variants": {clean_effort: {"reasoningEffort": clean_effort}},
                }
            }
        if prov_entry:
            cfg["provider"] = {prov_key: prov_entry}
        return json.dumps(cfg, ensure_ascii=False), clean_model

    provider_options: dict[str, Any] = {}
    if clean_url:
        provider_options["baseURL"] = clean_url
    if api_key:
        provider_options["apiKey"] = api_key
    if headers:
        provider_options["headers"] = headers

    model_cfg: dict[str, Any] = {"name": clean_model}
    if clean_effort:
        model_cfg["reasoning"] = True
        model_cfg["options"] = {"reasoningEffort": clean_effort}
        model_cfg["variants"] = {clean_effort: {"reasoningEffort": clean_effort}}

    config: dict[str, Any] = {
        "agent": {"title": {"disable": True}},
        "permission": {"*": "allow"},
        "provider": {
            "ade": {
                "npm": "@ai-sdk/openai-compatible",
                "name": provider_name or "ADE Provider",
                "options": provider_options,
                "models": {
                    clean_model: model_cfg,
                },
            }
        },
    }
    return json.dumps(config, ensure_ascii=False), f"ade/{clean_model}"


def parse_opencode_json_event(raw_line: str) -> dict[str, Any] | None:
    """Parsea una línea JSONL de `opencode run --format json` de forma resiliente."""
    line = (raw_line or "").strip()
    if not line or not line.startswith("{"):
        return None
    try:
        parsed = json.loads(line)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        return None


def extract_session_id(ev: dict[str, Any]) -> str | None:
    for key in ("sessionID", "session_id", "sessionId"):
        val = ev.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    part = ev.get("part")
    if isinstance(part, dict):
        for key in ("sessionID", "session_id", "sessionId"):
            val = part.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    return None


def extract_text_delta(ev: dict[str, Any]) -> str | None:
    ev_type = str(ev.get("type", "")).lower()
    raw_part = ev.get("part")
    part: dict[str, Any] = raw_part if isinstance(raw_part, dict) else {}
    if ev_type == "text":
        for candidate in (part.get("text"), ev.get("text"), ev.get("delta"), part.get("delta")):
            if isinstance(candidate, str) and candidate:
                return candidate
    if ev_type in ("message.part.updated", "text_delta", "content_delta"):
        delta = ev.get("delta") or part.get("delta") or part.get("text")
        if isinstance(delta, str) and delta:
            return delta
    return None


def extract_tool_event(
    ev: dict[str, Any], *, max_output_chars: int = 800
) -> OpenCodeToolEvent | None:
    if str(ev.get("type", "")).lower() != "tool_use":
        return None
    raw_part = ev.get("part")
    part: dict[str, Any] = raw_part if isinstance(raw_part, dict) else ev
    raw_state = part.get("state")
    state: dict[str, Any] = raw_state if isinstance(raw_state, dict) else {}
    tool_name = str(part.get("tool") or part.get("name") or "opencode_tool")
    status = str(state.get("status") or part.get("status") or "completed")
    raw_input = state.get("input")
    args: dict[str, Any] = raw_input if isinstance(raw_input, dict) else {}
    raw_out = str(state.get("output") or "")
    if len(raw_out) > max_output_chars:
        output = f"{raw_out[:max_output_chars]}… [+{len(raw_out) - max_output_chars} chars]"
    else:
        output = raw_out
    raw_time = state.get("time")
    time_info: dict[str, Any] = raw_time if isinstance(raw_time, dict) else {}
    duration_ms: int | None = None
    start_ts = time_info.get("start")
    end_ts = time_info.get("end")
    if isinstance(start_ts, (int, float)) and isinstance(end_ts, (int, float)):
        duration_ms = max(0, int(end_ts - start_ts))
    return OpenCodeToolEvent(
        tool_name=tool_name,
        status=status,
        arguments=args,
        output=output,
        duration_ms=duration_ms,
    )


def extract_usage(ev: dict[str, Any]) -> tuple[int, int, int, int]:
    """Retorna `(input_tokens, output_tokens, cached_input_tokens, reasoning_tokens)`."""
    raw_part = ev.get("part")
    part: dict[str, Any] = raw_part if isinstance(raw_part, dict) else ev
    raw_tokens = part.get("tokens")
    if not isinstance(raw_tokens, dict):
        return 0, 0, 0, 0
    in_tok = int(raw_tokens.get("input", 0) or 0)
    out_tok = int(raw_tokens.get("output", 0) or 0)
    reasoning_tok = int(raw_tokens.get("reasoning", 0) or 0)
    raw_cache = raw_tokens.get("cache")
    cache: dict[str, Any] = raw_cache if isinstance(raw_cache, dict) else {}
    cached_tok = int(cache.get("read", 0) or 0)
    return in_tok, out_tok, cached_tok, reasoning_tok


@dataclass(slots=True)
class _OpenCodeServeEntry:
    proc: subprocess.Popen[str]
    url: str
    last_used: float


_OPENCODE_SERVERS: dict[tuple[str, str, str], _OpenCodeServeEntry] = {}
_OPENCODE_SERVE_IDLE_TTL_SECONDS = 600.0


def _pick_free_local_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _evict_expired_opencode_servers() -> None:
    now = time.monotonic()
    expired = [
        k
        for k, entry in _OPENCODE_SERVERS.items()
        if (
            entry.proc.poll() is not None
            or (now - entry.last_used) > _OPENCODE_SERVE_IDLE_TTL_SECONDS
        )
    ]
    for k in expired:
        entry = _OPENCODE_SERVERS.pop(k, None)
        if entry is not None:
            _terminate_process_tree(entry.proc)


def close_all_opencode_servers() -> None:
    """Detiene todos los daemons `opencode serve` cacheados."""
    entries = list(_OPENCODE_SERVERS.values())
    _OPENCODE_SERVERS.clear()
    for entry in entries:
        _terminate_process_tree(entry.proc)


def _ensure_opencode_server(
    *,
    binary: str,
    cwd: Path,
    env: dict[str, str],
    config_json: str,
) -> str | None:
    """Inicia o reutiliza un daemon `opencode serve` con TTL de inactividad."""
    _evict_expired_opencode_servers()
    cfg_hash = hashlib.sha256(config_json.encode("utf-8")).hexdigest()[:16]
    key = (binary, str(cwd.resolve()), cfg_hash)
    existing = _OPENCODE_SERVERS.get(key)
    if existing is not None and existing.proc.poll() is None:
        existing.last_used = time.monotonic()
        return existing.url

    port = _pick_free_local_port()
    cmd = [binary, "serve", "--hostname", "127.0.0.1", "--port", str(port)]
    popen_kwargs: dict[str, Any] = {
        "cwd": str(cwd),
        "env": env,
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }
    if os.name != "nt":
        popen_kwargs["start_new_session"] = True
    try:
        proc = subprocess.Popen(cmd, **popen_kwargs)
    except OSError:
        return None

    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return None
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.25):
                url = f"http://127.0.0.1:{port}"
                _OPENCODE_SERVERS[key] = _OpenCodeServeEntry(
                    proc=proc, url=url, last_used=time.monotonic()
                )
                return url
        except OSError:
            time.sleep(0.1)

    _terminate_process_tree(proc)
    return None


class OpenCodeCliAdapter:
    """Ejecuta turnos persistentes de OpenCode CLI con streaming JSONL hacia `DeltaBuffer`."""

    def __init__(
        self,
        binary_path: str | None = None,
        *,
        use_server_daemon: bool = True,
    ) -> None:
        self._binary = binary_path or shutil.which("opencode") or "opencode"
        self._use_server_daemon = use_server_daemon

    async def run_turn(
        self,
        *,
        prompt: str,
        cwd: Path,
        provider_name: str,
        base_url: str,
        api_key: str | None,
        model_id: str,
        external_session_id: str | None = None,
        conversation_id: str | None = None,
        reasoning_effort: str | None = None,
        timeout_seconds: float = 900.0,
        cancel_poll_interval_seconds: float = 0.4,
        should_cancel: Callable[[], Awaitable[bool]] | None = None,
        on_text_delta: Callable[[str], Awaitable[None]] | None = None,
        on_tool_event: Callable[[OpenCodeToolEvent], Awaitable[None]] | None = None,
    ) -> OpenCodeCliResult:
        """Ejecuta `opencode run --format json` (nuevo o `--session <id>`) con streaming."""
        if should_cancel is not None and await should_cancel():
            raise OpenCodeCliCancelledError("Ejecución cancelada antes de iniciar OpenCode CLI.")

        if not shutil.which(self._binary) and not Path(self._binary).exists():
            raise OpenCodeCliError(
                f"No se encontró el binario '{self._binary}'. "
                "Verificá que OpenCode CLI esté instalado en el contenedor worker."
            )

        cwd.mkdir(parents=True, exist_ok=True)
        clean_effort = _normalize_reasoning_effort(reasoning_effort)
        config_json, cli_model = build_opencode_config_content(
            provider_name=provider_name,
            base_url=base_url,
            api_key=api_key,
            model_id=model_id,
            conversation_id=conversation_id,
            reasoning_effort=clean_effort,
        )

        env = dict(os.environ)
        env["OPENCODE_CONFIG_CONTENT"] = config_json
        if api_key:
            env["OPENCODE_API_KEY"] = api_key

        server_url: str | None = None
        if self._use_server_daemon:
            server_url = await asyncio.to_thread(
                _ensure_opencode_server,
                binary=self._binary,
                cwd=cwd,
                env=env,
                config_json=config_json,
            )

        effective_model = f"{cli_model}#{clean_effort}" if clean_effort else cli_model
        cmd = [self._binary, "run"]
        if server_url:
            cmd.extend(["--server", server_url])
        cmd.extend(["--format", "json", "--model", effective_model])
        if external_session_id:
            cmd.extend(["--session", external_session_id])
        cmd.append(prompt)

        started = time.perf_counter()
        ttft_ms: int | None = None
        captured_session_id: str | None = external_session_id
        text_parts: list[str] = []
        fallback_plain_lines: list[str] = []
        cli_errors: list[str] = []
        tool_events: list[OpenCodeToolEvent] = []
        in_tokens = 0
        out_tokens = 0
        cached_tokens = 0
        reasoning_tokens = 0

        loop = asyncio.get_running_loop()
        line_queue: asyncio.Queue[str | None] = asyncio.Queue()
        proc_lock = threading.Lock()
        proc_holder: dict[str, subprocess.Popen[str] | None] = {"proc": None}
        cancel_event = threading.Event()
        timed_out_event = threading.Event()

        def _kill_active_proc() -> None:
            with proc_lock:
                proc = proc_holder["proc"]
            if proc is not None:
                _terminate_process_tree(proc)

        def _spawn_and_stream() -> tuple[int, str]:
            popen_kwargs: dict[str, Any] = {
                "cwd": str(cwd),
                "env": env,
                "stdin": subprocess.DEVNULL,
                "stdout": subprocess.PIPE,
                "stderr": subprocess.PIPE,
                "text": True,
                "encoding": "utf-8",
                "errors": "replace",
                "bufsize": 1,
            }
            if os.name != "nt":
                popen_kwargs["start_new_session"] = True
            proc = subprocess.Popen(cmd, **popen_kwargs)
            with proc_lock:
                proc_holder["proc"] = proc
                if cancel_event.is_set():
                    _terminate_process_tree(proc)
            assert proc.stdout is not None
            assert proc.stderr is not None
            try:
                for line in proc.stdout:
                    if cancel_event.is_set():
                        break
                    loop.call_soon_threadsafe(line_queue.put_nowait, line)
                if cancel_event.is_set():
                    _terminate_process_tree(proc)
                    return -15, "Ejecución cancelada por el usuario"
                stderr_text = proc.stderr.read()
                remaining_timeout = max(1.0, timeout_seconds - (time.perf_counter() - started))
                returncode = proc.wait(timeout=remaining_timeout)
                return returncode, stderr_text
            except subprocess.TimeoutExpired:
                timed_out_event.set()
                _terminate_process_tree(proc)
                return -9, f"OpenCode CLI superó el timeout de {timeout_seconds}s"
            finally:
                with proc_lock:
                    proc_holder["proc"] = None
                loop.call_soon_threadsafe(line_queue.put_nowait, None)

        reader_task = asyncio.create_task(asyncio.to_thread(_spawn_and_stream))
        poll_interval = max(0.05, float(cancel_poll_interval_seconds))
        last_cancel_check = time.perf_counter()

        try:
            while True:
                elapsed = time.perf_counter() - started
                if elapsed >= timeout_seconds:
                    timed_out_event.set()
                    cancel_event.set()
                    await asyncio.to_thread(_kill_active_proc)
                    await reader_task
                    raise OpenCodeCliError(f"OpenCode CLI superó el timeout de {timeout_seconds}s")

                try:
                    raw_line = await asyncio.wait_for(line_queue.get(), timeout=poll_interval)
                except TimeoutError:
                    if should_cancel is not None and await should_cancel():
                        cancel_event.set()
                        await asyncio.to_thread(_kill_active_proc)
                        await reader_task
                        raise OpenCodeCliCancelledError(
                            "Ejecución de OpenCode CLI detenida por el usuario."
                        ) from None
                    last_cancel_check = time.perf_counter()
                    continue

                if raw_line is None:
                    break

                if (
                    should_cancel is not None
                    and (time.perf_counter() - last_cancel_check) >= poll_interval
                ):
                    last_cancel_check = time.perf_counter()
                    if await should_cancel():
                        cancel_event.set()
                        await asyncio.to_thread(_kill_active_proc)
                        await reader_task
                        raise OpenCodeCliCancelledError(
                            "Ejecución de OpenCode CLI detenida por el usuario."
                        )

                ev = parse_opencode_json_event(raw_line)
                if ev is None:
                    clean = raw_line.strip()
                    if clean:
                        fallback_plain_lines.append(clean)
                    continue

                sid = extract_session_id(ev)
                if sid:
                    captured_session_id = sid

                ev_type = str(ev.get("type", "")).lower()
                if ev_type == "error":
                    err_obj = ev.get("error")
                    if isinstance(err_obj, dict):
                        raw_data = err_obj.get("data")
                        data_obj: dict[str, Any] = raw_data if isinstance(raw_data, dict) else {}
                        msg = (
                            data_obj.get("message")
                            or err_obj.get("message")
                            or err_obj.get("name")
                        )
                        if msg:
                            cli_errors.append(str(msg))
                    elif isinstance(err_obj, str):
                        cli_errors.append(err_obj)

                delta = extract_text_delta(ev)
                if delta:
                    if ttft_ms is None:
                        ttft_ms = max(1, int((time.perf_counter() - started) * 1000))
                    # Eventos `type == "text"` corresponden a partes completas entre pasos;
                    # agregamos separación limpia para no pegar párrafos entre tool calls.
                    if (
                        ev_type == "text"
                        and text_parts
                        and not text_parts[-1].endswith(("\n", " "))
                        and not delta.startswith(("\n", " "))
                    ):
                        chunk_to_emit = f"\n\n{delta}"
                    else:
                        chunk_to_emit = delta
                    text_parts.append(chunk_to_emit)
                    if on_text_delta is not None:
                        await on_text_delta(chunk_to_emit)

                tool_ev = extract_tool_event(ev)
                if tool_ev is not None:
                    tool_events.append(tool_ev)
                    if on_tool_event is not None:
                        await on_tool_event(tool_ev)

                ev_in, ev_out, ev_cached, ev_reason = extract_usage(ev)
                in_tokens += ev_in
                out_tokens += ev_out
                cached_tokens += ev_cached
                reasoning_tokens += ev_reason
        except asyncio.CancelledError:
            cancel_event.set()
            await asyncio.to_thread(_kill_active_proc)
            await asyncio.gather(reader_task, return_exceptions=True)
            raise

        returncode, stderr_text = await reader_task
        if timed_out_event.is_set():
            raise OpenCodeCliError(f"OpenCode CLI superó el timeout de {timeout_seconds}s")

        if should_cancel is not None and await should_cancel():
            raise OpenCodeCliCancelledError("Ejecución de OpenCode CLI detenida por el usuario.")

        structured_content = "".join(text_parts).strip()
        final_content = structured_content or "\n".join(fallback_plain_lines).strip()

        if returncode != 0 and not structured_content:
            err_detail = (
                "; ".join(cli_errors).strip()[:500]
                or (stderr_text or "").strip()[:500]
                or "\n".join(fallback_plain_lines).strip()[:500]
                or f"exit code {returncode}"
            )
            raise OpenCodeCliError(f"OpenCode CLI falló: {err_detail}")

        return OpenCodeCliResult(
            content=final_content,
            external_session_id=captured_session_id,
            input_tokens=in_tokens,
            output_tokens=out_tokens,
            cached_input_tokens=cached_tokens,
            reasoning_tokens=reasoning_tokens,
            ttft_ms=ttft_ms,
            tool_events=tool_events,
            model_id=model_id,
        )
