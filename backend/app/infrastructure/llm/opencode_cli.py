from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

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
) -> tuple[str, str]:
    """Construye `OPENCODE_CONFIG_CONTENT` inline y devuelve `(config_json, cli_model_ref)`.

    Permite reutilizar cualquier proveedor OpenCode Go o OpenAI-compatible ya configurado en ADE
    sin escribir archivos de configuración permanentes en disco.
    """
    clean_url = (base_url or "").strip()
    clean_model = (model_id or "default").strip()
    headers: dict[str, str] = {}
    if conversation_id:
        headers["x-opencode-session"] = f"ade-{conversation_id}"

    # Si el usuario ya pasó `provider/model` y no hay base_url custom, respetarlo directo
    if "/" in clean_model and not clean_url:
        cfg: dict[str, Any] = {
            "agent": {"title": {"disable": True}},
            "permission": {"*": "allow"},
        }
        if api_key:
            prov_key = clean_model.split("/", 1)[0]
            cfg["provider"] = {prov_key: {"options": {"apiKey": api_key}}}
        return json.dumps(cfg, ensure_ascii=False), clean_model

    provider_options: dict[str, Any] = {}
    if clean_url:
        provider_options["baseURL"] = clean_url
    if api_key:
        provider_options["apiKey"] = api_key
    if headers:
        provider_options["headers"] = headers

    config: dict[str, Any] = {
        "agent": {"title": {"disable": True}},
        "permission": {"*": "allow"},
        "provider": {
            "ade": {
                "npm": "@ai-sdk/openai-compatible",
                "name": provider_name or "ADE Provider",
                "options": provider_options,
                "models": {
                    clean_model: {"name": clean_model},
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
    part = ev.get("part") if isinstance(ev.get("part"), dict) else {}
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
    part = ev.get("part") if isinstance(ev.get("part"), dict) else ev
    state = part.get("state") if isinstance(part.get("state"), dict) else {}
    tool_name = str(part.get("tool") or part.get("name") or "opencode_tool")
    status = str(state.get("status") or part.get("status") or "completed")
    args = state.get("input") if isinstance(state.get("input"), dict) else {}
    raw_out = str(state.get("output") or "")
    if len(raw_out) > max_output_chars:
        output = f"{raw_out[:max_output_chars]}… [+{len(raw_out) - max_output_chars} chars]"
    else:
        output = raw_out
    time_info = state.get("time") if isinstance(state.get("time"), dict) else {}
    duration_ms: int | None = None
    if isinstance(time_info.get("start"), (int, float)) and isinstance(
        time_info.get("end"), (int, float)
    ):
        duration_ms = max(0, int(time_info["end"] - time_info["start"]))
    return OpenCodeToolEvent(
        tool_name=tool_name,
        status=status,
        arguments=args,
        output=output,
        duration_ms=duration_ms,
    )


def extract_usage(ev: dict[str, Any]) -> tuple[int, int, int, int]:
    """Retorna `(input_tokens, output_tokens, cached_input_tokens, reasoning_tokens)`."""
    part = ev.get("part") if isinstance(ev.get("part"), dict) else ev
    tokens = part.get("tokens") if isinstance(part.get("tokens"), dict) else None
    if not tokens:
        return 0, 0, 0, 0
    in_tok = int(tokens.get("input", 0) or 0)
    out_tok = int(tokens.get("output", 0) or 0)
    reasoning_tok = int(tokens.get("reasoning", 0) or 0)
    cache = tokens.get("cache") if isinstance(tokens.get("cache"), dict) else {}
    cached_tok = int(cache.get("read", 0) or 0)
    return in_tok, out_tok, cached_tok, reasoning_tok


class OpenCodeCliAdapter:
    """Ejecuta turnos persistentes de OpenCode CLI con streaming JSONL hacia `DeltaBuffer`."""

    def __init__(self, binary_path: str | None = None) -> None:
        self._binary = binary_path or shutil.which("opencode") or "opencode"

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
        timeout_seconds: float = 240.0,
        on_text_delta: Callable[[str], Awaitable[None]] | None = None,
    ) -> OpenCodeCliResult:
        """Ejecuta `opencode run --format json` (nuevo o `--session <id>`) con streaming."""
        if not shutil.which(self._binary) and not Path(self._binary).exists():
            raise OpenCodeCliError(
                f"No se encontró el binario '{self._binary}'. "
                "Verificá que OpenCode CLI esté instalado en el contenedor worker."
            )

        cwd.mkdir(parents=True, exist_ok=True)
        config_json, cli_model = build_opencode_config_content(
            provider_name=provider_name,
            base_url=base_url,
            api_key=api_key,
            model_id=model_id,
            conversation_id=conversation_id,
        )

        cmd = [self._binary, "run", "--format", "json", "--model", cli_model]
        if external_session_id:
            cmd.extend(["--session", external_session_id])
        cmd.append(prompt)

        env = dict(os.environ)
        env["OPENCODE_CONFIG_CONTENT"] = config_json
        if api_key:
            env["OPENCODE_API_KEY"] = api_key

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

        def _spawn_and_stream() -> tuple[int, str]:
            proc = subprocess.Popen(
                cmd,
                cwd=str(cwd),
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
            )
            assert proc.stdout is not None
            assert proc.stderr is not None
            try:
                for line in proc.stdout:
                    loop.call_soon_threadsafe(line_queue.put_nowait, line)
                stderr_text = proc.stderr.read()
                returncode = proc.wait(timeout=timeout_seconds)
                return returncode, stderr_text
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
                return -9, f"OpenCode CLI superó el timeout de {timeout_seconds}s"
            finally:
                loop.call_soon_threadsafe(line_queue.put_nowait, None)

        reader_task = asyncio.create_task(asyncio.to_thread(_spawn_and_stream))

        while True:
            raw_line = await line_queue.get()
            if raw_line is None:
                break
            ev = parse_opencode_json_event(raw_line)
            if ev is None:
                clean = raw_line.strip()
                if clean:
                    fallback_plain_lines.append(clean)
                continue

            sid = extract_session_id(ev)
            if sid:
                captured_session_id = sid

            if str(ev.get("type", "")).lower() == "error":
                err_obj = ev.get("error")
                if isinstance(err_obj, dict):
                    data_obj = err_obj.get("data") if isinstance(err_obj.get("data"), dict) else {}
                    msg = data_obj.get("message") or err_obj.get("message") or err_obj.get("name")
                    if msg:
                        cli_errors.append(str(msg))
                elif isinstance(err_obj, str):
                    cli_errors.append(err_obj)

            delta = extract_text_delta(ev)
            if delta:
                if ttft_ms is None:
                    ttft_ms = max(1, int((time.perf_counter() - started) * 1000))
                text_parts.append(delta)
                if on_text_delta is not None:
                    await on_text_delta(delta)

            tool_ev = extract_tool_event(ev)
            if tool_ev is not None:
                tool_events.append(tool_ev)

            ev_in, ev_out, ev_cached, ev_reason = extract_usage(ev)
            in_tokens += ev_in
            out_tokens += ev_out
            cached_tokens += ev_cached
            reasoning_tokens += ev_reason

        returncode, stderr_text = await reader_task
        final_content = "".join(text_parts).strip() or "\n".join(fallback_plain_lines).strip()

        if returncode != 0 and not final_content:
            err_detail = (
                "; ".join(cli_errors).strip()[:500]
                or (stderr_text or "").strip()[:500]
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
