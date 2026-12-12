from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from app.core.config import Settings
from app.core.security import SecretVault
from app.domain.enums import MemoryEntryStatus, PermissionPolicy
from app.infrastructure.db.models import AgentMemoryEntry
from app.infrastructure.llm.gateway import ModelResponse, ModelToolCall
from app.main import create_app
from app.runtime.context_builder import build_agent_context
from app.runtime.runner import AgentRuntime
from app.worker import run_worker_once
from tests.helpers import TEST_MASTER_KEY


def _build_pdf_bytes_with_text(text: str) -> bytes:
    """Crea un PDF válido con texto extraíble usando pypdf."""
    writer = PdfWriter()
    page = writer.add_blank_page(width=400, height=400)
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    font_ref = writer._add_object(font)
    page[NameObject("/Resources")] = DictionaryObject(
        {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font_ref})}
    )
    safe = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = DecodedStreamObject()
    stream.set_data(f"BT /F1 12 Tf 40 350 Td ({safe}) Tj ET".encode("latin-1", errors="replace"))
    page[NameObject("/Contents")] = writer._add_object(stream)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


class _LibraryToolGateway:
    def __init__(self) -> None:
        self.step = 0
        self.observed_tool_outputs: list[str] = []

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
        self.step += 1
        if self.step == 1:
            return ModelResponse(
                content="",
                model_id=model_id,
                tool_calls=[
                    ModelToolCall(
                        id="tc_lib_list",
                        name="library.list_documents",
                        arguments={},
                    ),
                    ModelToolCall(
                        id="tc_lib_search",
                        name="library.search",
                        arguments={"query": "arquitectura pgvector", "top_k": 3},
                    ),
                ],
            )
        tool_msgs = [str(m.get("content", "")) for m in messages if m.get("role") == "tool"]
        self.observed_tool_outputs.extend(tool_msgs)
        return ModelResponse(
            content="Encontré la información solicitada en la Biblioteca.",
            model_id=model_id,
        )


def _make_app(tmp_path: Path, *, max_mem_chars: int = 4000) -> Any:
    db_file = tmp_path / "library.db"
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        owner_email="owner@local.ade",
        owner_password="secret-password-123",
        session_secret="test-session-secret",
        sandbox_root=tmp_path / "sandbox",
        agent_memory_max_chars=max_mem_chars,
        enable_lazy_tool_catalog=False,
    )
    return create_app(settings_override=settings)


@pytest.mark.asyncio
async def test_library_upload_pdf_md_search_and_agent_tools(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with TestClient(app) as client:
        assert (
            client.post(
                "/api/v1/auth/login",
                json={"email": "owner@local.ade", "password": "secret-password-123"},
            ).status_code
            == 200
        )
        pid = client.post("/api/v1/projects", json={"name": "Library Project"}).json()["id"]
        ag = client.post(
            f"/api/v1/projects/{pid}/agents",
            json={"slug": "researcher", "name": "Researcher"},
        ).json()
        conv = client.post(
            f"/api/v1/projects/{pid}/conversations",
            json={"type": "direct", "title": "Bib", "agent_ids": [ag["id"]]},
        ).json()

        # Habilitar library.list_documents y library.search para el agente
        for action in ("list_documents", "search"):
            assert (
                client.put(
                    f"/api/v1/projects/{pid}/agents/{ag['id']}/permissions",
                    json={
                        "tool_name": "library",
                        "action_name": action,
                        "policy": PermissionPolicy.ALLOW_AUTO.value,
                    },
                ).status_code
                == 200
            )

        # 1. Subir documento Markdown
        md_content = (
            "# Especificación Técnica\n\n"
            "La arquitectura usa PostgreSQL 18 con pgvector y búsqueda híbrida RRF.\n\n"
            "Los reportes generados se indexan automáticamente."
        ).encode()
        up_md = client.post(
            f"/api/v1/projects/{pid}/library/upload",
            files={"file": ("arquitectura.md", md_content, "text/markdown")},
            data={"title": "Spec Arquitectura"},
        )
        assert up_md.status_code == 201
        md_doc = up_md.json()
        assert md_doc["chunk_count"] >= 1
        assert md_doc["status"] == "indexed"

        # 2. Subir documento PDF real
        pdf_bytes = _build_pdf_bytes_with_text("Contrato SLA uptime 99.95 por ciento")
        up_pdf = client.post(
            f"/api/v1/projects/{pid}/library/upload",
            files={"file": ("sla.pdf", pdf_bytes, "application/pdf")},
        )
        assert up_pdf.status_code == 201
        pdf_doc = up_pdf.json()
        assert pdf_doc["chunk_count"] >= 1

        # 3. Buscar por texto en Biblioteca
        srch_pdf = client.post(
            f"/api/v1/projects/{pid}/library/search",
            json={"query": "uptime 99.95", "top_k": 3},
        )
        assert srch_pdf.status_code == 200
        hits = srch_pdf.json()
        assert len(hits) >= 1
        assert hits[0]["document_id"] == pdf_doc["id"]

        # 4. Probar tools `library.list_documents` y `library.search` en AgentRuntime
        assert (
            client.post(
                f"/api/v1/projects/{pid}/conversations/{conv['id']}/messages",
                json={"content": "Buscá en la biblioteca sobre arquitectura pgvector"},
            ).status_code
            == 201
        )
        gw = _LibraryToolGateway()
        runtime = AgentRuntime(
            settings=app.state.settings,
            secret_vault=SecretVault(TEST_MASTER_KEY),
            model_gateway_override=gw,
        )
        for _ in range(5):
            if not await run_worker_once(
                session_factory=app.state.session_factory,
                runtime=runtime,
                worker_id="lib-worker",
            ):
                break
        assert any("Spec Arquitectura" in out for out in gw.observed_tool_outputs)
        assert any("PostgreSQL 18" in out for out in gw.observed_tool_outputs)

        # 5. Reindex y delete
        re_res = client.post(f"/api/v1/projects/{pid}/library/{md_doc['id']}/reindex")
        assert re_res.status_code == 200
        del_res = client.delete(f"/api/v1/projects/{pid}/library/{pdf_doc['id']}")
        assert del_res.status_code == 204
        docs_after = client.get(f"/api/v1/projects/{pid}/library").json()
        assert [d["id"] for d in docs_after] == [md_doc["id"]]


@pytest.mark.asyncio
async def test_context_builder_promotes_relevant_memory_facts_before_truncation(
    tmp_path: Path,
) -> None:
    app = _make_app(tmp_path, max_mem_chars=95)
    with TestClient(app) as client:
        assert (
            client.post(
                "/api/v1/auth/login",
                json={"email": "owner@local.ade", "password": "secret-password-123"},
            ).status_code
            == 200
        )
        pid = client.post("/api/v1/projects", json={"name": "Mem Rank"}).json()["id"]
        ag = client.post(
            f"/api/v1/projects/{pid}/agents",
            json={"slug": "devops", "name": "DevOps"},
        ).json()
        conv = client.post(
            f"/api/v1/projects/{pid}/conversations",
            json={"type": "direct", "title": "Infra", "agent_ids": [ag["id"]]},
        ).json()

        from app.infrastructure.db.models import AgentProfile, AgentRun, Message

        async with app.state.session_factory() as session:
            session.add_all(
                [
                    AgentMemoryEntry(
                        agent_id=ag["id"],
                        key="alpha_color",
                        content="El tema favorito de UI es azul marino con contraste alto.",
                        status=MemoryEntryStatus.APPROVED.value,
                    ),
                    AgentMemoryEntry(
                        agent_id=ag["id"],
                        key="beta_db",
                        content="La base de staging corre en puerto 5439 local.",
                        status=MemoryEntryStatus.APPROVED.value,
                    ),
                    AgentMemoryEntry(
                        agent_id=ag["id"],
                        key="zeta_k8s",
                        content="El ingress de kubernetes usa cert-manager con letsencrypt.",
                        status=MemoryEntryStatus.APPROVED.value,
                    ),
                ]
            )
            session.add(
                Message(
                    conversation_id=conv["id"],
                    sequence=1,
                    sender_type="user",
                    content="Necesito revisar el ingress de kubernetes y cert-manager.",
                )
            )
            run = AgentRun(
                project_id=pid,
                agent_id=ag["id"],
                conversation_id=conv["id"],
                status="running",
            )
            session.add(run)
            await session.commit()

            agent_row = await session.get(AgentProfile, ag["id"])
            assert agent_row is not None
            built = await build_agent_context(
                session,
                agent=agent_row,
                run=run,
                settings=app.state.settings,
            )

        ctx_text = json.dumps(built.messages, ensure_ascii=False)
        assert "zeta_k8s" in ctx_text
        assert "cert-manager" in ctx_text
