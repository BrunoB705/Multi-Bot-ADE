from __future__ import annotations

from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from tests.helpers import TEST_MASTER_KEY


def _login_client(tmp_path: Path) -> TestClient:
    db_file = tmp_path / "test_crud.db"
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        owner_email="owner@local.ade",
        owner_password="secret-password-123",
        session_secret="test-session-secret",
    )
    app = create_app(settings_override=settings)
    return TestClient(app)


def test_projects_secrets_providers_and_agents_crud(tmp_path: Path) -> None:
    with _login_client(tmp_path) as client:
        login = client.post(
            "/api/v1/auth/login",
            json={"email": "owner@local.ade", "password": "secret-password-123"},
        )
        assert login.status_code == 200

        # Crear proyecto
        proj = client.post(
            "/api/v1/projects",
            json={"name": "Plataforma Pagos", "description": "Proyecto de prueba"},
        )
        assert proj.status_code == 201
        project_id = proj.json()["id"]

        # Guardar credencial cifrada y verificar que nunca se devuelve en texto plano
        sec = client.post(
            f"/api/v1/projects/{project_id}/secrets",
            json={"name": "llm_key", "kind": "api_key", "value": "sk-super-secret-value"},
        )
        assert sec.status_code == 201
        assert "sk-super-secret-value" not in sec.text
        secret_id = sec.json()["id"]

        # Crear conexión de proveedor OpenAI-compatible
        prov = client.post(
            f"/api/v1/projects/{project_id}/providers",
            json={
                "name": "Ollama Local",
                "provider_type": "openai_compatible",
                "base_url": "http://localhost:11434/v1",
                "credential_id": secret_id,
            },
        )
        assert prov.status_code == 201
        provider_id = prov.json()["id"]

        # Crear 2 agentes distintos en el mismo proyecto
        a1 = client.post(
            f"/api/v1/projects/{project_id}/agents",
            json={
                "slug": "investigador",
                "name": "Investigador",
                "system_instructions": "Analizás logs e incidencias.",
                "provider_connection_id": provider_id,
                "model_id": "llama3.2",
            },
        )
        assert a1.status_code == 201
        assert a1.json()["observable_status"] == "idle"
        agent1_id = a1.json()["id"]

        a2 = client.post(
            f"/api/v1/projects/{project_id}/agents",
            json={
                "slug": "operador",
                "name": "Operador",
                "system_instructions": "Proponés y ejecutás cambios con aprobación.",
                "model_id": "gpt-4.1-mini",
            },
        )
        assert a2.status_code == 201

        # Slug duplicado en el mismo proyecto -> 409
        dup = client.post(
            f"/api/v1/projects/{project_id}/agents",
            json={"slug": "investigador", "name": "Otro", "model_id": "x"},
        )
        assert dup.status_code == 409

        # Deshabilitar agente refleja estado observable 'disabled'
        disabled = client.patch(
            f"/api/v1/projects/{project_id}/agents/{agent1_id}",
            json={"is_enabled": False},
        )
        assert disabled.status_code == 200
        assert disabled.json()["observable_status"] == "disabled"

        # Memoria privada acotada por agente
        mem = client.put(
            f"/api/v1/projects/{project_id}/agents/{agent1_id}/memory/arquitectura",
            json={"content": "El módulo de pagos corre en checkout-worker."},
        )
        assert mem.status_code == 200
        listed_mem = client.get(f"/api/v1/projects/{project_id}/agents/{agent1_id}/memory")
        assert len(listed_mem.json()) == 1
        assert listed_mem.json()[0]["key"] == "arquitectura"

        # Descubrimiento de modelos desde /models del proveedor
        def _models_mock(request: httpx.Request) -> httpx.Response:
            assert request.headers.get("Authorization") == "Bearer sk-super-secret-value"
            return httpx.Response(
                200,
                json={
                    "data": [
                        {"id": "glm-5", "owned_by": "opencode"},
                        {"id": "deepseek-v4.1-flash", "owned_by": "opencode"},
                    ]
                },
            )

        client.app.state.provider_http_transport = httpx.MockTransport(_models_mock)  # type: ignore[attr-defined]
        models_resp = client.get(
            f"/api/v1/projects/{project_id}/providers/{provider_id}/models"
        )
        assert models_resp.status_code == 200
        model_ids = [m["id"] for m in models_resp.json()]
        assert model_ids == ["deepseek-v4.1-flash", "glm-5"]

        # Crear y borrar conversación, agente y proyecto
        conv_del = client.post(
            f"/api/v1/projects/{project_id}/conversations",
            json={"type": "direct", "title": "Temporal", "agent_ids": [agent1_id]},
        )
        assert conv_del.status_code == 201
        conv_del_id = conv_del.json()["id"]
        conv_patch = client.patch(
            f"/api/v1/projects/{project_id}/conversations/{conv_del_id}",
            json={"title": "Temporal Renombrada"},
        )
        assert conv_patch.status_code == 200
        assert conv_patch.json()["title"] == "Temporal Renombrada"
        assert (
            client.delete(
                f"/api/v1/projects/{project_id}/conversations/{conv_del_id}"
            ).status_code
            == 204
        )
        assert (
            client.delete(
                f"/api/v1/projects/{project_id}/conversations/{conv_del_id}"
            ).status_code
            == 404
        )
        assert (
            client.delete(
                f"/api/v1/projects/{project_id}/agents/{agent1_id}"
            ).status_code
            == 204
        )
        assert client.delete(f"/api/v1/projects/{project_id}").status_code == 204
