from __future__ import annotations

import copy
import hashlib
import secrets
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db_session
from app.api.projects import get_owned_project
from app.domain.enums import WorkflowRunStatus
from app.infrastructure.db.base import utcnow
from app.infrastructure.db.models import (
    AgentProfile,
    Conversation,
    ProviderConnection,
    User,
    Workflow,
    WorkflowNodeRun,
    WorkflowRun,
)
from app.runtime.workflow_engine import (
    build_template_graph,
    compute_workflow_next_run_at,
    enqueue_workflow_run,
    get_workflow_template,
    list_workflow_templates,
    resolve_workflow_approval,
    validate_workflow_graph,
)

router = APIRouter(prefix="/api/v1/projects/{project_id}/workflows", tags=["workflows"])


class WorkflowTemplateOut(BaseModel):
    key: str
    name: str
    description: str
    preview: dict[str, Any]
    graph: dict[str, Any]


class WorkflowCreate(BaseModel):
    name: str | None = Field(default=None, max_length=160)
    description: str | None = Field(default=None, max_length=2000)
    template_key: str | None = Field(default=None, max_length=64)
    is_enabled: bool = False
    graph_json: dict[str, Any] | None = None


class WorkflowUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=2000)
    is_enabled: bool | None = None
    graph_json: dict[str, Any] | None = None


class WorkflowNodeRunOut(BaseModel):
    id: str
    workflow_run_id: str
    node_id: str
    node_type: str
    status: str
    agent_run_id: str | None
    approval_id: str | None
    input_text: str | None
    output_text: str | None
    metadata_json: dict[str, Any]
    error_message: str | None
    started_at: datetime | None
    finished_at: datetime | None


class WorkflowRunOut(BaseModel):
    id: str
    workflow_id: str
    project_id: str
    status: str
    trigger_mode: str
    target_node_id: str | None
    context_json: dict[str, Any]
    error_message: str | None
    started_at: datetime
    finished_at: datetime | None
    node_runs: list[WorkflowNodeRunOut] = Field(default_factory=list)


class WorkflowOut(BaseModel):
    id: str
    project_id: str
    name: str
    description: str
    template_key: str | None
    is_enabled: bool
    graph_json: dict[str, Any]
    next_run_at: datetime | None
    last_run_at: datetime | None
    last_status: str | None
    webhook_enabled: bool = False
    has_webhook_token: bool = False
    created_at: datetime
    updated_at: datetime
    latest_run: WorkflowRunOut | None = None


class WorkflowWebhookTokenOut(BaseModel):
    workflow_id: str
    webhook_enabled: bool
    webhook_url: str
    token: str


class WorkflowRunTriggerRequest(BaseModel):
    trigger_mode: Literal["manual", "from_node", "single_node"] = "manual"
    target_node_id: str | None = Field(default=None, max_length=120)
    initial_input: str | None = Field(default=None, max_length=20000)


class WorkflowApprovalDecisionRequest(BaseModel):
    approved: bool
    note: str | None = Field(default=None, max_length=1000)


class WorkflowPortablePayload(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    description: str = Field(default="", max_length=2000)
    graph_json: dict[str, Any]


class WorkflowExportOut(BaseModel):
    schema_version: int = 1
    exported_at: datetime
    workflow: WorkflowPortablePayload


class WorkflowImportRequest(BaseModel):
    schema_version: int | None = None
    workflow: WorkflowPortablePayload | None = None
    name: str | None = Field(default=None, max_length=160)
    description: str | None = Field(default=None, max_length=2000)
    graph_json: dict[str, Any] | None = None


async def _serialize_workflow_run(
    session: AsyncSession,
    wf_run: WorkflowRun,
    *,
    include_nodes: bool = True,
) -> WorkflowRunOut:
    node_runs: list[WorkflowNodeRunOut] = []
    if include_nodes:
        rows = (
            (
                await session.execute(
                    select(WorkflowNodeRun)
                    .where(WorkflowNodeRun.workflow_run_id == wf_run.id)
                    .order_by(WorkflowNodeRun.started_at.asc(), WorkflowNodeRun.created_at.asc())
                )
            )
            .scalars()
            .all()
        )
        node_runs = [WorkflowNodeRunOut.model_validate(r, from_attributes=True) for r in rows]
    out = WorkflowRunOut.model_validate(wf_run, from_attributes=True)
    return out.model_copy(update={"node_runs": node_runs})


async def _serialize_workflow(
    session: AsyncSession,
    wf: Workflow,
    *,
    latest_run: WorkflowRun | None = None,
) -> WorkflowOut:
    if latest_run is None:
        latest_run = (
            await session.execute(
                select(WorkflowRun)
                .where(WorkflowRun.workflow_id == wf.id)
                .order_by(WorkflowRun.started_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
    latest_out = (
        await _serialize_workflow_run(session, latest_run, include_nodes=True)
        if latest_run is not None
        else None
    )
    out = WorkflowOut.model_validate(wf, from_attributes=True)
    return out.model_copy(
        update={
            "has_webhook_token": bool(wf.webhook_token_hash),
            "latest_run": latest_out,
        }
    )


@router.get("/templates", response_model=list[WorkflowTemplateOut])
async def get_workflow_templates(
    project_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> list[WorkflowTemplateOut]:
    await get_owned_project(project_id, current_user, session)
    return [WorkflowTemplateOut.model_validate(t) for t in list_workflow_templates()]


@router.get("", response_model=list[WorkflowOut])
async def list_workflows(
    project_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> list[WorkflowOut]:
    await get_owned_project(project_id, current_user, session)
    rows = (
        (
            await session.execute(
                select(Workflow)
                .where(Workflow.project_id == project_id)
                .order_by(Workflow.updated_at.desc(), Workflow.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    return [await _serialize_workflow(session, wf) for wf in rows]


@router.post("", response_model=WorkflowOut, status_code=status.HTTP_201_CREATED)
async def create_workflow(
    project_id: str,
    payload: WorkflowCreate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> WorkflowOut:
    await get_owned_project(project_id, current_user, session)
    tpl = get_workflow_template(payload.template_key) if payload.template_key else None

    if payload.graph_json is not None:
        graph_json = payload.graph_json
    elif tpl is not None:
        default_agent = (
            await session.execute(
                select(AgentProfile)
                .where(AgentProfile.project_id == project_id)
                .order_by(AgentProfile.is_enabled.desc(), AgentProfile.created_at.asc())
                .limit(1)
            )
        ).scalar_one_or_none()
        default_conv = (
            await session.execute(
                select(Conversation)
                .where(Conversation.project_id == project_id)
                .order_by(Conversation.updated_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        graph_json = build_template_graph(
            tpl["key"],
            default_agent_id=default_agent.id if default_agent else None,
            default_conversation_id=default_conv.id if default_conv else None,
        )
    else:
        graph_json = {"nodes": [], "edges": []}

    raw_name = (payload.name or "").strip()
    name = raw_name or (tpl["name"] if tpl else "Nuevo flujo de trabajo")
    description = (
        payload.description.strip()
        if payload.description is not None
        else (tpl["description"] if tpl else "")
    )
    next_run_at = compute_workflow_next_run_at(graph_json) if payload.is_enabled else None

    wf = Workflow(
        project_id=project_id,
        name=name,
        description=description,
        template_key=tpl["key"] if tpl else payload.template_key,
        is_enabled=payload.is_enabled,
        graph_json=graph_json,
        next_run_at=next_run_at,
    )
    session.add(wf)
    await session.commit()
    await session.refresh(wf)
    return await _serialize_workflow(session, wf)


@router.post("/import", response_model=WorkflowOut, status_code=status.HTTP_201_CREATED)
async def import_workflow(
    project_id: str,
    payload: WorkflowImportRequest,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> WorkflowOut:
    await get_owned_project(project_id, current_user, session)
    src = payload.workflow
    raw_name = (src.name if src is not None else payload.name) or "Flujo importado"
    raw_desc = (src.description if src is not None else payload.description) or ""
    raw_graph = src.graph_json if src is not None else payload.graph_json
    if raw_graph is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="El JSON importado debe incluir `graph_json` o `workflow.graph_json`.",
        )

    try:
        validate_workflow_graph(raw_graph)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    graph = copy.deepcopy(raw_graph)
    project_agents = (
        (
            await session.execute(
                select(AgentProfile).where(AgentProfile.project_id == project_id)
            )
        )
        .scalars()
        .all()
    )
    agents_by_id = {ag.id: ag for ag in project_agents}
    agents_by_slug = {ag.slug.lower(): ag for ag in project_agents}

    valid_provider_ids = set(
        (
            await session.execute(
                select(ProviderConnection.id).where(
                    or_(
                        ProviderConnection.project_id == project_id,
                        ProviderConnection.project_id.is_(None),
                    )
                )
            )
        )
        .scalars()
        .all()
    )
    valid_conv_ids = set(
        (
            await session.execute(
                select(Conversation.id).where(Conversation.project_id == project_id)
            )
        )
        .scalars()
        .all()
    )

    for node in graph.get("nodes", []):
        if not isinstance(node, dict):
            continue
        ntype = str(node.get("type") or "")
        data = node.get("data")
        if not isinstance(data, dict):
            continue
        if ntype == "agent":
            aid = str(data.get("agentId") or "").strip()
            hint_slug = str(data.pop("_agentSlug", "") or "").strip().lower()
            data.pop("_agentName", None)
            if aid not in agents_by_id:
                remapped = agents_by_slug.get(hint_slug) if hint_slug else None
                data["agentId"] = remapped.id if remapped is not None else ""
            pid = str(data.get("providerConnectionId") or "").strip()
            if pid and pid not in valid_provider_ids:
                data["providerConnectionId"] = ""
        elif ntype == "output":
            cid = str(data.get("conversationId") or "").strip()
            if cid and cid not in valid_conv_ids:
                data["conversationId"] = ""

    wf = Workflow(
        project_id=project_id,
        name=raw_name.strip()[:160] or "Flujo importado",
        description=raw_desc.strip()[:2000],
        template_key=None,
        is_enabled=False,
        graph_json=graph,
        next_run_at=None,
    )
    session.add(wf)
    await session.commit()
    await session.refresh(wf)
    return await _serialize_workflow(session, wf)


@router.get("/{workflow_id}/export", response_model=WorkflowExportOut)
async def export_workflow(
    project_id: str,
    workflow_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> WorkflowExportOut:
    await get_owned_project(project_id, current_user, session)
    wf = await session.get(Workflow, workflow_id)
    if wf is None or wf.project_id != project_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Flujo de trabajo no encontrado"
        )

    portable_graph = copy.deepcopy(wf.graph_json or {"nodes": [], "edges": []})
    project_agents = (
        (
            await session.execute(
                select(AgentProfile).where(AgentProfile.project_id == project_id)
            )
        )
        .scalars()
        .all()
    )
    agents_by_id = {ag.id: ag for ag in project_agents}

    for node in portable_graph.get("nodes", []):
        if not isinstance(node, dict):
            continue
        if str(node.get("type") or "") == "agent" and isinstance(node.get("data"), dict):
            aid = str(node["data"].get("agentId") or "").strip()
            ag = agents_by_id.get(aid)
            if ag is not None:
                node["data"]["_agentSlug"] = ag.slug
                node["data"]["_agentName"] = ag.name

    return WorkflowExportOut(
        schema_version=1,
        exported_at=utcnow(),
        workflow=WorkflowPortablePayload(
            name=wf.name,
            description=wf.description,
            graph_json=portable_graph,
        ),
    )


@router.get("/{workflow_id}", response_model=WorkflowOut)
async def get_workflow_detail(
    project_id: str,
    workflow_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> WorkflowOut:
    await get_owned_project(project_id, current_user, session)
    wf = await session.get(Workflow, workflow_id)
    if wf is None or wf.project_id != project_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Flujo de trabajo no encontrado"
        )
    return await _serialize_workflow(session, wf)


@router.patch("/{workflow_id}", response_model=WorkflowOut)
async def update_workflow(
    project_id: str,
    workflow_id: str,
    payload: WorkflowUpdate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> WorkflowOut:
    await get_owned_project(project_id, current_user, session)
    wf = await session.get(Workflow, workflow_id)
    if wf is None or wf.project_id != project_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Flujo de trabajo no encontrado"
        )
    if payload.name is not None:
        wf.name = payload.name.strip()
    if payload.description is not None:
        wf.description = payload.description.strip()
    if payload.graph_json is not None:
        wf.graph_json = payload.graph_json
    if payload.is_enabled is not None:
        wf.is_enabled = payload.is_enabled

    wf.next_run_at = compute_workflow_next_run_at(wf.graph_json) if wf.is_enabled else None
    await session.commit()
    await session.refresh(wf)
    return await _serialize_workflow(session, wf)


@router.delete("/{workflow_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_workflow(
    project_id: str,
    workflow_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> None:
    await get_owned_project(project_id, current_user, session)
    wf = await session.get(Workflow, workflow_id)
    if wf is None or wf.project_id != project_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Flujo de trabajo no encontrado"
        )
    await session.delete(wf)
    await session.commit()


@router.post(
    "/{workflow_id}/run",
    response_model=WorkflowRunOut,
    status_code=status.HTTP_201_CREATED,
)
async def trigger_workflow_run(
    project_id: str,
    workflow_id: str,
    payload: WorkflowRunTriggerRequest,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> WorkflowRunOut:
    await get_owned_project(project_id, current_user, session)
    wf = await session.get(Workflow, workflow_id)
    if wf is None or wf.project_id != project_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Flujo de trabajo no encontrado"
        )
    if payload.trigger_mode in ("from_node", "single_node") and not payload.target_node_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Debés indicar `target_node_id` para ejecutar desde o en un nodo.",
        )
    wf_run = await enqueue_workflow_run(
        session,
        wf,
        trigger_mode=payload.trigger_mode,
        target_node_id=payload.target_node_id,
        initial_input=payload.initial_input,
    )
    wf.last_status = WorkflowRunStatus.QUEUED.value
    wf.last_run_at = utcnow()
    await session.commit()
    await session.refresh(wf_run)
    return await _serialize_workflow_run(session, wf_run, include_nodes=True)


@router.get("/{workflow_id}/runs", response_model=list[WorkflowRunOut])
async def list_workflow_runs(
    project_id: str,
    workflow_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> list[WorkflowRunOut]:
    await get_owned_project(project_id, current_user, session)
    wf = await session.get(Workflow, workflow_id)
    if wf is None or wf.project_id != project_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Flujo de trabajo no encontrado"
        )
    rows = (
        (
            await session.execute(
                select(WorkflowRun)
                .where(WorkflowRun.workflow_id == workflow_id)
                .order_by(WorkflowRun.started_at.desc())
                .limit(20)
            )
        )
        .scalars()
        .all()
    )
    return [await _serialize_workflow_run(session, r, include_nodes=True) for r in rows]


@router.get("/{workflow_id}/runs/{run_id}", response_model=WorkflowRunOut)
async def get_workflow_run_detail(
    project_id: str,
    workflow_id: str,
    run_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> WorkflowRunOut:
    await get_owned_project(project_id, current_user, session)
    wf_run = await session.get(WorkflowRun, run_id)
    if wf_run is None or wf_run.project_id != project_id or wf_run.workflow_id != workflow_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Ejecución de flujo no encontrada"
        )
    return await _serialize_workflow_run(session, wf_run, include_nodes=True)


@router.post("/{workflow_id}/runs/{run_id}/cancel", response_model=WorkflowRunOut)
async def cancel_workflow_run(
    project_id: str,
    workflow_id: str,
    run_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> WorkflowRunOut:
    await get_owned_project(project_id, current_user, session)
    wf_run = await session.get(WorkflowRun, run_id)
    if wf_run is None or wf_run.project_id != project_id or wf_run.workflow_id != workflow_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Ejecución de flujo no encontrada"
        )
    if wf_run.status not in (
        WorkflowRunStatus.COMPLETED.value,
        WorkflowRunStatus.FAILED.value,
        WorkflowRunStatus.CANCELLED.value,
    ):
        wf_run.status = WorkflowRunStatus.CANCELLED.value
        wf_run.finished_at = utcnow()
        wf = await session.get(Workflow, workflow_id)
        if wf is not None:
            wf.last_status = WorkflowRunStatus.CANCELLED.value
        await session.commit()
        await session.refresh(wf_run)
    return await _serialize_workflow_run(session, wf_run, include_nodes=True)


@router.post(
    "/{workflow_id}/runs/{run_id}/nodes/{node_id}/decide",
    response_model=WorkflowRunOut,
)
async def decide_workflow_node_approval(
    project_id: str,
    workflow_id: str,
    run_id: str,
    node_id: str,
    payload: WorkflowApprovalDecisionRequest,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> WorkflowRunOut:
    await get_owned_project(project_id, current_user, session)
    wf_run = await session.get(WorkflowRun, run_id)
    if wf_run is None or wf_run.project_id != project_id or wf_run.workflow_id != workflow_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Ejecución de flujo no encontrada"
        )
    try:
        updated = await resolve_workflow_approval(
            session,
            workflow_run_id=run_id,
            node_id=node_id,
            approved=payload.approved,
            note=payload.note,
            sync_approval=True,
            decided_by_user_id=current_user.id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    await session.commit()
    await session.refresh(updated)
    return await _serialize_workflow_run(session, updated, include_nodes=True)


@router.post("/{workflow_id}/webhook-token", response_model=WorkflowWebhookTokenOut)
async def rotate_workflow_webhook_token(
    project_id: str,
    workflow_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> WorkflowWebhookTokenOut:
    await get_owned_project(project_id, current_user, session)
    wf = await session.get(Workflow, workflow_id)
    if wf is None or wf.project_id != project_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Flujo de trabajo no encontrado"
        )
    raw_token = secrets.token_urlsafe(32)
    wf.webhook_token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    wf.webhook_enabled = True
    await session.commit()
    return WorkflowWebhookTokenOut(
        workflow_id=wf.id,
        webhook_enabled=True,
        webhook_url=f"/api/v1/webhooks/workflows/{wf.id}",
        token=raw_token,
    )


@router.delete("/{workflow_id}/webhook-token", response_model=WorkflowOut)
async def disable_workflow_webhook(
    project_id: str,
    workflow_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> WorkflowOut:
    await get_owned_project(project_id, current_user, session)
    wf = await session.get(Workflow, workflow_id)
    if wf is None or wf.project_id != project_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Flujo de trabajo no encontrado"
        )
    wf.webhook_enabled = False
    wf.webhook_token_hash = None
    await session.commit()
    await session.refresh(wf)
    return await _serialize_workflow(session, wf)
