"""Puente opcional para LiveKit Agents 1.0+ conectado a la API de Multi-Bot ADE.

Instalación opcional cuando se habilita un servidor LiveKit real:
    uv add "livekit-agents[openai,silero,deepgram]>=1.0.0"

Este módulo mantiene la lógica de orquestación, permisos y AgentRuns dentro del backend
central enviando transcripciones STT a `/api/v1/projects/{id}/voice/sessions/{sid}/utterance`.
"""

from __future__ import annotations

import os

import httpx


async def forward_transcript_to_ade(
    *,
    api_base_url: str,
    session_cookie: str,
    project_id: str,
    voice_session_id: str,
    transcript: str,
    interrupt_active: bool = True,
) -> dict:
    """Reenvía una transcripción de sala LiveKit al Orchestrator determinista del backend."""
    url = (
        f"{api_base_url.rstrip('/')}/api/v1/projects/{project_id}"
        f"/voice/sessions/{voice_session_id}/utterance"
    )
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            url,
            cookies={"mb_ade_session": session_cookie},
            json={"transcript": transcript, "interrupt_active": interrupt_active},
        )
        resp.raise_for_status()
        return resp.json()


def get_livekit_runtime_config() -> dict[str, str]:
    return {
        "livekit_url": os.getenv("ADE_LIVEKIT_URL", "ws://localhost:7880"),
        "api_url": os.getenv("ADE_INTERNAL_API_URL", "http://api:8000"),
    }
