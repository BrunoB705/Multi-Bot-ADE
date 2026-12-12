from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import threading
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from app.infrastructure.llm.opencode_cli import (
    OpenCodeCliCancelledError,
    OpenCodeCliError,
    OpenCodeCliResult,
    OpenCodeToolEvent,
    _terminate_process_tree,
)


def find_claude_code_binary(explicit_path: str | None = None) -> str | None:
    """Localiza el ejecutable de Claude Code CLI (`claude`)."""
    if explicit_path and Path(explicit_path).exists():
        return str(Path(explicit_path))
    return shutil.which("claude")


def parse_claude_stream_line(raw_line: str) -> dict[str, Any] | None:
    """Parsea una línea JSONL de `claude -p ... --output-format stream-json`."""
    line = (raw_line or "").strip()
    if not line or not line.startswith("{"):
        return None
    try:
        parsed = json.loads(line)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


class ClaudeCodeCliAdapter:
    """Adaptador CLI para Claude Code (`claude -p --output-format stream-json --verbose`)."""

    def __init__(self, *, binary_path: str | None = None) -> None:
        self._explicit_binary = binary_path

    async def run_turn(
        self,
        *,
        prompt: str,
        cwd: Path,
        provider_name: str = "",
        base_url: str = "",
        api_key: str | None = None,
        model_id: str = "default",
        external_session_id: str | None = None,
        conversation_id: str | None = None,
        reasoning_effort: str | None = None,
        timeout_seconds: float = 600.0,
        cancel_poll_interval_seconds: float = 0.25,
        should_cancel: Callable[[], Awaitable[bool]] | None = None,
        on_text_delta: Callable[[str], Awaitable[None]] | None = None,
        on_tool_event: Callable[[OpenCodeToolEvent], Awaitable[None]] | None = None,
        permission_mode: str = "acceptEdits",
    ) -> OpenCodeCliResult:
        del provider_name, base_url, conversation_id, reasoning_effort
        binary = find_claude_code_binary(self._explicit_binary)
        if not binary:
            raise OpenCodeCliError(
                "No se encontró el binario de Claude Code CLI (`claude`). "
                "Instalalo con `npm install -g @anthropic-ai/claude-code` o iniciá sesión."
            )

        cmd = [
            binary,
            "-p",
            prompt,
            "--output-format",
            "stream-json",
            "--verbose",
            "--permission-mode",
            permission_mode or "acceptEdits",
        ]
        clean_model = (model_id or "").strip()
        if clean_model and clean_model.lower() != "default":
            cmd.extend(["--model", clean_model])
        if external_session_id:
            cmd.extend(["--resume", external_session_id])

        env = os.environ.copy()
        if api_key:
            env["ANTHROPIC_API_KEY"] = api_key
        env["PYTHONUTF8"] = "1"

        started = time.perf_counter()
        ttft_ms: int | None = None
        captured_session_id: str | None = external_session_id
        text_parts: list[str] = []
        result_fallback = ""
        cli_errors: list[str] = []
        tool_events: list[OpenCodeToolEvent] = []
        in_tokens = 0
        out_tokens = 0
        cached_tokens = 0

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
                remaining = max(1.0, timeout_seconds - (time.perf_counter() - started))
                return proc.wait(timeout=remaining), stderr_text
            except subprocess.TimeoutExpired:
                timed_out_event.set()
                _terminate_process_tree(proc)
                return -9, f"Claude Code CLI superó el timeout de {timeout_seconds}s"
            finally:
                with proc_lock:
                    proc_holder["proc"] = None
                loop.call_soon_threadsafe(line_queue.put_nowait, None)

        reader_task = asyncio.create_task(asyncio.to_thread(_spawn_and_stream))
        poll_interval = max(0.05, float(cancel_poll_interval_seconds))
        last_cancel_check = time.perf_counter()

        try:
            while True:
                if (time.perf_counter() - started) >= timeout_seconds:
                    timed_out_event.set()
                    cancel_event.set()
                    await asyncio.to_thread(_kill_active_proc)
                    await reader_task
                    raise OpenCodeCliError(
                        f"Claude Code CLI superó el timeout de {timeout_seconds}s"
                    )
                try:
                    raw_line = await asyncio.wait_for(line_queue.get(), timeout=poll_interval)
                except TimeoutError:
                    if should_cancel is not None and await should_cancel():
                        cancel_event.set()
                        await asyncio.to_thread(_kill_active_proc)
                        await reader_task
                        raise OpenCodeCliCancelledError(
                            "Ejecución de Claude Code CLI detenida por el usuario."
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
                            "Ejecución de Claude Code CLI detenida por el usuario."
                        )

                ev = parse_claude_stream_line(raw_line)
                if ev is None:
                    continue

                sid = ev.get("session_id")
                if isinstance(sid, str) and sid.strip():
                    captured_session_id = sid.strip()

                ev_type = str(ev.get("type") or "").lower()
                if ev_type == "content_block_delta":
                    delta = ev.get("delta") or {}
                    if isinstance(delta, dict) and delta.get("type") == "text_delta":
                        chunk = str(delta.get("text") or "")
                        if chunk:
                            if ttft_ms is None:
                                ttft_ms = int((time.perf_counter() - started) * 1000)
                            text_parts.append(chunk)
                            if on_text_delta is not None:
                                await on_text_delta(chunk)
                elif ev_type == "assistant":
                    msg_obj = ev.get("message") or {}
                    content_blocks = (
                        msg_obj.get("content") if isinstance(msg_obj, dict) else None
                    ) or []
                    for blk in content_blocks:
                        if not isinstance(blk, dict):
                            continue
                        btype = str(blk.get("type") or "")
                        if btype == "text":
                            txt = str(blk.get("text") or "")
                            if txt:
                                if ttft_ms is None:
                                    ttft_ms = int((time.perf_counter() - started) * 1000)
                                text_parts.append(txt)
                                if on_text_delta is not None:
                                    await on_text_delta(txt)
                        elif btype == "tool_use":
                            raw_input = blk.get("input")
                            tool_args: dict[str, Any] = (
                                dict(raw_input) if isinstance(raw_input, dict) else {}
                            )
                            tev = OpenCodeToolEvent(
                                tool_name=str(blk.get("name") or "tool"),
                                status="completed",
                                arguments=tool_args,
                            )
                            tool_events.append(tev)
                            if on_tool_event is not None:
                                await on_tool_event(tev)
                elif ev_type == "result":
                    if ev.get("is_error"):
                        cli_errors.append(str(ev.get("result") or "Error en Claude Code CLI"))
                    elif isinstance(ev.get("result"), str):
                        result_fallback = str(ev["result"])
                    usage = ev.get("usage")
                    if isinstance(usage, dict):
                        in_tokens += int(usage.get("input_tokens") or 0)
                        out_tokens += int(usage.get("output_tokens") or 0)
                        cached_tokens += int(usage.get("cache_read_input_tokens") or 0)
                elif ev_type == "error":
                    err_obj = ev.get("error")
                    cli_errors.append(
                        str(err_obj.get("message") if isinstance(err_obj, dict) else err_obj)
                    )
        finally:
            if not reader_task.done():
                cancel_event.set()
                await asyncio.to_thread(_kill_active_proc)
                await asyncio.gather(reader_task, return_exceptions=True)

        returncode, stderr_text = await reader_task
        if timed_out_event.is_set():
            raise OpenCodeCliError(f"Claude Code CLI superó el timeout de {timeout_seconds}s")
        if returncode != 0:
            err_detail = (
                "; ".join(cli_errors) or (stderr_text or "").strip() or f"exit {returncode}"
            )
            raise OpenCodeCliError(f"Claude Code CLI falló: {err_detail[:600]}")

        final_content = "".join(text_parts).strip() or result_fallback.strip()
        return OpenCodeCliResult(
            content=final_content,
            external_session_id=captured_session_id,
            input_tokens=in_tokens,
            output_tokens=out_tokens,
            cached_input_tokens=cached_tokens,
            ttft_ms=ttft_ms,
            tool_events=tool_events,
            model_id=clean_model or "default",
        )
