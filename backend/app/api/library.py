from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_app_settings, get_current_user, get_db_session
from app.api.files import _resolve_safe_file_path
from app.api.projects import get_owned_project
from app.core.config import Settings
from app.infrastructure.db.models import LibraryDocument, User
from app.infrastructure.llm.embeddings import EmbeddingClient
from app.runtime.library_service import (
    MAX_LIBRARY_UPLOAD_BYTES,
    SUPPORTED_LIBRARY_EXTENSIONS,
    hybrid_search_library,
    ingest_library_document,
    reindex_library_document,
)

router = APIRouter(prefix="/api/v1/projects/{project_id}/library", tags=["library"])


class LibraryDocumentOut(BaseModel):
    id: str
    project_id: str
    title: str
    source_type: str
    file_path: str | None
    mime_type: str
    byte_size: int
    sha256: str
    chunk_count: int
    status: str
    error_message: str | None
    created_at: datetime
    updated_at: datetime


class LibrarySearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    top_k: int = Field(default=5, ge=1, le=20)


class LibrarySearchHitOut(BaseModel):
    chunk_id: str
    document_id: str
    title: str
    source_type: str
    file_path: str | None
    chunk_index: int
    content: str
    score: float
    lexical_score: float
    vector_score: float


@router.get("", response_model=list[LibraryDocumentOut])
async def list_library_documents(
    project_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> list[LibraryDocumentOut]:
    await get_owned_project(project_id, current_user, session)
    rows = (
        (
            await session.execute(
                select(LibraryDocument)
                .where(LibraryDocument.project_id == project_id)
                .order_by(LibraryDocument.updated_at.desc(), LibraryDocument.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    return [LibraryDocumentOut.model_validate(r, from_attributes=True) for r in rows]


@router.post("/upload", response_model=LibraryDocumentOut, status_code=status.HTTP_201_CREATED)
async def upload_library_document(
    project_id: str,
    file: UploadFile = File(...),
    title: str | None = Form(default=None),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> LibraryDocumentOut:
    await get_owned_project(project_id, current_user, session)
    filename = Path(file.filename or "documento.txt").name
    ext = Path(filename).suffix.lower()
    if ext not in SUPPORTED_LIBRARY_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Extensión '{ext or '(sin extensión)'}' no soportada. "
                f"Permitidas: {', '.join(sorted(SUPPORTED_LIBRARY_EXTENSIONS))}"
            ),
        )
    content_bytes = await file.read(MAX_LIBRARY_UPLOAD_BYTES + 1)
    if len(content_bytes) > MAX_LIBRARY_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail="El archivo supera el límite máximo de 10 MB para la Biblioteca.",
        )

    emb_client = EmbeddingClient(settings)
    doc = await ingest_library_document(
        session,
        project_id=project_id,
        title=(title or "").strip() or filename,
        filename=filename,
        content_bytes=content_bytes,
        mime_type=file.content_type or "text/plain",
        source_type="upload",
        embedding_client=emb_client,
    )
    await session.commit()
    await session.refresh(doc)
    return LibraryDocumentOut.model_validate(doc, from_attributes=True)


@router.post("/search", response_model=list[LibrarySearchHitOut])
async def search_library(
    project_id: str,
    payload: LibrarySearchRequest,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> list[LibrarySearchHitOut]:
    await get_owned_project(project_id, current_user, session)
    emb_client = EmbeddingClient(settings)
    hits: list[dict[str, Any]] = await hybrid_search_library(
        session,
        project_id=project_id,
        query=payload.query,
        top_k=payload.top_k,
        embedding_client=emb_client,
    )
    return [LibrarySearchHitOut.model_validate(h) for h in hits]


@router.post("/{doc_id}/reindex", response_model=LibraryDocumentOut)
async def reindex_library_doc(
    project_id: str,
    doc_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> LibraryDocumentOut:
    await get_owned_project(project_id, current_user, session)
    doc = await session.get(LibraryDocument, doc_id)
    if doc is None or doc.project_id != project_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Documento no encontrado en la Biblioteca"
        )
    content_bytes: bytes | None = None
    if doc.file_path:
        try:
            target_path, _ = _resolve_safe_file_path(settings.sandbox_root, doc.file_path)
            if target_path.is_file():
                content_bytes = target_path.read_bytes()
        except HTTPException:
            content_bytes = None
    emb_client = EmbeddingClient(settings)
    updated = await reindex_library_document(
        session, doc=doc, content_bytes=content_bytes, embedding_client=emb_client
    )
    await session.commit()
    await session.refresh(updated)
    return LibraryDocumentOut.model_validate(updated, from_attributes=True)


@router.delete("/{doc_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_library_doc(
    project_id: str,
    doc_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> None:
    await get_owned_project(project_id, current_user, session)
    doc = await session.get(LibraryDocument, doc_id)
    if doc is None or doc.project_id != project_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Documento no encontrado en la Biblioteca"
        )
    await session.delete(doc)
    await session.commit()
