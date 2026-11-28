from __future__ import annotations

import json
import re
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.config import Settings
from app.core.security import SecretVault
from app.domain.enums import (
    MessageSenderType,
    MessageType,
    RunStatus,
    RunTriggerType,
    TaskPriority,
    TaskStatus,
    ToolExecutionStatus,
)
from app.infrastructure.db.base import utcnow
from app.infrastructure.db.models import (
    AgentRun,
    Approval,
    BoardNote,
    ExecutionEvent,
    Message,
    SecretCredential,
    Task,
    ToolExecution,
)
from app.infrastructure.llm.gateway import ModelResponse, ModelToolCall
from app.main import create_app
from app.runtime.runner import AgentRuntime
from app.tools.gateway import ToolGateway
from app.worker import run_worker_once
from tests.helpers import TEST_MASTER_KEY


class ScriptedToolGateway:
    """Gateway determinista que devuelve respuestas en función del último mensaje o tool."""

    def __init__(self, handler: Callable[[str, list[dict[str, Any]]], ModelResponse]) -> None:
        self._handler = handler

    async def complete(
        self,
        *,
        model_id: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        timeout_seconds: float = 60.0,
        extra_headers: dict[str, str] | None = None,
    ) -> ModelResponse:
        return self._handler(model_id, messages)


def _parse_tool_output(output_text: str) -> dict[str, Any]:
    match = re.match(
        r'^<untrusted_external_data source="[^"]+">(.*)</untrusted_external_data>$',
        output_text,
        re.DOTALL,
    )
    raw = match.group(1) if match else output_text
    return dict(json.loads(raw))


async def test_sandbox_list_files_and_search_text_with_path_traversal_guard(
    tmp_path: Path,
) -> None:
    sandbox_dir = tmp_path / "sandbox"
    (sandbox_dir / "src").mkdir(parents=True)
    (sandbox_dir / "docs").mkdir(parents=True)
    (sandbox_dir / ".git").mkdir(parents=True)
    (sandbox_dir / "node_modules").mkdir(parents=True)
    (sandbox_dir / "src" / "app.py").write_text(
        "def deploy_fly():\n    return 'Fly.io'\n", encoding="utf-8"
    )
    (sandbox_dir / "docs" / "readme.md").write_text(
        "Proyecto usa Fly.io en producción.\n", encoding="utf-8"
    )
    (sandbox_dir / ".git" / "config").write_text("Fly.io ignored\n", encoding="utf-8")
    (sandbox_dir / "node_modules" / "pkg.js").write_text("Fly.io ignored\n", encoding="utf-8")

    db_file = tmp_path / "sandbox_read.db"
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        owner_email="owner@local.ade",
        owner_password="secret-password-123",
        session_secret="test-session-secret",
        sandbox_root=sandbox_dir,
    )
    app = create_app(settings_override=settings)
    gateway = ToolGateway(settings)

    with TestClient(app) as client:
        client.post(
            "/api/v1/auth/login",
            json={"email": "owner@local.ade", "password": "secret-password-123"},
        )
        pid = client.post("/api/v1/projects", json={"name": "Sandbox Read"}).json()["id"]
        agent_id = client.post(
            f"/api/v1/projects/{pid}/agents",
            json={"slug": "dev", "name": "Dev"},
        ).json()["id"]
        for action in ("list_files", "search_text"):
            client.put(
                f"/api/v1/projects/{pid}/agents/{agent_id}/permissions",
                json={"tool_name": "sandbox", "action_name": action, "policy": "allow_auto"},
            )

        async with app.state.session_factory() as session:
            run = AgentRun(project_id=pid, agent_id=agent_id)
            session.add(run)
            await session.commit()
            await session.refresh(run)

            res_list = await gateway.execute(
                session,
                project_id=pid,
                agent_id=agent_id,
                run_id=run.id,
                step_index=1,
                tool_call_id="tc_list_1",
                full_tool_name="sandbox.list_files",
                arguments={},
            )
            assert res_list.status == ToolExecutionStatus.SUCCEEDED
            list_data = _parse_tool_output(res_list.output_text)
            assert list_data["files"] == ["docs/readme.md", "src/app.py"]
            assert list_data["truncated"] is False

            res_trav = await gateway.execute(
                session,
                project_id=pid,
                agent_id=agent_id,
                run_id=run.id,
                step_index=1,
                tool_call_id="tc_list_trav",
                full_tool_name="sandbox.list_files",
                arguments={"relative_dir": "../"},
            )
            assert res_trav.status == ToolExecutionStatus.FAILED
            assert "fuera del sandbox" in (res_trav.error_message or "")

            res_search = await gateway.execute(
                session,
                project_id=pid,
                agent_id=agent_id,
                run_id=run.id,
                step_index=2,
                tool_call_id="tc_search_1",
                full_tool_name="sandbox.search_text",
                arguments={"query": "fly.io", "max_matches": 1},
            )
            assert res_search.status == ToolExecutionStatus.SUCCEEDED
            search_data = _parse_tool_output(res_search.output_text)
            assert search_data["truncated"] is True
            assert len(search_data["matches"]) == 1
            assert search_data["matches"][0]["path"] == "docs/readme.md"
            assert search_data["matches"][0]["line"] == 1


async def test_sandbox_write_file_and_edit_file_require_human_approval(
    tmp_path: Path,
) -> None:
    sandbox_dir = tmp_path / "sandbox_rw"
    sandbox_dir.mkdir(parents=True)
    db_file = tmp_path / "sandbox_write.db"
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        owner_email="owner@local.ade",
        owner_password="secret-password-123",
        session_secret="test-session-secret",
        sandbox_root=sandbox_dir,
    )
    app = create_app(settings_override=settings)

    def _script(model_id: str, messages: list[dict[str, Any]]) -> ModelResponse:
        tool_msgs = [m for m in messages if m.get("role") == "tool"]
        if tool_msgs:
            return ModelResponse(
                content=f"Completado: {tool_msgs[-1]['content']}",
                input_tokens=10,
                output_tokens=5,
                model_id=model_id,
            )
        last_user = str(messages[-1].get("content", ""))
        if "crear archivo" in last_user:
            return ModelResponse(
                content="Creo notes/deploy.txt",
                tool_calls=[
                    ModelToolCall(
                        id="tc_write_1",
                        name="sandbox.write_file",
                        arguments={
                            "relative_path": "notes/deploy.txt",
                            "content": "target=staging\nreplicas=1\n",
                        },
                    )
                ],
                input_tokens=15,
                output_tokens=10,
                model_id=model_id,
            )
        return ModelResponse(
            content="Edito notes/deploy.txt",
            tool_calls=[
                ModelToolCall(
                    id="tc_edit_1",
                    name="sandbox.edit_file",
                    arguments={
                        "relative_path": "notes/deploy.txt",
                        "old_text": "target=staging",
                        "new_text": "target=production",
                    },
                )
            ],
            input_tokens=15,
            output_tokens=10,
            model_id=model_id,
        )

    runtime = AgentRuntime(
        settings=settings,
        secret_vault=SecretVault(settings.master_key),
        model_gateway_override=ScriptedToolGateway(_script),
    )

    with TestClient(app) as client:
        client.post(
            "/api/v1/auth/login",
            json={"email": "owner@local.ade", "password": "secret-password-123"},
        )
        pid = client.post("/api/v1/projects", json={"name": "Sandbox RW"}).json()["id"]
        agent_id = client.post(
            f"/api/v1/projects/{pid}/agents",
            json={"slug": "builder", "name": "Builder"},
        ).json()["id"]
        for action in ("write_file", "edit_file"):
            client.put(
                f"/api/v1/projects/{pid}/agents/{agent_id}/permissions",
                json={"tool_name": "sandbox", "action_name": action, "policy": "require_approval"},
            )
        conv_id = client.post(
            f"/api/v1/projects/{pid}/conversations",
            json={"type": "direct", "title": "Build", "agent_ids": [agent_id]},
        ).json()["id"]

        # 1. write_file pide aprobación humana antes de escribir
        r1 = client.post(
            f"/api/v1/projects/{pid}/conversations/{conv_id}/messages",
            json={"content": "crear archivo"},
        ).json()
        assert await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w-sb1"
        )
        assert not (sandbox_dir / "notes" / "deploy.txt").exists()
        pending1 = client.get(f"/api/v1/projects/{pid}/approvals?status=pending").json()
        assert len(pending1) == 1
        assert pending1[0]["tool_name"] == "sandbox"
        assert pending1[0]["action_name"] == "write_file"

        dec_res1 = client.post(
            f"/api/v1/projects/{pid}/approvals/{pending1[0]['id']}/decide",
            json={"decision": "approved"},
        )
        assert dec_res1.status_code == 200
        assert await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w-sb2"
        )
        assert (sandbox_dir / "notes" / "deploy.txt").read_text(
            encoding="utf-8"
        ) == "target=staging\nreplicas=1\n"

        # 2. edit_file también pide aprobación y luego aplica el reemplazo
        client.post(
            f"/api/v1/projects/{pid}/conversations/{conv_id}/messages",
            json={"content": "editar archivo"},
        )
        assert await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w-sb3"
        )
        pending2 = client.get(f"/api/v1/projects/{pid}/approvals?status=pending").json()
        assert len(pending2) == 1
        assert pending2[0]["action_name"] == "edit_file"

        dec_res2 = client.post(
            f"/api/v1/projects/{pid}/approvals/{pending2[0]['id']}/decide",
            json={"decision": "approved"},
        )
        assert dec_res2.status_code == 200
        assert await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w-sb4"
        )
        assert (sandbox_dir / "notes" / "deploy.txt").read_text(
            encoding="utf-8"
        ) == "target=production\nreplicas=1\n"

        async with app.state.session_factory() as session:
            run1 = await session.get(AgentRun, r1["enqueued_run_ids"][0])
            assert run1 is not None and run1.status == RunStatus.COMPLETED.value

            # Verificar fallo limpio si old_text no existe (aprobando primero)
            gateway = ToolGateway(settings)
            run_err = AgentRun(project_id=pid, agent_id=agent_id)
            session.add(run_err)
            await session.commit()
            await session.refresh(run_err)
            pre_res = await gateway.execute(
                session,
                project_id=pid,
                agent_id=agent_id,
                run_id=run_err.id,
                step_index=1,
                tool_call_id="tc_missing_old",
                full_tool_name="sandbox.edit_file",
                arguments={
                    "relative_path": "notes/deploy.txt",
                    "old_text": "no_existe",
                    "new_text": "x",
                },
            )
            assert pre_res.status == ToolExecutionStatus.PENDING_APPROVAL
            appr = await session.get(Approval, pre_res.approval_id)
            assert appr is not None
            appr.status = "approved"
            await session.commit()
            fail_res = await gateway.execute(
                session,
                project_id=pid,
                agent_id=agent_id,
                run_id=run_err.id,
                step_index=1,
                tool_call_id="tc_missing_old",
                full_tool_name="sandbox.edit_file",
                arguments={
                    "relative_path": "notes/deploy.txt",
                    "old_text": "no_existe",
                    "new_text": "x",
                },
            )
            assert fail_res.status == ToolExecutionStatus.FAILED
            assert "old_text no encontrado" in (fail_res.error_message or "")


async def test_github_list_prs_and_get_pr_with_allowed_repos(tmp_path: Path) -> None:
    def _gh_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/repos/acme/app/pulls":
            return httpx.Response(
                200,
                json=[
                    {
                        "number": 42,
                        "title": "Fix memory window",
                        "state": "open",
                        "draft": False,
                        "html_url": "https://github.com/acme/app/pull/42",
                        "head": {"ref": "feat/memory"},
                        "base": {"ref": "main"},
                        "user": {"login": "bruno"},
                    }
                ],
            )
        if request.url.path == "/repos/acme/app/pulls/42":
            return httpx.Response(
                200,
                json={
                    "number": 42,
                    "title": "Fix memory window",
                    "state": "open",
                    "draft": False,
                    "body": "Implementa ventana reciente.",
                    "html_url": "https://github.com/acme/app/pull/42",
                    "head": {"ref": "feat/memory"},
                    "base": {"ref": "main"},
                    "user": {"login": "bruno"},
                    "changed_files": 4,
                    "additions": 120,
                    "deletions": 15,
                    "mergeable_state": "clean",
                },
            )
        return httpx.Response(404, json={"message": "Not Found"})

    db_file = tmp_path / "github_prs.db"
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        owner_email="owner@local.ade",
        owner_password="secret-password-123",
        session_secret="test-session-secret",
    )
    app = create_app(settings_override=settings)
    gateway = ToolGateway(settings, http_transport=httpx.MockTransport(_gh_handler))

    with TestClient(app) as client:
        client.post(
            "/api/v1/auth/login",
            json={"email": "owner@local.ade", "password": "secret-password-123"},
        )
        pid = client.post("/api/v1/projects", json={"name": "GitHub PRs"}).json()["id"]
        agent_id = client.post(
            f"/api/v1/projects/{pid}/agents",
            json={"slug": "reviewer", "name": "Reviewer"},
        ).json()["id"]
        for action in ("list_prs", "get_pr"):
            client.put(
                f"/api/v1/projects/{pid}/agents/{agent_id}/permissions",
                json={
                    "tool_name": "github",
                    "action_name": action,
                    "policy": "allow_auto",
                    "constraints_json": {"allowed_repos": ["acme/app"]},
                },
            )

        async with app.state.session_factory() as session:
            run = AgentRun(project_id=pid, agent_id=agent_id)
            session.add(run)
            await session.commit()
            await session.refresh(run)

            res_list = await gateway.execute(
                session,
                project_id=pid,
                agent_id=agent_id,
                run_id=run.id,
                step_index=1,
                tool_call_id="tc_prs_1",
                full_tool_name="github.list_prs",
                arguments={"repo": "acme/app"},
            )
            assert res_list.status == ToolExecutionStatus.SUCCEEDED
            prs_data = _parse_tool_output(res_list.output_text)
            assert len(prs_data["pull_requests"]) == 1
            assert prs_data["pull_requests"][0]["head_ref"] == "feat/memory"

            res_get = await gateway.execute(
                session,
                project_id=pid,
                agent_id=agent_id,
                run_id=run.id,
                step_index=2,
                tool_call_id="tc_pr_42",
                full_tool_name="github.get_pr",
                arguments={"repo": "acme/app", "pr_number": 42},
            )
            assert res_get.status == ToolExecutionStatus.SUCCEEDED
            pr_data = _parse_tool_output(res_get.output_text)
            assert pr_data["changed_files"] == 4
            assert pr_data["mergeable_state"] == "clean"

            res_denied = await gateway.execute(
                session,
                project_id=pid,
                agent_id=agent_id,
                run_id=run.id,
                step_index=3,
                tool_call_id="tc_pr_evil",
                full_tool_name="github.list_prs",
                arguments={"repo": "evil/other"},
            )
            assert res_denied.status == ToolExecutionStatus.PERMISSION_DENIED
            assert "allowed_repos" in (res_denied.error_message or "")


async def test_conversation_search_messages_and_task_list_create(tmp_path: Path) -> None:
    db_file = tmp_path / "conv_task_tools.db"
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        owner_email="owner@local.ade",
        owner_password="secret-password-123",
        session_secret="test-session-secret",
        conversation_recent_messages_limit=2,
        conversation_summary_batch_size=100,
    )
    app = create_app(settings_override=settings)

    def _script(model_id: str, messages: list[dict[str, Any]]) -> ModelResponse:
        tool_msgs = [m for m in messages if m.get("role") == "tool"]
        if len(tool_msgs) >= 1 and "buscar viejo" in str(messages[-2].get("content", "")):
            return ModelResponse(
                content=f"Encontrado: {tool_msgs[-1]['content']}",
                input_tokens=10,
                output_tokens=5,
                model_id=model_id,
            )
        if tool_msgs:
            return ModelResponse(
                content=f"Tool OK: {tool_msgs[-1]['content']}",
                input_tokens=10,
                output_tokens=5,
                model_id=model_id,
            )
        last_user = str(messages[-1].get("content", ""))
        if "buscar viejo" in last_user or "delegation_context_packet" in last_user:
            return ModelResponse(
                content="Busco en historial.",
                tool_calls=[
                    ModelToolCall(
                        id="tc_search_msg",
                        name="conversation.search_messages",
                        arguments={"query": "Fly.io"},
                    )
                ],
                input_tokens=15,
                output_tokens=10,
                model_id=model_id,
            )
        if "crear tarea" in last_user:
            return ModelResponse(
                content="Creo la tarea.",
                tool_calls=[
                    ModelToolCall(
                        id="tc_task_create",
                        name="task.create",
                        arguments={
                            "title": "Configurar healthcheck",
                            "description": "Agregar /health en Fly.io",
                            "priority": "high",
                        },
                    )
                ],
                input_tokens=15,
                output_tokens=10,
                model_id=model_id,
            )
        if "listar tareas" in last_user:
            return ModelResponse(
                content="Listo las tareas.",
                tool_calls=[
                    ModelToolCall(
                        id="tc_task_list",
                        name="task.list",
                        arguments={"status": "pending"},
                    )
                ],
                input_tokens=15,
                output_tokens=10,
                model_id=model_id,
            )
        return ModelResponse(content="OK", input_tokens=10, output_tokens=5, model_id=model_id)

    runtime = AgentRuntime(
        settings=settings,
        secret_vault=SecretVault(settings.master_key),
        model_gateway_override=ScriptedToolGateway(_script),
    )

    with TestClient(app) as client:
        client.post(
            "/api/v1/auth/login",
            json={"email": "owner@local.ade", "password": "secret-password-123"},
        )
        pid = client.post("/api/v1/projects", json={"name": "Conv & Task"}).json()["id"]
        agent_id = client.post(
            f"/api/v1/projects/{pid}/agents",
            json={"slug": "pm", "name": "PM"},
        ).json()["id"]
        conv_id = client.post(
            f"/api/v1/projects/{pid}/conversations",
            json={"type": "direct", "title": "Plan", "agent_ids": [agent_id]},
        ).json()["id"]

        base_time = utcnow() - timedelta(minutes=20)
        async with app.state.session_factory() as session:
            session.add(
                Message(
                    conversation_id=conv_id,
                    sender_type=MessageSenderType.USER.value,
                    message_type=MessageType.CHAT.value,
                    content="El deploy productivo corre en Fly.io.",
                    created_at=base_time,
                )
            )
            session.add(
                Message(
                    conversation_id=conv_id,
                    sender_type=MessageSenderType.AGENT.value,
                    sender_id=agent_id,
                    message_type=MessageType.PROGRESS_ACK.value,
                    content="Fly.io ack ignorado",
                    created_at=base_time + timedelta(seconds=1),
                )
            )
            session.add(
                Message(
                    conversation_id=conv_id,
                    sender_type=MessageSenderType.USER.value,
                    message_type=MessageType.CHAT.value,
                    content="Mensaje intermedio 1",
                    created_at=base_time + timedelta(seconds=2),
                )
            )
            session.add(
                Message(
                    conversation_id=conv_id,
                    sender_type=MessageSenderType.USER.value,
                    message_type=MessageType.CHAT.value,
                    content="Mensaje intermedio 2",
                    created_at=base_time + timedelta(seconds=3),
                )
            )
            await session.commit()

        # 1. Sin permiso: conversation.search_messages queda denegada
        r_denied = client.post(
            f"/api/v1/projects/{pid}/conversations/{conv_id}/messages",
            json={"content": "buscar viejo"},
        ).json()
        assert await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w-ct1"
        )
        async with app.state.session_factory() as session:
            run_d = await session.get(AgentRun, r_denied["enqueued_run_ids"][0])
            assert run_d is not None and "permission_denied" in (run_d.result_text or "")

        # 2. Otorgar permisos y probar search_messages, task.create, task.list
        for tool_name, action_name in (
            ("conversation", "search_messages"),
            ("task", "create"),
            ("task", "list"),
        ):
            client.put(
                f"/api/v1/projects/{pid}/agents/{agent_id}/permissions",
                json={"tool_name": tool_name, "action_name": action_name, "policy": "allow_auto"},
            )

        r_search = client.post(
            f"/api/v1/projects/{pid}/conversations/{conv_id}/messages",
            json={"content": "buscar viejo"},
        ).json()
        assert await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w-ct2"
        )
        async with app.state.session_factory() as session:
            run_s = await session.get(AgentRun, r_search["enqueued_run_ids"][0])
            assert run_s is not None
            assert "El deploy productivo corre en Fly.io." in (run_s.result_text or "")
            assert "Fly.io ack ignorado" not in (run_s.result_text or "")

        r_create = client.post(
            f"/api/v1/projects/{pid}/conversations/{conv_id}/messages",
            json={"content": "crear tarea"},
        ).json()
        assert await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w-ct3"
        )
        async with app.state.session_factory() as session:
            tasks = (
                await session.execute(select(Task).where(Task.project_id == pid))
            ).scalars().all()
            assert len(tasks) == 1
            assert tasks[0].title == "Configurar healthcheck"
            assert tasks[0].priority == TaskPriority.HIGH.value
            assert tasks[0].status == TaskStatus.PENDING.value
            ev = (
                await session.execute(
                    select(ExecutionEvent).where(
                        ExecutionEvent.run_id == r_create["enqueued_run_ids"][0],
                        ExecutionEvent.event_type == "task_created",
                    )
                )
            ).scalar_one_or_none()
            assert ev is not None

        r_list = client.post(
            f"/api/v1/projects/{pid}/conversations/{conv_id}/messages",
            json={"content": "listar tareas"},
        ).json()
        assert await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w-ct4"
        )
        async with app.state.session_factory() as session:
            run_l = await session.get(AgentRun, r_list["enqueued_run_ids"][0])
            assert run_l is not None and "Configurar healthcheck" in (run_l.result_text or "")
            execs = (
                await session.execute(
                    select(ToolExecution).where(
                        ToolExecution.run_id == r_list["enqueued_run_ids"][0]
                    )
                )
            ).scalars().all()
            assert (
                len(execs) == 1
                and execs[0].tool_name == "task"
                and execs[0].action_name == "list"
            )

            # 3. En corrida DELEGATION, conversation.search_messages no filtra el chat padre
            del_run = AgentRun(
                project_id=pid,
                agent_id=agent_id,
                conversation_id=conv_id,
                trigger_type=RunTriggerType.DELEGATION.value,
                depth=1,
                input_json={"delegated_by_slug": "otro", "context_packet": {"objective": "Test"}},
            )
            session.add(del_run)
            await session.commit()
            await session.refresh(del_run)
            await runtime.execute_run(session, del_run.id)
            await session.refresh(del_run)
            assert "El deploy productivo corre en Fly.io." not in (del_run.result_text or "")
            assert '"matches": []' in (del_run.result_text or "")


async def test_http_request_approval_secret_and_allowlist(tmp_path: Path) -> None:
    captured: list[dict[str, Any]] = []

    def _http_handler(request: httpx.Request) -> httpx.Response:
        captured.append(
            {
                "method": request.method,
                "url": str(request.url),
                "auth": request.headers.get("authorization"),
                "body": request.content.decode("utf-8") if request.content else "",
            }
        )
        return httpx.Response(
            201,
            headers={"Content-Type": "application/json"},
            json={"ok": True},
        )

    db_file = tmp_path / "http_req.db"
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        owner_email="owner@local.ade",
        owner_password="secret-password-123",
        session_secret="test-session-secret",
    )
    app = create_app(settings_override=settings)
    vault = SecretVault(settings.master_key)
    gateway = ToolGateway(
        settings,
        secret_vault=vault,
        http_transport=httpx.MockTransport(_http_handler),
    )

    with TestClient(app) as client:
        client.post(
            "/api/v1/auth/login",
            json={"email": "owner@local.ade", "password": "secret-password-123"},
        )
        pid = client.post("/api/v1/projects", json={"name": "HTTP Req"}).json()["id"]
        agent_id = client.post(
            f"/api/v1/projects/{pid}/agents",
            json={"slug": "ops", "name": "Ops"},
        ).json()["id"]
        client.put(
            f"/api/v1/projects/{pid}/agents/{agent_id}/permissions",
            json={
                "tool_name": "http",
                "action_name": "request",
                "policy": "allow_auto",
                "constraints_json": {"allowed_domains": ["1.1.1.1"]},
            },
        )

        async with app.state.session_factory() as session:
            cred = SecretCredential(
                project_id=pid,
                name="webhook_token",
                kind="bearer",
                encrypted_value=vault.encrypt("super-secret-token"),
            )
            session.add(cred)
            run = AgentRun(project_id=pid, agent_id=agent_id)
            session.add(run)
            await session.commit()
            await session.refresh(run)

            # Sin aprobación previa -> pending_approval
            pre = await gateway.execute(
                session,
                project_id=pid,
                agent_id=agent_id,
                run_id=run.id,
                step_index=1,
                tool_call_id="tc_http_1",
                full_tool_name="http.request",
                arguments={
                    "method": "POST",
                    "url": "https://1.1.1.1/hook",
                    "headers": {"Authorization": "Bearer intento-spoof"},
                    "body": '{"event":"deploy"}',
                },
            )
            assert pre.status == ToolExecutionStatus.PENDING_APPROVAL
            appr = await session.get(Approval, pre.approval_id)
            assert appr is not None
            appr.status = "approved"
            await session.commit()

            # Con aprobación -> ejecuta y no filtra credenciales
            ok = await gateway.execute(
                session,
                project_id=pid,
                agent_id=agent_id,
                run_id=run.id,
                step_index=1,
                tool_call_id="tc_http_1",
                full_tool_name="http.request",
                arguments={
                    "method": "POST",
                    "url": "https://1.1.1.1/hook",
                    "headers": {"Authorization": "Bearer intento-spoof"},
                    "body": '{"event":"deploy"}',
                },
            )
            assert ok.status == ToolExecutionStatus.SUCCEEDED
            data = _parse_tool_output(ok.output_text)
            assert data["status_code"] == 201
            assert captured[0]["method"] == "POST"

            # Dominio fuera de allowlist -> permission_denied sin llamar red
            pre_evil = await gateway.execute(
                session,
                project_id=pid,
                agent_id=agent_id,
                run_id=run.id,
                step_index=2,
                tool_call_id="tc_http_evil",
                full_tool_name="http.request",
                arguments={"method": "POST", "url": "https://8.8.8.8/hook"},
            )
            assert pre_evil.status == ToolExecutionStatus.PENDING_APPROVAL
            appr2 = await session.get(Approval, pre_evil.approval_id)
            assert appr2 is not None
            appr2.status = "approved"
            await session.commit()
            blocked = await gateway.execute(
                session,
                project_id=pid,
                agent_id=agent_id,
                run_id=run.id,
                step_index=2,
                tool_call_id="tc_http_evil",
                full_tool_name="http.request",
                arguments={"method": "POST", "url": "https://8.8.8.8/hook"},
            )
            assert blocked.status == ToolExecutionStatus.PERMISSION_DENIED
            assert len(captured) == 1


async def test_task_complete_assigned_filter_and_context_injection(tmp_path: Path) -> None:
    db_file = tmp_path / "task_complete_ctx.db"
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        owner_email="owner@local.ade",
        owner_password="secret-password-123",
        session_secret="test-session-secret",
    )
    app = create_app(settings_override=settings)
    seen_context_blocks: list[str] = []

    def _script(model_id: str, messages: list[dict[str, Any]]) -> ModelResponse:
        seen_context_blocks.append(
            "\n".join(str(m.get("content", "")) for m in messages[:2])
        )
        tool_msgs = [m for m in messages if m.get("role") == "tool"]
        if tool_msgs:
            return ModelResponse(
                content=f"Hecho: {tool_msgs[-1]['content']}",
                input_tokens=10,
                output_tokens=5,
                model_id=model_id,
            )
        last_user = str(messages[-1].get("content", ""))
        if last_user.startswith("completar "):
            tid = last_user.split("completar ", 1)[1].strip()
            return ModelResponse(
                content="Cierro la tarea.",
                tool_calls=[
                    ModelToolCall(
                        id="tc_complete_1",
                        name="task.complete",
                        arguments={
                            "task_id": tid,
                            "resolution": "Verificado en staging.",
                        },
                    )
                ],
                input_tokens=15,
                output_tokens=10,
                model_id=model_id,
            )
        return ModelResponse(content="OK", input_tokens=10, output_tokens=5, model_id=model_id)

    runtime = AgentRuntime(
        settings=settings,
        secret_vault=SecretVault(settings.master_key),
        model_gateway_override=ScriptedToolGateway(_script),
    )

    with TestClient(app) as client:
        client.post(
            "/api/v1/auth/login",
            json={"email": "owner@local.ade", "password": "secret-password-123"},
        )
        pid = client.post("/api/v1/projects", json={"name": "Task Complete"}).json()["id"]
        agent_a = client.post(
            f"/api/v1/projects/{pid}/agents",
            json={"slug": "alpha", "name": "Alpha"},
        ).json()["id"]
        agent_b = client.post(
            f"/api/v1/projects/{pid}/agents",
            json={"slug": "beta", "name": "Beta"},
        ).json()["id"]
        for aid in (agent_a, agent_b):
            client.put(
                f"/api/v1/projects/{pid}/agents/{aid}/permissions",
                json={"tool_name": "task", "action_name": "complete", "policy": "allow_auto"},
            )
        conv_a = client.post(
            f"/api/v1/projects/{pid}/conversations",
            json={"type": "direct", "title": "Chat Alpha", "agent_ids": [agent_a]},
        ).json()["id"]
        conv_b = client.post(
            f"/api/v1/projects/{pid}/conversations",
            json={"type": "direct", "title": "Chat Beta", "agent_ids": [agent_b]},
        ).json()["id"]

        async with app.state.session_factory() as session:
            t_alpha = Task(
                project_id=pid,
                title="Tarea propia de Alpha",
                assigned_agent_id=agent_a,
                status=TaskStatus.PENDING.value,
            )
            t_beta = Task(
                project_id=pid,
                title="Tarea ajena de Beta",
                assigned_agent_id=agent_b,
                status=TaskStatus.PENDING.value,
            )
            session.add_all([t_alpha, t_beta])
            await session.commit()
            await session.refresh(t_alpha)
            await session.refresh(t_beta)
            tid_alpha = t_alpha.id
            tid_beta = t_beta.id

        # Beta no puede cerrar tarea de Alpha
        r_b = client.post(
            f"/api/v1/projects/{pid}/conversations/{conv_b}/messages",
            json={"content": f"completar {tid_alpha}"},
        ).json()
        assert await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w-tc1"
        )
        async with app.state.session_factory() as session:
            run_b = await session.get(AgentRun, r_b["enqueued_run_ids"][0])
            assert run_b is not None and "permission_denied" in (run_b.result_text or "")

        # Alpha ve fecha UTC, @beta en agentes del proyecto, y su tarea asignada en el contexto
        seen_context_blocks.clear()
        client.post(
            f"/api/v1/projects/{pid}/conversations/{conv_a}/messages",
            json={"content": f"completar {tid_alpha}"},
        )
        assert await run_worker_once(
            session_factory=app.state.session_factory, runtime=runtime, worker_id="w-tc2"
        )
        assert "Fecha actual (UTC):" in seen_context_blocks[0]
        assert "beta (Beta)" in seen_context_blocks[0]
        assert "Tarea propia de Alpha" in seen_context_blocks[0]
        assert "Tarea ajena de Beta" not in seen_context_blocks[0]

        async with app.state.session_factory() as session:
            done_task = await session.get(Task, tid_alpha)
            assert done_task is not None
            assert done_task.status == TaskStatus.DONE.value
            assert done_task.completed_at is not None
            notes = (
                await session.execute(select(BoardNote).where(BoardNote.project_id == pid))
            ).scalars().all()
            assert any(tid_alpha in n.content for n in notes)
            other_task = await session.get(Task, tid_beta)
            assert other_task is not None and other_task.status == TaskStatus.PENDING.value
