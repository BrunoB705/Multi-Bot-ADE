from __future__ import annotations

import hashlib
import io
import re
import unicodedata
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from pypdf import PdfReader
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import generate_uuidv7
from app.infrastructure.db.models import AgentMemoryEntry, LibraryChunk, LibraryDocument
from app.infrastructure.llm.embeddings import EmbeddingClient, cosine_similarity

SUPPORTED_LIBRARY_EXTENSIONS: frozenset[str] = frozenset(
    {".md", ".markdown", ".txt", ".pdf", ".json", ".csv", ".html", ".htm"}
)
MAX_LIBRARY_UPLOAD_BYTES = 10 * 1024 * 1024

_WORD_RE = re.compile(r"[a-z0-9]+", re.IGNORECASE)
_SCRIPT_STYLE_RE = re.compile(r"<(?:script|style)\b[^>]*>.*?</(?:script|style)>", re.DOTALL | re.I)
_HTML_TAG_RE = re.compile(r"<[^>]+>")


def _strip_accents(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


def _tokenize_norm(text: str) -> list[str]:
    norm = _strip_accents((text or "").lower())
    return [tok for tok in _WORD_RE.findall(norm) if len(tok) >= 2]


def _lexical_score(query: str, target_text: str) -> float:
    q_norm = _strip_accents((query or "").lower()).strip()
    if not q_norm:
        return 0.0
    q_tokens = set(_tokenize_norm(q_norm))
    if not q_tokens:
        return 0.0
    t_norm = _strip_accents((target_text or "").lower())
    t_tokens = set(_tokenize_norm(t_norm))
    overlap = len(q_tokens & t_tokens)
    if overlap == 0 and q_norm not in t_norm:
        return 0.0
    score = overlap / max(1, len(q_tokens))
    if len(q_norm) >= 4 and q_norm in t_norm:
        score += 0.5
    return score


def extract_text_from_bytes(filename: str, content: bytes) -> str:
    """Extrae texto legible desde `.pdf`, `.html` o archivos de texto plano/Markdown/JSON."""
    ext = Path(filename or "").suffix.lower()
    if ext == ".pdf":
        reader = PdfReader(io.BytesIO(content))
        pages = [(page.extract_text() or "").strip() for page in reader.pages]
        return "\n\n".join(p for p in pages if p)

    raw_text = content.decode("utf-8", errors="replace")
    if ext in (".html", ".htm"):
        cleaned = _SCRIPT_STYLE_RE.sub(" ", raw_text)
        cleaned = _HTML_TAG_RE.sub(" ", cleaned)
        return re.sub(r"\s+", " ", cleaned).strip()
    return raw_text.strip()


def chunk_text(
    text: str,
    *,
    chunk_size: int = 800,
    overlap: int = 120,
) -> list[str]:
    """Divide texto en fragmentos respetando párrafos y solapamiento entre cortes."""
    cleaned = (text or "").strip()
    if not cleaned:
        return []
    paragraphs = [p.strip() for p in re.split(r"\n{2,}", cleaned) if p.strip()]
    chunks: list[str] = []
    current = ""

    def _push_chunk(val: str) -> None:
        v = val.strip()
        if v:
            chunks.append(v)

    for para in paragraphs:
        if len(para) > chunk_size:
            if current:
                _push_chunk(current)
                current = ""
            start = 0
            step = max(100, chunk_size - overlap)
            while start < len(para):
                _push_chunk(para[start : start + chunk_size])
                if start + chunk_size >= len(para):
                    break
                start += step
            continue

        candidate = f"{current}\n\n{para}".strip() if current else para
        if len(candidate) <= chunk_size:
            current = candidate
        else:
            _push_chunk(current)
            tail = current[-overlap:].strip() if overlap > 0 and len(current) > overlap else ""
            combined = f"{tail}\n\n{para}".strip() if tail else para
            current = combined if len(combined) <= chunk_size else para

    if current:
        _push_chunk(current)
    return chunks


async def ingest_library_document(
    session: AsyncSession,
    *,
    project_id: str,
    title: str,
    filename: str,
    content_bytes: bytes,
    mime_type: str = "text/plain",
    source_type: str = "upload",
    file_path: str | None = None,
    embedding_client: EmbeddingClient | None = None,
) -> LibraryDocument:
    """Extrae texto, fragmenta, calcula embeddings opcionales e indexa en la Biblioteca."""
    if file_path and source_type == "report":
        existing_rows = (
            (
                await session.execute(
                    select(LibraryDocument).where(
                        LibraryDocument.project_id == project_id,
                        LibraryDocument.source_type == "report",
                        LibraryDocument.file_path == file_path,
                    )
                )
            )
            .scalars()
            .all()
        )
        for old_doc in existing_rows:
            await session.delete(old_doc)
        await session.flush()

    digest = hashlib.sha256(content_bytes).hexdigest()
    doc = LibraryDocument(
        id=generate_uuidv7(),
        project_id=project_id,
        title=(title or filename or "Documento")[:240],
        source_type=source_type,
        file_path=file_path,
        mime_type=(mime_type or "text/plain")[:120],
        byte_size=len(content_bytes),
        sha256=digest,
        chunk_count=0,
        status="pending",
    )
    session.add(doc)
    await session.flush()

    try:
        extracted = extract_text_from_bytes(filename, content_bytes)
        pieces = chunk_text(extracted)
        if not pieces:
            doc.status = "indexed"
            doc.chunk_count = 0
            await session.flush()
            return doc

        embeddings: list[list[float]] | None = None
        if embedding_client is not None and embedding_client.is_configured:
            embeddings = await embedding_client.embed_texts(pieces)

        for idx, piece in enumerate(pieces):
            vec = embeddings[idx] if embeddings and idx < len(embeddings) else None
            session.add(
                LibraryChunk(
                    id=generate_uuidv7(),
                    document_id=doc.id,
                    project_id=project_id,
                    chunk_index=idx,
                    content=piece,
                    token_estimate=max(1, len(piece) // 4),
                    embedding_json=vec,
                )
            )
        doc.chunk_count = len(pieces)
        doc.status = "indexed"
        doc.error_message = None
    except Exception as exc:
        doc.status = "failed"
        doc.error_message = str(exc)[:1000]
    await session.flush()
    return doc


async def reindex_library_document(
    session: AsyncSession,
    *,
    doc: LibraryDocument,
    content_bytes: bytes | None = None,
    embedding_client: EmbeddingClient | None = None,
) -> LibraryDocument:
    """Re-calcula chunks (si hay `content_bytes`) o embeddings sobre chunks existentes."""
    if content_bytes is not None:
        extracted = extract_text_from_bytes(doc.file_path or doc.title, content_bytes)
        pieces = chunk_text(extracted)
        await session.execute(delete(LibraryChunk).where(LibraryChunk.document_id == doc.id))
        embeddings = (
            await embedding_client.embed_texts(pieces)
            if embedding_client and embedding_client.is_configured and pieces
            else None
        )
        for idx, piece in enumerate(pieces):
            vec = embeddings[idx] if embeddings and idx < len(embeddings) else None
            session.add(
                LibraryChunk(
                    id=generate_uuidv7(),
                    document_id=doc.id,
                    project_id=doc.project_id,
                    chunk_index=idx,
                    content=piece,
                    token_estimate=max(1, len(piece) // 4),
                    embedding_json=vec,
                )
            )
        doc.byte_size = len(content_bytes)
        doc.sha256 = hashlib.sha256(content_bytes).hexdigest()
        doc.chunk_count = len(pieces)
        doc.status = "indexed"
        doc.error_message = None
        await session.flush()
        return doc

    chunks = list(
        (
            await session.execute(
                select(LibraryChunk)
                .where(LibraryChunk.document_id == doc.id)
                .order_by(LibraryChunk.chunk_index.asc())
            )
        )
        .scalars()
        .all()
    )
    if chunks and embedding_client and embedding_client.is_configured:
        embeddings = await embedding_client.embed_texts([c.content for c in chunks])
        if embeddings:
            for c, vec in zip(chunks, embeddings, strict=True):
                c.embedding_json = vec
    doc.status = "indexed"
    await session.flush()
    return doc


async def hybrid_search_library(
    session: AsyncSession,
    *,
    project_id: str,
    query: str,
    top_k: int = 5,
    embedding_client: EmbeddingClient | None = None,
    query_embedding: Sequence[float] | None = None,
) -> list[dict[str, Any]]:
    """Búsqueda híbrida (léxica + vectorial con Reciprocal Rank Fusion)."""
    clean_query = (query or "").strip()
    if not clean_query:
        return []
    top_k = max(1, min(int(top_k), 20))

    rows = (
        await session.execute(
            select(LibraryChunk, LibraryDocument)
            .join(LibraryDocument, LibraryChunk.document_id == LibraryDocument.id)
            .where(LibraryChunk.project_id == project_id)
        )
    ).all()
    if not rows:
        return []

    q_vec = list(query_embedding) if query_embedding else None
    if q_vec is None and embedding_client is not None and embedding_client.is_configured:
        has_any_vec = any(chunk.embedding_json for chunk, _ in rows)
        if has_any_vec:
            embs = await embedding_client.embed_texts([clean_query])
            if embs:
                q_vec = embs[0]

    lex_scored: list[tuple[float, LibraryChunk, LibraryDocument]] = []
    vec_scored: list[tuple[float, LibraryChunk, LibraryDocument]] = []

    for chunk, doc in rows:
        lex = _lexical_score(clean_query, f"{doc.title}\n{chunk.content}")
        if lex > 0:
            lex_scored.append((lex, chunk, doc))
        if q_vec and chunk.embedding_json:
            sim = cosine_similarity(q_vec, chunk.embedding_json)
            if sim > 0.15:
                vec_scored.append((sim, chunk, doc))

    lex_scored.sort(key=lambda item: item[0], reverse=True)
    vec_scored.sort(key=lambda item: item[0], reverse=True)

    rrf_scores: dict[str, float] = {}
    meta_by_chunk: dict[str, tuple[LibraryChunk, LibraryDocument, float, float]] = {}

    for rank, (lex, chunk, doc) in enumerate(lex_scored, start=1):
        rrf_scores[chunk.id] = rrf_scores.get(chunk.id, 0.0) + (1.0 / (60.0 + rank))
        meta_by_chunk[chunk.id] = (chunk, doc, lex, 0.0)

    for rank, (sim, chunk, doc) in enumerate(vec_scored, start=1):
        rrf_scores[chunk.id] = rrf_scores.get(chunk.id, 0.0) + (1.0 / (60.0 + rank))
        prev = meta_by_chunk.get(chunk.id)
        prev_lex = prev[2] if prev else 0.0
        meta_by_chunk[chunk.id] = (chunk, doc, prev_lex, sim)

    ranked_ids = sorted(rrf_scores.keys(), key=lambda cid: rrf_scores[cid], reverse=True)[:top_k]
    results: list[dict[str, Any]] = []
    for cid in ranked_ids:
        chunk, doc, lex, sim = meta_by_chunk[cid]
        results.append(
            {
                "chunk_id": chunk.id,
                "document_id": doc.id,
                "title": doc.title,
                "source_type": doc.source_type,
                "file_path": doc.file_path,
                "chunk_index": chunk.chunk_index,
                "content": chunk.content,
                "score": round(rrf_scores[cid], 6),
                "lexical_score": round(lex, 4),
                "vector_score": round(sim, 4),
            }
        )
    return results


def rank_memory_entries_hybrid(
    entries: Sequence[AgentMemoryEntry],
    query: str,
    *,
    query_embedding: Sequence[float] | None = None,
) -> list[AgentMemoryEntry]:
    """Reordena memoria promoviendo hechos relevantes; preserva orden si no hay coincidencias."""
    items = list(entries)
    clean_query = (query or "").strip()
    if not items or not clean_query:
        return items

    scored: list[tuple[float, int, AgentMemoryEntry]] = []
    any_positive = False
    for idx, entry in enumerate(items):
        lex = _lexical_score(clean_query, f"{entry.key} {entry.content}")
        vec = (
            cosine_similarity(query_embedding, entry.embedding_json)
            if query_embedding and entry.embedding_json
            else 0.0
        )
        total = lex + (max(0.0, vec) * 1.2)
        if total > 0:
            any_positive = True
        scored.append((total, idx, entry))

    if not any_positive:
        return items
    scored.sort(key=lambda t: (-t[0], t[1]))
    return [t[2] for t in scored]
