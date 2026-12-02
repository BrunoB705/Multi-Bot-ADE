from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import os
from pathlib import Path
import uuid

import httpx

_COLLECTOR_URL = os.environ.get("OPENCODE_OBSERVABILITY_URL", "http://127.0.0.1:5080").rstrip("/")
_PROTOCOL_VERSION = 1
_cached_key: str | None = None
_key_loaded = False
_client: httpx.AsyncClient | None = None
_pending_tasks: set[asyncio.Task[None]] = set()


def _resolve_api_key() -> str | None:
    global _cached_key, _key_loaded
    if _key_loaded:
        return _cached_key
    _key_loaded = True
    env_key = (os.environ.get("OPENCODE_OBSERVABILITY_KEY") or os.environ.get("TELEMETRY_API_KEY") or "").strip()
    if env_key:
        _cached_key = env_key
        return _cached_key
    local_app_data = os.environ.get("LOCALAPPDATA")
    if not local_app_data:
        return None
    key_path = Path(local_app_data) / "AgentObservabilityPlatform" / "telemetry.key"
    try:
        raw = key_path.read_text(encoding="utf-8").strip()
        _cached_key = raw or None
    except OSError:
        _cached_key = None
    return _cached_key


def _get_client() -> httpx.AsyncClient:
    global _client
    if _client is None or _client.is_closed:
        _client = httpx.AsyncClient(timeout=1.0)
    return _client


async def _post_event(payload: dict[str, object], api_key: str) -> None:
    try:
        await _get_client().post(
            f"{_COLLECTOR_URL}/api/v1/telemetry/events",
            headers={
                "content-type": "application/json",
                "x-telemetry-key": api_key,
                "x-telemetry-protocol": str(_PROTOCOL_VERSION),
            },
            json=payload,
        )
    except Exception:
        # La telemetría nunca debe bloquear ni romper la ejecución de tools.
        return


def emit_tool_completed(
    *,
    session_id: str,
    tool_name: str,
    status: str = "ok",
    duration_ms: int | None = None,
    project: str = "multi-bot-ade",
    agent: str | None = None,
) -> None:
    """Emite un evento `tool.completed` liviano hacia AgentScope sin bloquear."""
    api_key = _resolve_api_key()
    if not api_key or not session_id or not tool_name:
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return

    payload: dict[str, object] = {
        "eventId": f"tool:{uuid.uuid4()}",
        "source": "multi-bot-ade",
        "sessionId": session_id,
        "project": project,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "type": "tool.completed",
        "name": tool_name[:160],
        "status": "error" if status in ("error", "failed") else "ok",
        "protocolVersion": _PROTOCOL_VERSION,
    }
    if duration_ms is not None and duration_ms >= 0:
        payload["durationMs"] = int(duration_ms)
    if agent:
        payload["agent"] = agent[:80]

    task = loop.create_task(_post_event(payload, api_key))
    _pending_tasks.add(task)
    task.add_done_callback(_pending_tasks.discard)
