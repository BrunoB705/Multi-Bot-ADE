from __future__ import annotations

import asyncio
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update

from app.core.config import Settings
from app.core.security import SecretVault
from app.infrastructure.db.base import utcnow
from app.infrastructure.db.models import Workflow
from app.infrastructure.llm.gateway import ModelResponse, ModelToolCall
from app.main import create_app
from app.runtime.runner import AgentRuntime
from app.runtime.workflow_engine import tick_due_workflows
from app.worker import run_worker_once
from tests.helpers import TEST_MASTER_KEY


class _ScriptedWorkflowGateway:
    def __init__(self, responses: list[str] | None = None) -> None:
        self.responses = list(responses or ["Respuesta del agente en flujo."])
        self.prompts: list[str] = []
        self.models: list[str] = []

    async def complete(
        self,
        *,
        model_id: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        timeout_seconds: float = 60.0,
        extra_headers: dict[str, str] | None = None,
    ) -> ModelResponse:
        del tools, timeout_seconds, extra_headers
        self.models.append(model_id)
        user_msgs = [str(m.get("content", "")) for m in messages if m.get("role") == "user"]
        self.prompts.append(user_msgs[-1] if user_msgs else "")
        idx = min(len(self.prompts) - 1, len(self.responses) - 1)
        return ModelResponse(content=self.responses[idx], model_id=model_id)


def _make_app(tmp_path: Path) -> Any:
    db_file = tmp_path / "workflows.db"
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        owner_email="owner@local.ade",
        owner_password="secret-password-123",
        session_secret="test-session-secret",
        sandbox_root=tmp_path / "sandbox",
    )
    return create_app(settings_override=settings)


def _login_and_bootstrap(client: TestClient) -> tuple[str, str, str]:
    assert (
        client.post(
            "/api/v1/auth/login",
            json={"email": "owner@local.ade", "password": "secret-password-123"},
        ).status_code
        == 200
    )
    pid = client.post("/api/v1/projects", json={"name": "Workflows Project"}).json()["id"]
    agent = client.post(
        f"/api/v1/projects/{pid}/agents",
        json={"slug": "tester", "name": "Agente de pruebas"},
    ).json()
    conv = client.post(
        f"/api/v1/projects/{pid}/conversations",
        json={"type": "direct", "title": "Sala Flujos", "agent_ids": [agent["id"]]},
    ).json()
    return pid, agent["id"], conv["id"]


async def _drain_worker(app: Any, gateway: Any, max_jobs: int = 10) -> int:
    runtime = AgentRuntime(
        settings=app.state.settings,
        secret_vault=SecretVault(app.state.settings.master_key),
        model_gateway_override=gateway,
    )
    processed = 0
    for _ in range(max_jobs):
        did = await run_worker_once(
            session_factory=app.state.session_factory,
            runtime=runtime,
            worker_id="test-workflow-worker",
        )
        if not did:
            break
        processed += 1
    return processed


@pytest.mark.asyncio
async def test_workflows_templates_crud_outputs_single_step_and_notes(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with TestClient(app) as client:
        pid, agent_id, conv_id = _login_and_bootstrap(client)

        # 1. Plantillas disponibles (incluye lienzo en blanco y plantillas OpenBot)
        tpls = client.get(f"/api/v1/projects/{pid}/workflows/templates")
        assert tpls.status_code == 200
        keys = {t["key"] for t in tpls.json()}
        assert {
            "morning_brief",
            "github_issues",
            "weekly_report",
            "price_watch",
            "social_post",
            "blank",
        }.issubset(keys)

        # 2. Crear desde plantilla `morning_brief` (hidrata agente del proyecto)
        created = client.post(
            f"/api/v1/projects/{pid}/workflows",
            json={"template_key": "morning_brief"},
        )
        assert created.status_code == 201
        wf = created.json()
        assert wf["name"] == "Resumen matinal"
        agent_nodes = [n for n in wf["graph_json"]["nodes"] if n["type"] == "agent"]
        assert len(agent_nodes) == 1
        assert agent_nodes[0]["data"]["agentId"] == agent_id

        # 3. Activar programación calcula `next_run_at`; pausar lo limpia
        enabled_res = client.patch(
            f"/api/v1/projects/{pid}/workflows/{wf['id']}",
            json={"is_enabled": True},
        )
        assert enabled_res.status_code == 200
        assert enabled_res.json()["next_run_at"] is not None

        paused_res = client.patch(
            f"/api/v1/projects/{pid}/workflows/{wf['id']}",
            json={"is_enabled": False},
        )
        assert paused_res.status_code == 200
        assert paused_res.json()["next_run_at"] is None

        # 4. Agregar nota adhesiva libre + fan-out a Chat, Archivo y Nota en Board
        custom_graph = {
            "nodes": [
                {
                    "id": "trigger-1",
                    "type": "trigger",
                    "position": {"x": 50, "y": 100},
                    "data": {"triggerKind": "input", "inputText": "Tema: Lanzamiento v2"},
                },
                {
                    "id": "agent-1",
                    "type": "agent",
                    "position": {"x": 350, "y": 100},
                    "data": {
                        "agentId": agent_id,
                        "modelOverride": "custom-fast-model",
                        "prompt": "Resumí: {{input}}",
                    },
                },
                {
                    "id": "out-chat",
                    "type": "output",
                    "position": {"x": 700, "y": 40},
                    "data": {
                        "outputKind": "chat",
                        "title": "Reporte Chat",
                        "conversationId": conv_id,
                    },
                },
                {
                    "id": "out-file",
                    "type": "output",
                    "position": {"x": 700, "y": 180},
                    "data": {
                        "outputKind": "file",
                        "title": "Reporte MD",
                        "filePath": "reports/workflow_test.md",
                    },
                },
                {
                    "id": "out-board",
                    "type": "output",
                    "position": {"x": 700, "y": 320},
                    "data": {
                        "outputKind": "board_note",
                        "title": "Nota Board",
                        "boardKind": "finding",
                    },
                },
                {
                    "id": "note-1",
                    "type": "note",
                    "position": {"x": 80, "y": 320},
                    "data": {"text": "Recordatorio del equipo", "color": "amber"},
                },
            ],
            "edges": [
                {"id": "e1", "source": "trigger-1", "target": "agent-1"},
                {"id": "e2", "source": "agent-1", "target": "out-chat"},
                {"id": "e3", "source": "agent-1", "target": "out-file"},
                {"id": "e4", "source": "agent-1", "target": "out-board"},
            ],
        }
        upd = client.patch(
            f"/api/v1/projects/{pid}/workflows/{wf['id']}",
            json={"graph_json": custom_graph},
        )
        assert upd.status_code == 200
        assert any(n["id"] == "note-1" for n in upd.json()["graph_json"]["nodes"])

        # Ejecutar flujo completo
        run_res = client.post(
            f"/api/v1/projects/{pid}/workflows/{wf['id']}/run",
            json={"trigger_mode": "manual"},
        )
        assert run_res.status_code == 201
        run_id = run_res.json()["id"]

        gw = _ScriptedWorkflowGateway(["Resumen generado para Lanzamiento v2."])
        await _drain_worker(app, gw)

        assert gw.models == ["custom-fast-model"]
        assert "Tema: Lanzamiento v2" in gw.prompts[0]

        detail = client.get(f"/api/v1/projects/{pid}/workflows/{wf['id']}/runs/{run_id}").json()
        assert detail["status"] == "completed"
        by_node = {nr["node_id"]: nr for nr in detail["node_runs"]}
        assert "note-1" not in by_node
        assert by_node["agent-1"]["output_text"] == "Resumen generado para Lanzamiento v2."
        assert by_node["out-chat"]["status"] == "completed"
        assert by_node["out-file"]["status"] == "completed"
        assert by_node["out-board"]["status"] == "completed"

        # Verificar efectos reales en Chat, Sandbox Files y Board
        msgs = client.get(f"/api/v1/projects/{pid}/conversations/{conv_id}/messages").json()
        assert any("Resumen generado para Lanzamiento v2." in m["content"] for m in msgs)

        files = client.get(f"/api/v1/projects/{pid}/files").json()
        assert any(f["path"] == "reports/workflow_test.md" for f in files)

        notes = client.get(f"/api/v1/projects/{pid}/board/notes").json()
        assert any(n["title"] == "Nota Board" for n in notes)

        # 5. Ejecutar paso aislado (`single_node`) sobre `agent-1` usando la entrada previa
        step_res = client.post(
            f"/api/v1/projects/{pid}/workflows/{wf['id']}/run",
            json={"trigger_mode": "single_node", "target_node_id": "agent-1"},
        )
        assert step_res.status_code == 201
        step_id = step_res.json()["id"]
        gw2 = _ScriptedWorkflowGateway(["Salida de paso aislado."])
        await _drain_worker(app, gw2)
        assert "Tema: Lanzamiento v2" in gw2.prompts[0]
        step_detail = client.get(
            f"/api/v1/projects/{pid}/workflows/{wf['id']}/runs/{step_id}"
        ).json()
        assert step_detail["status"] == "completed"
        assert len(step_detail["node_runs"]) == 1
        assert step_detail["node_runs"][0]["node_id"] == "agent-1"


@pytest.mark.asyncio
async def test_workflows_condition_branching_and_approval_inbox_resume(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with TestClient(app) as client:
        pid, agent_id, _conv_id = _login_and_bootstrap(client)

        # A. Flujo con Condición (`number_lt 500`)
        cond_graph = {
            "nodes": [
                {
                    "id": "t1",
                    "type": "trigger",
                    "position": {"x": 0, "y": 0},
                    "data": {"triggerKind": "input", "inputText": "start"},
                },
                {
                    "id": "a1",
                    "type": "agent",
                    "position": {"x": 200, "y": 0},
                    "data": {"agentId": agent_id, "prompt": "Precio"},
                },
                {
                    "id": "c1",
                    "type": "condition",
                    "position": {"x": 400, "y": 0},
                    "data": {"operator": "number_lt", "value": "500"},
                },
                {
                    "id": "out-yes",
                    "type": "output",
                    "position": {"x": 650, "y": -80},
                    "data": {
                        "outputKind": "board_note",
                        "title": "Oferta detectada",
                        "boardKind": "finding",
                    },
                },
                {
                    "id": "out-no",
                    "type": "output",
                    "position": {"x": 650, "y": 80},
                    "data": {
                        "outputKind": "board_note",
                        "title": "Precio alto",
                        "boardKind": "progress",
                    },
                },
            ],
            "edges": [
                {"id": "e1", "source": "t1", "target": "a1"},
                {"id": "e2", "source": "a1", "target": "c1"},
                {"id": "e3", "source": "c1", "sourceHandle": "true", "target": "out-yes"},
                {"id": "e4", "source": "c1", "sourceHandle": "false", "target": "out-no"},
            ],
        }
        wf_cond = client.post(
            f"/api/v1/projects/{pid}/workflows",
            json={"name": "Alerta Precio", "graph_json": cond_graph},
        ).json()
        run_c = client.post(
            f"/api/v1/projects/{pid}/workflows/{wf_cond['id']}/run",
            json={"trigger_mode": "manual"},
        ).json()
        await _drain_worker(app, _ScriptedWorkflowGateway(["Precio actual: $420.50 USD"]))
        c_detail = client.get(
            f"/api/v1/projects/{pid}/workflows/{wf_cond['id']}/runs/{run_c['id']}"
        ).json()
        assert c_detail["status"] == "completed"
        by_c = {nr["node_id"]: nr for nr in c_detail["node_runs"]}
        assert by_c["c1"]["metadata_json"]["branch"] == "true"
        assert by_c["out-yes"]["status"] == "completed"
        assert by_c["out-no"]["status"] == "skipped"

        # B. Flujo con Aprobación Humana (pausa, aparece en Inbox y reanuda al aprobar)
        wf_appr = client.post(
            f"/api/v1/projects/{pid}/workflows",
            json={"template_key": "weekly_report"},
        ).json()
        run_a = client.post(
            f"/api/v1/projects/{pid}/workflows/{wf_appr['id']}/run",
            json={"trigger_mode": "manual"},
        ).json()
        await _drain_worker(app, _ScriptedWorkflowGateway(["Borrador de informe semanal."]))
        paused_detail = client.get(
            f"/api/v1/projects/{pid}/workflows/{wf_appr['id']}/runs/{run_a['id']}"
        ).json()
        assert paused_detail["status"] == "awaiting_approval"
        by_a = {nr["node_id"]: nr for nr in paused_detail["node_runs"]}
        assert by_a["approval-1"]["status"] == "awaiting_approval"
        approval_id = by_a["approval-1"]["approval_id"]
        assert approval_id is not None

        # Verificar que aparece en Bandeja Activa global
        inbox = client.get("/api/v1/inbox").json()
        assert any(
            a["id"] == approval_id and a["tool_name"] == "workflow_approval"
            for a in inbox["approvals"]
        )

        # Aprobar desde /approvals/{id}/decide -> debe re-encolar y completar el flujo
        decide_res = client.post(
            f"/api/v1/projects/{pid}/approvals/{approval_id}/decide",
            json={"decision": "approved", "decision_note": "Todo OK"},
        )
        assert decide_res.status_code == 200

        await _drain_worker(app, _ScriptedWorkflowGateway([]))
        resumed_detail = client.get(
            f"/api/v1/projects/{pid}/workflows/{wf_appr['id']}/runs/{run_a['id']}"
        ).json()
        assert resumed_detail["status"] == "completed"
        by_resumed = {nr["node_id"]: nr for nr in resumed_detail["node_runs"]}
        assert by_resumed["approval-1"]["status"] == "completed"
        assert by_resumed["output-1"]["status"] == "completed"


@pytest.mark.asyncio
async def test_workflows_cycle_detection_and_scheduler_tick(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with TestClient(app) as client:
        pid, _agent_id, _conv_id = _login_and_bootstrap(client)

        # 1. Ciclo entre nodos debe fallar limpiamente
        cycle_graph = {
            "nodes": [
                {"id": "n1", "type": "condition", "position": {"x": 0, "y": 0}, "data": {}},
                {"id": "n2", "type": "condition", "position": {"x": 200, "y": 0}, "data": {}},
            ],
            "edges": [
                {"id": "e1", "source": "n1", "target": "n2"},
                {"id": "e2", "source": "n2", "target": "n1"},
            ],
        }
        wf_cycle = client.post(
            f"/api/v1/projects/{pid}/workflows",
            json={"name": "Ciclo", "graph_json": cycle_graph},
        ).json()
        run_cyc = client.post(
            f"/api/v1/projects/{pid}/workflows/{wf_cycle['id']}/run",
            json={"trigger_mode": "manual"},
        ).json()
        await _drain_worker(app, _ScriptedWorkflowGateway())
        cyc_detail = client.get(
            f"/api/v1/projects/{pid}/workflows/{wf_cycle['id']}/runs/{run_cyc['id']}"
        ).json()
        assert cyc_detail["status"] == "failed"
        assert "ciclo" in (cyc_detail["error_message"] or "").lower()

        # 2. Scheduler tick dispara flujos activos vencidos
        wf_sched = client.post(
            f"/api/v1/projects/{pid}/workflows",
            json={"template_key": "morning_brief", "is_enabled": True},
        ).json()
        async with app.state.session_factory() as session:
            await session.execute(
                update(Workflow)
                .where(Workflow.id == wf_sched["id"])
                .values(next_run_at=utcnow() - timedelta(minutes=5))
            )
            await session.commit()

        async with app.state.session_factory() as session:
            triggered = await tick_due_workflows(session)
        assert triggered == 1

        runs_list = client.get(f"/api/v1/projects/{pid}/workflows/{wf_sched['id']}/runs").json()
        assert len(runs_list) == 1
        assert runs_list[0]["trigger_mode"] == "schedule"


@pytest.mark.asyncio
async def test_workflow_agent_node_reads_live_instruction_md_and_combines_extra_prompt(
    tmp_path: Path,
) -> None:
    app = _make_app(tmp_path)
    instr_dir = app.state.settings.sandbox_root / "instrucciones"
    instr_dir.mkdir(parents=True, exist_ok=True)
    instr_file = instr_dir / "analisis.md"
    instr_file.write_text(
        "# Instrucción v1\n\nAnalizá el siguiente tema: {{input}} (fecha {{date}}).",
        encoding="utf-8",
    )

    with TestClient(app) as client:
        pid, agent_id, _conv_id = _login_and_bootstrap(client)

        graph = {
            "nodes": [
                {
                    "id": "trigger-1",
                    "type": "trigger",
                    "position": {"x": 0, "y": 0},
                    "data": {
                        "label": "Activador",
                        "triggerKind": "input",
                        "inputText": "API de pagos",
                    },
                },
                {
                    "id": "agent-1",
                    "type": "agent",
                    "position": {"x": 320, "y": 0},
                    "data": {
                        "label": "Agente",
                        "agentId": agent_id,
                        "instructionFilePath": "instrucciones/analisis.md",
                        "prompt": "Priorizá riesgos de seguridad.",
                        "fastMode": True,
                    },
                },
            ],
            "edges": [{"id": "e1", "source": "trigger-1", "target": "agent-1"}],
        }
        wf = client.post(
            f"/api/v1/projects/{pid}/workflows",
            json={"name": "Flujo con .md vivo", "graph_json": graph},
        ).json()

        # Corrida 1 -> lee versión v1 del archivo
        gw1 = _ScriptedWorkflowGateway(["Listo v1"])
        run1 = client.post(
            f"/api/v1/projects/{pid}/workflows/{wf['id']}/run",
            json={"trigger_mode": "manual"},
        ).json()
        await _drain_worker(app, gw1)

        detail1 = client.get(
            f"/api/v1/projects/{pid}/workflows/{wf['id']}/runs/{run1['id']}"
        ).json()
        assert detail1["status"] == "completed"
        assert len(gw1.prompts) == 1
        assert "Instrucción v1" in gw1.prompts[0]
        assert "API de pagos" in gw1.prompts[0]
        assert "Priorizá riesgos de seguridad." in gw1.prompts[0]
        # Como `{{input}}` ya fue interpolado en el .md, no debe duplicarse al final
        assert "Entrada del paso anterior:" not in gw1.prompts[0]
        node_run1 = next(nr for nr in detail1["node_runs"] if nr["node_id"] == "agent-1")
        assert node_run1["metadata_json"]["instruction_file_path"] == "instrucciones/analisis.md"

        # Editar el .md en disco SIN modificar el workflow -> corrida 2 lee v2 automáticamente
        # y sin `{{input}}`, por lo que debe anexar la entrada del paso anterior
        instr_file.write_text(
            "# Instrucción v2 actualizada\n\nGenerá un checklist ejecutivo.",
            encoding="utf-8",
        )
        gw2 = _ScriptedWorkflowGateway(["Listo v2"])
        run2 = client.post(
            f"/api/v1/projects/{pid}/workflows/{wf['id']}/run",
            json={"trigger_mode": "manual"},
        ).json()
        await _drain_worker(app, gw2)

        detail2 = client.get(
            f"/api/v1/projects/{pid}/workflows/{wf['id']}/runs/{run2['id']}"
        ).json()
        assert detail2["status"] == "completed"
        assert "Instrucción v2 actualizada" in gw2.prompts[0]
        assert "Instrucción v1" not in gw2.prompts[0]
        assert "Priorizá riesgos de seguridad." in gw2.prompts[0]
        assert "Entrada del paso anterior:\nAPI de pagos" in gw2.prompts[0]


@pytest.mark.asyncio
async def test_workflow_agent_node_rejects_missing_or_invalid_instruction_file(
    tmp_path: Path,
) -> None:
    app = _make_app(tmp_path)
    sandbox = app.state.settings.sandbox_root
    (sandbox / "reports").mkdir(parents=True, exist_ok=True)
    (sandbox / "reports" / "diario.md").write_text("# Reporte", encoding="utf-8")
    (sandbox / "instrucciones").mkdir(parents=True, exist_ok=True)
    (sandbox / "instrucciones" / "script.py").write_text("print(1)", encoding="utf-8")

    with TestClient(app) as client:
        pid, agent_id, _conv_id = _login_and_bootstrap(client)

        invalid_paths = [
            "instrucciones/no-existe.md",
            "reports/diario.md",
            "../secreto.md",
            "instrucciones/script.py",
        ]
        for idx, bad_path in enumerate(invalid_paths):
            graph = {
                "nodes": [
                    {
                        "id": "agent-1",
                        "type": "agent",
                        "position": {"x": 0, "y": 0},
                        "data": {
                            "label": "Agente",
                            "agentId": agent_id,
                            "instructionFilePath": bad_path,
                            "prompt": "",
                            "fastMode": True,
                        },
                    }
                ],
                "edges": [],
            }
            wf = client.post(
                f"/api/v1/projects/{pid}/workflows",
                json={"name": f"Inválido {idx}", "graph_json": graph},
            ).json()
            gw = _ScriptedWorkflowGateway(["No debería ejecutarse"])
            run = client.post(
                f"/api/v1/projects/{pid}/workflows/{wf['id']}/run",
                json={"trigger_mode": "manual"},
            ).json()
            await _drain_worker(app, gw)
            detail = client.get(
                f"/api/v1/projects/{pid}/workflows/{wf['id']}/runs/{run['id']}"
            ).json()
            assert detail["status"] == "failed", f"Debía fallar para {bad_path}"
            assert gw.prompts == [], f"No debía invocar al LLM para {bad_path}"
            assert detail["error_message"]


@pytest.mark.asyncio
async def test_workflow_agent_node_waits_for_delegated_subrun_and_resumes(tmp_path: Path) -> None:
    app = _make_app(tmp_path)

    class _DelegationWorkflowGateway:
        def __init__(self) -> None:
            self.step = 0

        async def complete(
            self,
            *,
            model_id: str,
            messages: list[dict[str, Any]],
            tools: list[dict[str, Any]] | None = None,
            timeout_seconds: float = 60.0,
            extra_headers: dict[str, str] | None = None,
        ) -> ModelResponse:
            del messages, tools, timeout_seconds, extra_headers
            self.step += 1
            if self.step == 1:
                return ModelResponse(
                    content="Delego a @helper.",
                    tool_calls=[
                        ModelToolCall(
                            id="tc_del_1",
                            name="orchestrator.delegate_task",
                            arguments={
                                "target_agent_slug": "helper",
                                "objective": "Generar resumen breve",
                                "relevant_facts": ["Contexto del workflow"],
                            },
                        )
                    ],
                    model_id=model_id,
                )
            if self.step == 2:
                return ModelResponse(content="Resumen listo desde helper.", model_id=model_id)
            return ModelResponse(content="Resultado final con subrun.", model_id=model_id)

    with TestClient(app) as client:
        pid, agent_id, _conv_id = _login_and_bootstrap(client)
        helper_res = client.post(
            f"/api/v1/projects/{pid}/agents",
            json={"slug": "helper", "name": "Helper"},
        )
        assert helper_res.status_code == 201

        graph = {
            "nodes": [
                {
                    "id": "agent-1",
                    "type": "agent",
                    "position": {"x": 0, "y": 0},
                    "data": {
                        "label": "Tester",
                        "agentId": agent_id,
                        "prompt": "Delegá a @helper y devolvé el resultado.",
                        "fastMode": True,
                    },
                },
                {
                    "id": "output-1",
                    "type": "output",
                    "position": {"x": 300, "y": 0},
                    "data": {
                        "label": "Nota",
                        "outputKind": "board_note",
                        "title": "Flujo con delegación",
                        "body": "{{input}}",
                    },
                },
            ],
            "edges": [{"id": "e1", "source": "agent-1", "target": "output-1"}],
        }
        wf = client.post(
            f"/api/v1/projects/{pid}/workflows",
            json={"name": "Flujo con subrun", "graph_json": graph},
        ).json()

        gw = _DelegationWorkflowGateway()
        run = client.post(
            f"/api/v1/projects/{pid}/workflows/{wf['id']}/run",
            json={"trigger_mode": "manual"},
        ).json()

        await _drain_worker(app, gw, max_jobs=15)

        detail = client.get(
            f"/api/v1/projects/{pid}/workflows/{wf['id']}/runs/{run['id']}"
        ).json()
        assert detail["status"] == "completed"
        by_node = {nr["node_id"]: nr for nr in detail["node_runs"]}
        assert by_node["agent-1"]["status"] == "completed"
        assert by_node["agent-1"]["output_text"] == "Resultado final con subrun."
        assert by_node["output-1"]["status"] == "completed"


@pytest.mark.asyncio
async def test_workflow_node_retry_and_timeout_resilience(tmp_path: Path) -> None:
    app = _make_app(tmp_path)

    class _FlakyGateway:
        def __init__(self) -> None:
            self.calls = 0

        async def complete(
            self,
            *,
            model_id: str,
            messages: list[dict[str, Any]],
            tools: list[dict[str, Any]] | None = None,
            timeout_seconds: float = 60.0,
            extra_headers: dict[str, str] | None = None,
        ) -> ModelResponse:
            del messages, tools, timeout_seconds, extra_headers
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("Fallo transitorio de red")
            return ModelResponse(content="Recuperado en intento 2.", model_id=model_id)

    class _SlowGateway:
        async def complete(
            self,
            *,
            model_id: str,
            messages: list[dict[str, Any]],
            tools: list[dict[str, Any]] | None = None,
            timeout_seconds: float = 60.0,
            extra_headers: dict[str, str] | None = None,
        ) -> ModelResponse:
            del model_id, messages, tools, timeout_seconds, extra_headers
            await asyncio.sleep(0.4)
            return ModelResponse(content="Tarde", model_id="mock")

    with TestClient(app) as client:
        pid, agent_id, _conv_id = _login_and_bootstrap(client)

        # 1. Reintento automático exitoso
        wf_retry = client.post(
            f"/api/v1/projects/{pid}/workflows",
            json={
                "name": "Flujo con reintentos",
                "graph_json": {
                    "nodes": [
                        {
                            "id": "agent-1",
                            "type": "agent",
                            "position": {"x": 0, "y": 0},
                            "data": {
                                "label": "Resiliente",
                                "agentId": agent_id,
                                "prompt": "Intentá hasta lograrlo.",
                                "fastMode": True,
                                "maxRetries": 2,
                                "retryDelaySeconds": 0,
                                "timeoutSeconds": 10,
                            },
                        }
                    ],
                    "edges": [],
                },
            },
        ).json()
        flaky_gw = _FlakyGateway()
        run_retry = client.post(
            f"/api/v1/projects/{pid}/workflows/{wf_retry['id']}/run",
            json={"trigger_mode": "manual"},
        ).json()
        await _drain_worker(app, flaky_gw)

        detail_retry = client.get(
            f"/api/v1/projects/{pid}/workflows/{wf_retry['id']}/runs/{run_retry['id']}"
        ).json()
        assert detail_retry["status"] == "completed"
        assert flaky_gw.calls == 2
        nr_retry = detail_retry["node_runs"][0]
        assert nr_retry["output_text"] == "Recuperado en intento 2."
        assert nr_retry["metadata_json"]["attempts"] == 2
        assert len(nr_retry["metadata_json"]["attempts_log"]) == 1
        assert isinstance(nr_retry["metadata_json"]["duration_ms"], int)

        # 2. Timeout de nodo
        wf_timeout = client.post(
            f"/api/v1/projects/{pid}/workflows",
            json={
                "name": "Flujo con timeout",
                "graph_json": {
                    "nodes": [
                        {
                            "id": "agent-1",
                            "type": "agent",
                            "position": {"x": 0, "y": 0},
                            "data": {
                                "label": "Lento",
                                "agentId": agent_id,
                                "prompt": "Demorá.",
                                "fastMode": True,
                                "maxRetries": 0,
                                "timeoutSeconds": 0.05,
                            },
                        }
                    ],
                    "edges": [],
                },
            },
        ).json()
        run_to = client.post(
            f"/api/v1/projects/{pid}/workflows/{wf_timeout['id']}/run",
            json={"trigger_mode": "manual"},
        ).json()
        await _drain_worker(app, _SlowGateway())

        detail_to = client.get(
            f"/api/v1/projects/{pid}/workflows/{wf_timeout['id']}/runs/{run_to['id']}"
        ).json()
        assert detail_to["status"] == "failed"
        assert "tiempo agotado" in (detail_to["error_message"] or "").lower()
        assert detail_to["node_runs"][0]["status"] == "failed"


@pytest.mark.asyncio
async def test_workflow_error_branch_routes_failure_to_fallback_output(tmp_path: Path) -> None:
    app = _make_app(tmp_path)

    class _AlwaysFailGateway:
        async def complete(
            self,
            *,
            model_id: str,
            messages: list[dict[str, Any]],
            tools: list[dict[str, Any]] | None = None,
            timeout_seconds: float = 60.0,
            extra_headers: dict[str, str] | None = None,
        ) -> ModelResponse:
            del model_id, messages, tools, timeout_seconds, extra_headers
            raise RuntimeError("API remota caída 503")

    with TestClient(app) as client:
        pid, agent_id, _conv_id = _login_and_bootstrap(client)
        graph = {
            "nodes": [
                {
                    "id": "agent-1",
                    "type": "agent",
                    "position": {"x": 0, "y": 0},
                    "data": {
                        "label": "Paso principal",
                        "agentId": agent_id,
                        "prompt": "Consultá la API.",
                        "fastMode": True,
                        "maxRetries": 0,
                    },
                },
                {
                    "id": "out-ok",
                    "type": "output",
                    "position": {"x": 350, "y": -80},
                    "data": {
                        "label": "Camino feliz",
                        "outputKind": "board_note",
                        "title": "Todo bien",
                    },
                },
                {
                    "id": "out-err",
                    "type": "output",
                    "position": {"x": 350, "y": 120},
                    "data": {
                        "label": "Alerta de error",
                        "outputKind": "board_note",
                        "boardKind": "blocker",
                        "title": "Fallo capturado",
                        "template": "Motivo: {{input}}",
                    },
                },
            ],
            "edges": [
                {"id": "e-ok", "source": "agent-1", "target": "out-ok"},
                {
                    "id": "e-err",
                    "source": "agent-1",
                    "sourceHandle": "error",
                    "target": "out-err",
                },
            ],
        }
        wf = client.post(
            f"/api/v1/projects/{pid}/workflows",
            json={"name": "Flujo con rama error", "graph_json": graph},
        ).json()
        run = client.post(
            f"/api/v1/projects/{pid}/workflows/{wf['id']}/run",
            json={"trigger_mode": "manual"},
        ).json()
        await _drain_worker(app, _AlwaysFailGateway())

        detail = client.get(
            f"/api/v1/projects/{pid}/workflows/{wf['id']}/runs/{run['id']}"
        ).json()
        assert detail["status"] == "completed"
        by_node = {nr["node_id"]: nr for nr in detail["node_runs"]}
        assert by_node["agent-1"]["status"] == "failed"
        assert by_node["agent-1"]["metadata_json"]["handled_by_error_branch"] is True
        assert by_node["out-ok"]["status"] == "skipped"
        assert by_node["out-err"]["status"] == "completed"
        assert "503" in (by_node["out-err"]["output_text"] or "")


@pytest.mark.asyncio
async def test_workflow_export_and_import_remaps_agents_and_validates_cycles(
    tmp_path: Path,
) -> None:
    app = _make_app(tmp_path)
    with TestClient(app) as client:
        pid1, agent1_id, conv1_id = _login_and_bootstrap(client)

        # Crear segundo proyecto con un agente de mismo slug ("tester") pero distinto ID
        p2 = client.post("/api/v1/projects", json={"name": "Proyecto Destino"}).json()
        pid2 = p2["id"]
        agent2 = client.post(
            f"/api/v1/projects/{pid2}/agents",
            json={"slug": "tester", "name": "Worker Bot Destino"},
        ).json()

        wf_src = client.post(
            f"/api/v1/projects/{pid1}/workflows",
            json={
                "name": "Flujo Portable",
                "description": "Exportable entre proyectos",
                "is_enabled": True,
                "graph_json": {
                    "nodes": [
                        {
                            "id": "agent-1",
                            "type": "agent",
                            "position": {"x": 0, "y": 0},
                            "data": {"label": "Bot", "agentId": agent1_id, "prompt": "Hola"},
                        },
                        {
                            "id": "out-1",
                            "type": "output",
                            "position": {"x": 300, "y": 0},
                            "data": {
                                "label": "Chat",
                                "outputKind": "chat",
                                "conversationId": conv1_id,
                            },
                        },
                    ],
                    "edges": [{"id": "e1", "source": "agent-1", "target": "out-1"}],
                },
            },
        ).json()

        exp_res = client.get(f"/api/v1/projects/{pid1}/workflows/{wf_src['id']}/export")
        assert exp_res.status_code == 200
        exported = exp_res.json()
        assert exported["schema_version"] == 1
        assert exported["workflow"]["graph_json"]["nodes"][0]["data"]["_agentSlug"] == "tester"

        imp_res = client.post(f"/api/v1/projects/{pid2}/workflows/import", json=exported)
        assert imp_res.status_code == 201
        imported = imp_res.json()
        assert imported["project_id"] == pid2
        assert imported["is_enabled"] is False
        imp_nodes = {n["id"]: n for n in imported["graph_json"]["nodes"]}
        assert imp_nodes["agent-1"]["data"]["agentId"] == agent2["id"]
        assert "_agentSlug" not in imp_nodes["agent-1"]["data"]
        assert imp_nodes["out-1"]["data"]["conversationId"] == ""

        # Rechazar JSON con ciclo al importar
        bad_res = client.post(
            f"/api/v1/projects/{pid2}/workflows/import",
            json={
                "name": "Cíclico",
                "graph_json": {
                    "nodes": [
                        {"id": "a", "type": "condition", "data": {}},
                        {"id": "b", "type": "condition", "data": {}},
                    ],
                    "edges": [
                        {"id": "e1", "source": "a", "target": "b"},
                        {"id": "e2", "source": "b", "target": "a"},
                    ],
                },
            },
        )
        assert bad_res.status_code == 400
