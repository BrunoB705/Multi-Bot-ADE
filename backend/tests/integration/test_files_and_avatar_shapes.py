from __future__ import annotations

import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.domain.enums import RunTriggerType, ToolExecutionStatus
from app.infrastructure.db.models import AgentRun
from app.main import create_app
from app.runtime.context_builder import build_agent_context
from app.tools.gateway import ToolGateway
from tests.helpers import TEST_MASTER_KEY


def _make_app(tmp_path: Path) -> tuple[Settings, object]:
    sandbox_dir = tmp_path / "sandbox"
    sandbox_dir.mkdir(parents=True, exist_ok=True)
    db_file = tmp_path / "files_shapes.db"
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        owner_email="owner@local.ade",
        owner_password="secret-password-123",
        session_secret="test-session-secret",
        sandbox_root=sandbox_dir,
    )
    return settings, create_app(settings_override=settings)


def _login(client: TestClient) -> None:
    res = client.post(
        "/api/v1/auth/login",
        json={"email": "owner@local.ade", "password": "secret-password-123"},
    )
    assert res.status_code == 200


async def test_files_api_list_preview_download_delete_and_security(tmp_path: Path) -> None:
    settings, app = _make_app(tmp_path)
    sandbox_dir = settings.sandbox_root

    # Archivos visibles en sandbox
    (sandbox_dir / "reports").mkdir(parents=True, exist_ok=True)
    (sandbox_dir / "reports" / "estado.md").write_text(
        "# Reporte\n\nTodo **OK**.\n", encoding="utf-8"
    )
    (sandbox_dir / "reports" / "tablero.html").write_text("<h1>Panel</h1>", encoding="utf-8")
    (sandbox_dir / "nota.txt").write_text("Nota suelta", encoding="utf-8")
    (sandbox_dir / "binario.bin").write_bytes(b"\x00\x01\x02\xff")

    # Directorios internos que deben quedar ocultos y bloqueados
    (sandbox_dir / ".pnpm-store" / "v11").mkdir(parents=True, exist_ok=True)
    (sandbox_dir / ".pnpm-store" / "v11" / "index.json").write_text("{}", encoding="utf-8")
    (sandbox_dir / "repos" / "proj").mkdir(parents=True, exist_ok=True)
    (sandbox_dir / "repos" / "proj" / "secret.py").write_text("x = 1", encoding="utf-8")
    (sandbox_dir / "worktrees" / "wt1").mkdir(parents=True, exist_ok=True)
    (sandbox_dir / "worktrees" / "wt1" / "tmp.txt").write_text("tmp", encoding="utf-8")

    with TestClient(app) as client:  # type: ignore[arg-type]
        _login(client)
        pid = client.post("/api/v1/projects", json={"name": "Visor Archivos"}).json()["id"]

        listed = client.get(f"/api/v1/projects/{pid}/files")
        assert listed.status_code == 200
        paths = {item["path"] for item in listed.json()}
        assert paths == {
            "reports/estado.md",
            "reports/tablero.html",
            "nota.txt",
            "binario.bin",
        }

        only_reports = client.get(f"/api/v1/projects/{pid}/files", params={"folder": "reports"})
        assert only_reports.status_code == 200
        assert {item["path"] for item in only_reports.json()} == {
            "reports/estado.md",
            "reports/tablero.html",
        }
        assert all(item["is_report"] is True for item in only_reports.json())

        # Previsualización .md y .html
        md_res = client.get(
            f"/api/v1/projects/{pid}/files/content",
            params={"path": "reports/estado.md"},
        )
        assert md_res.status_code == 200
        assert "# Reporte" in md_res.json()["content"]

        html_res = client.get(
            f"/api/v1/projects/{pid}/files/content",
            params={"path": "reports/tablero.html"},
        )
        assert html_res.status_code == 200
        assert html_res.json()["content"] == "<h1>Panel</h1>"

        # Binario rechazado en preview pero descargable
        bin_preview = client.get(
            f"/api/v1/projects/{pid}/files/content",
            params={"path": "binario.bin"},
        )
        assert bin_preview.status_code == 415

        dl_res = client.get(
            f"/api/v1/projects/{pid}/files/download",
            params={"path": "reports/estado.md"},
        )
        assert dl_res.status_code == 200
        assert "attachment" in dl_res.headers.get("content-disposition", "").lower()
        assert "# Reporte" in dl_res.text

        # Seguridad: path traversal y directorios internos bloqueados
        assert (
            client.get(
                f"/api/v1/projects/{pid}/files/content",
                params={"path": "../secret.txt"},
            ).status_code
            == 400
        )
        assert (
            client.get(
                f"/api/v1/projects/{pid}/files/content",
                params={"path": "repos/proj/secret.py"},
            ).status_code
            == 403
        )
        assert (
            client.delete(
                f"/api/v1/projects/{pid}/files",
                params={"path": ".pnpm-store/v11/index.json"},
            ).status_code
            == 403
        )

        # Eliminación de archivo
        del_res = client.delete(
            f"/api/v1/projects/{pid}/files",
            params={"path": "nota.txt"},
        )
        assert del_res.status_code == 204
        assert not (sandbox_dir / "nota.txt").exists()


async def test_write_report_tool_and_routine_context_and_avatar_shapes(tmp_path: Path) -> None:
    settings, app = _make_app(tmp_path)
    repo_dir = settings.sandbox_root / "repos" / "demo_repo"
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=repo_dir, check=True)
    subprocess.run(["git", "config", "user.email", "t@local.dev"], cwd=repo_dir, check=True)
    (repo_dir / "README.md").write_text("# Demo\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo_dir, check=True)
    subprocess.run(["git", "commit", "-m", "Init"], cwd=repo_dir, check=True, capture_output=True)

    gateway = ToolGateway(settings)

    with TestClient(app) as client:  # type: ignore[arg-type]
        _login(client)
        pid = client.post("/api/v1/projects", json={"name": "Reportes y Formas"}).json()["id"]

        attach_res = client.post(
            f"/api/v1/projects/{pid}/git/attach",
            json={"local_relative_path": "repos/demo_repo", "default_branch": "main"},
        )
        assert attach_res.status_code == 200

        # Crear agente con avatar_shape personalizado
        create_res = client.post(
            f"/api/v1/projects/{pid}/agents",
            json={
                "slug": "monitor",
                "name": "Monitor",
                "avatar_color": "#22c55e",
                "avatar_shape": "hexagon",
                "grant_default_tools": True,
            },
        )
        assert create_res.status_code == 201
        agent_data = create_res.json()
        agent_id = agent_data["id"]
        assert agent_data["avatar_shape"] == "hexagon"

        # Actualizar forma preservando config_json
        patch_res = client.patch(
            f"/api/v1/projects/{pid}/agents/{agent_id}",
            json={
                "avatar_shape": "shield",
                "config_json": {"reasoning_effort": "low"},
            },
        )
        assert patch_res.status_code == 200
        assert patch_res.json()["avatar_shape"] == "shield"
        assert patch_res.json()["config_json"]["reasoning_effort"] == "low"

        # Forma inválida -> 422
        bad_shape = client.patch(
            f"/api/v1/projects/{pid}/agents/{agent_id}",
            json={"avatar_shape": "triangle"},
        )
        assert bad_shape.status_code == 422

        # Ejecutar sandbox.write_report aunque haya repo Git anclado: debe ir a sandbox/reports/
        async with app.state.session_factory() as session:
            run = AgentRun(
                project_id=pid,
                agent_id=agent_id,
                trigger_type=RunTriggerType.SCHEDULED_ROUTINE.value,
                input_json={
                    "routine_id": "r-1",
                    "routine_name": "Chequeo diario",
                    "instruction": "Generá un reporte diario de estado.",
                },
            )
            session.add(run)
            await session.commit()

            from app.infrastructure.db.models import AgentProfile

            agent_row = await session.get(AgentProfile, agent_id)
            assert agent_row is not None
            built = await build_agent_context(
                session, agent=agent_row, run=run, settings=settings
            )
            routine_msg = built.messages[-1]["content"]
            assert "sandbox.write_report" in routine_msg
            assert "reports/" in routine_msg

            result = await gateway.execute(
                session,
                project_id=pid,
                agent_id=agent_id,
                run_id=run.id,
                step_index=1,
                tool_call_id="tc_write_report_1",
                full_tool_name="sandbox.write_report",
                arguments={
                    "relative_path": "reports/chequeo-diario.md",
                    "content": "# Chequeo\n\nSin novedades.",
                },
            )
            await session.commit()
            assert result.status == ToolExecutionStatus.SUCCEEDED

        # Debe existir en sandbox/reports (NO dentro de repos/demo_repo/reports)
        assert (settings.sandbox_root / "reports" / "chequeo-diario.md").exists()
        assert not (repo_dir / "reports" / "chequeo-diario.md").exists()

        files_res = client.get(f"/api/v1/projects/{pid}/files")
        assert files_res.status_code == 200
        assert any(item["path"] == "reports/chequeo-diario.md" for item in files_res.json())

        # Si los argumentos del LLM llegaron truncados (_parse_error), debe fallar con mensaje claro
        async with app.state.session_factory() as session:
            trunc_result = await gateway.execute(
                session,
                project_id=pid,
                agent_id=agent_id,
                run_id=run.id,
                step_index=2,
                tool_call_id="tc_write_report_trunc",
                full_tool_name="sandbox.write_report",
                arguments={"_parse_error": '{"relative_path":"Kronii.json","content":"{"}'},
            )
            await session.commit()
            assert trunc_result.status == ToolExecutionStatus.FAILED
            assert trunc_result.error_message is not None
            assert "Argumentos JSON inválidos o truncados" in trunc_result.error_message
            assert "relative_path es obligatorio" not in trunc_result.error_message


async def test_sandbox_write_instruction_and_files_flag(tmp_path: Path) -> None:
    settings, app = _make_app(tmp_path)
    repo_dir = settings.sandbox_root / "repos" / "demo_repo_instr"
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=repo_dir, check=True)
    subprocess.run(["git", "config", "user.email", "t@local.dev"], cwd=repo_dir, check=True)
    (repo_dir / "README.md").write_text("# Demo\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo_dir, check=True)
    subprocess.run(["git", "commit", "-m", "Init"], cwd=repo_dir, check=True, capture_output=True)

    gateway = ToolGateway(settings)

    with TestClient(app) as client:  # type: ignore[arg-type]
        _login(client)
        pid = client.post("/api/v1/projects", json={"name": "Instrucciones Project"}).json()["id"]

        attach_res = client.post(
            f"/api/v1/projects/{pid}/git/attach",
            json={"local_relative_path": "repos/demo_repo_instr", "default_branch": "main"},
        )
        assert attach_res.status_code == 200

        # Verificar preset `instructor`
        presets_res = client.get(f"/api/v1/projects/{pid}/agents/presets")
        assert presets_res.status_code == 200
        instructor_preset = next(
            (p for p in presets_res.json() if p["slug"] == "instructor"), None
        )
        assert instructor_preset is not None
        assert "sandbox.write_instruction" in instructor_preset["recommended_tools"]
        assert "instrucciones/" in instructor_preset["system_instructions"]

        create_res = client.post(
            f"/api/v1/projects/{pid}/agents",
            json={
                "slug": "instructor",
                "name": "Arquitecto de Instrucciones",
                "grant_default_tools": True,
            },
        )
        assert create_res.status_code == 201
        agent_id = create_res.json()["id"]

        perms_res = client.get(f"/api/v1/projects/{pid}/agents/{agent_id}/permissions")
        assert perms_res.status_code == 200
        assert any(
            p["tool_name"] == "sandbox"
            and p["action_name"] == "write_instruction"
            and p["policy"] == "allow_auto"
            for p in perms_res.json()
        )

        async with app.state.session_factory() as session:
            run = AgentRun(
                project_id=pid,
                agent_id=agent_id,
                trigger_type=RunTriggerType.MENTION.value,
                input_json={"instruction": "Creá la instrucción de Buscojobs."},
            )
            session.add(run)
            await session.commit()

            # 1. Sin extensión -> agrega `.md` y escribe en sandbox_root/instrucciones/
            res_no_ext = await gateway.execute(
                session,
                project_id=pid,
                agent_id=agent_id,
                run_id=run.id,
                step_index=1,
                tool_call_id="tc_write_instr_1",
                full_tool_name="sandbox.write_instruction",
                arguments={
                    "relative_path": "buscojobs-ti",
                    "content": "# Buscojobs TI\n\nRelevar ofertas.",
                },
            )
            assert res_no_ext.status == ToolExecutionStatus.SUCCEEDED
            assert "instrucciones/buscojobs-ti.md" in (res_no_ext.output_text or "")

            # 2. Prefijos repetidos y extensión `.markdown` -> normaliza
            res_prefixed = await gateway.execute(
                session,
                project_id=pid,
                agent_id=agent_id,
                run_id=run.id,
                step_index=2,
                tool_call_id="tc_write_instr_2",
                full_tool_name="sandbox.write_instruction",
                arguments={
                    "relative_path": "archivos/instrucciones/sub/guia.markdown",
                    "content": "# Guía\n\nPasos.",
                },
            )
            assert res_prefixed.status == ToolExecutionStatus.SUCCEEDED
            assert "instrucciones/sub/guia.markdown" in (res_prefixed.output_text or "")

            # 3. Extensión no-Markdown -> rechazada
            res_bad_ext = await gateway.execute(
                session,
                project_id=pid,
                agent_id=agent_id,
                run_id=run.id,
                step_index=3,
                tool_call_id="tc_write_instr_3",
                full_tool_name="sandbox.write_instruction",
                arguments={
                    "relative_path": "mal.txt",
                    "content": "no es markdown",
                },
            )
            assert res_bad_ext.status == ToolExecutionStatus.FAILED

            # 4. Reporte para contrastar flags
            res_rep = await gateway.execute(
                session,
                project_id=pid,
                agent_id=agent_id,
                run_id=run.id,
                step_index=4,
                tool_call_id="tc_write_rep_contrast",
                full_tool_name="sandbox.write_report",
                arguments={
                    "relative_path": "diario.md",
                    "content": "# Diario",
                },
            )
            assert res_rep.status == ToolExecutionStatus.SUCCEEDED
            await session.commit()

        assert (settings.sandbox_root / "instrucciones" / "buscojobs-ti.md").exists()
        assert not (repo_dir / "instrucciones" / "buscojobs-ti.md").exists()

        only_instr = client.get(
            f"/api/v1/projects/{pid}/files", params={"folder": "instrucciones"}
        )
        assert only_instr.status_code == 200
        instr_items = only_instr.json()
        assert {item["path"] for item in instr_items} == {
            "instrucciones/buscojobs-ti.md",
            "instrucciones/sub/guia.markdown",
        }
        assert all(
            item["is_instruction"] is True and item["is_report"] is False for item in instr_items
        )

        all_files = client.get(f"/api/v1/projects/{pid}/files").json()
        report_item = next(item for item in all_files if item["path"] == "reports/diario.md")
        assert report_item["is_report"] is True
        assert report_item["is_instruction"] is False
