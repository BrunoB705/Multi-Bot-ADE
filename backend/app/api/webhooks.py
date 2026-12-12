from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_app_settings, get_db_session
from app.core.config import Settings
from app.domain.enums import WorkflowRunStatus
from app.infrastructure.db.base import utcnow
from app.infrastructure.db.models import Workflow
from app.runtime.workflow_engine import enqueue_workflow_run

router = APIRouter(prefix="/api/v1/webhooks", tags=["webhooks"])


class WorkflowWebhookTriggerOut(BaseModel):
    workflow_run_id: str
    workflow_id: str
    status: str


def _extract_webhook_token(request: Request) -> str:
    auth_header = request.headers.get("authorization", "").strip()
    if auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()
    return request.headers.get("x-ade-webhook-token", "").strip()


@router.post(
    "/workflows/{workflow_id}",
    response_model=WorkflowWebhookTriggerOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def trigger_workflow_by_webhook(
    workflow_id: str,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> WorkflowWebhookTriggerOut:
    wf = await session.get(Workflow, workflow_id)
    if wf is None or not wf.webhook_enabled or not wf.webhook_token_hash:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Webhook de flujo no encontrado o deshabilitado.",
        )

    raw_token = _extract_webhook_token(request)
    if not raw_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token de webhook faltante.",
        )

    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    if not hmac.compare_digest(token_hash, wf.webhook_token_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token de webhook inválido.",
        )

    raw_body = await request.body()
    if len(raw_body) > settings.webhook_max_payload_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=(
                f"El payload excede el límite permitido de "
                f"{settings.webhook_max_payload_bytes} bytes."
            ),
        )

    body_text = ""
    if raw_body:
        decoded = raw_body.decode("utf-8", errors="replace").strip()
        if decoded:
            try:
                parsed: Any = json.loads(decoded)
                body_text = (
                    parsed
                    if isinstance(parsed, str)
                    else json.dumps(parsed, ensure_ascii=False, indent=2)
                )
            except json.JSONDecodeError:
                body_text = decoded

    wf_run = await enqueue_workflow_run(
        session,
        wf,
        trigger_mode="webhook",
        initial_input=body_text,
    )
    wf.last_status = WorkflowRunStatus.QUEUED.value
    wf.last_run_at = utcnow()
    await session.commit()
    return WorkflowWebhookTriggerOut(
        workflow_run_id=wf_run.id,
        workflow_id=wf.id,
        status=wf_run.status,
    )
