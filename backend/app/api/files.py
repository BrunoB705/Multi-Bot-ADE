from __future__ import annotations

import mimetypes
import os
import re
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_app_settings, get_current_user, get_db_session
from app.api.projects import get_owned_project
from app.core.config import Settings
from app.infrastructure.db.models import User

router = APIRouter(prefix="/api/v1/projects/{project_id}/files", tags=["files"])

# Directorios internos de infraestructura o dependencias que no son archivos/reportes del usuario.
INTERNAL_SANDBOX_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        ".pnpm-store",
        "node_modules",
        ".venv",
        "__pycache__",
        ".next",
        "repos",
        "worktrees",
    }
)

TEXT_PREVIEW_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".md",
        ".markdown",
        ".html",
        ".htm",
        ".txt",
        ".json",
        ".csv",
        ".log",
        ".yaml",
        ".yml",
        ".xml",
        ".svg",
    }
)

MAX_PREVIEW_BYTES = 512_000
INSTRUCTIONS_DIR_NAME = "instrucciones"
INSTRUCTION_EXTENSIONS: frozenset[str] = frozenset({".md", ".markdown"})


class SandboxFileItem(BaseModel):
    path: str
    name: str
    directory: str
    extension: str
    size_bytes: int
    modified_at: datetime
    previewable: bool
    is_report: bool
    is_instruction: bool = False


class SandboxFileContentOut(BaseModel):
    path: str
    name: str
    extension: str
    size_bytes: int
    modified_at: datetime
    content: str
    truncated: bool


def _is_hidden_or_internal(rel_parts: tuple[str, ...]) -> bool:
    for part in rel_parts:
        if part in INTERNAL_SANDBOX_DIRS or part.startswith("."):
            return True
    return False


def _resolve_safe_file_path(root: Path, raw_path: str) -> tuple[Path, str]:
    clean = raw_path.strip().replace("\\", "/").lstrip("/")
    if not clean:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="La ruta del archivo es obligatoria",
        )
    resolved_root = root.resolve()
    candidate = (resolved_root / clean).resolve()
    if resolved_root not in candidate.parents:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Ruta fuera del sandbox permitido",
        )
    rel_parts = candidate.relative_to(resolved_root).parts
    if _is_hidden_or_internal(rel_parts):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No se permite acceder a directorios internos",
        )
    return candidate, candidate.relative_to(resolved_root).as_posix()


@router.get("", response_model=list[SandboxFileItem])
async def list_sandbox_files(
    project_id: str,
    folder: str | None = Query(default=None, max_length=120),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> list[SandboxFileItem]:
    """Lista los archivos/reportes en `sandbox_root`, excluyendo directorios internos."""
    await get_owned_project(project_id, current_user, session)
    root = settings.sandbox_root.resolve()
    if not root.exists() or not root.is_dir():
        return []

    folder_prefix = ""
    if folder and folder.strip():
        folder_prefix = folder.strip().replace("\\", "/").strip("/") + "/"

    items: list[SandboxFileItem] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(
            d for d in dirnames if d not in INTERNAL_SANDBOX_DIRS and not d.startswith(".")
        )
        for fname in sorted(filenames):
            if fname.startswith("."):
                continue
            fpath = Path(dirpath) / fname
            try:
                resolved_file = fpath.resolve()
                if root not in resolved_file.parents or not resolved_file.is_file():
                    continue
                rel_posix = resolved_file.relative_to(root).as_posix()
                if _is_hidden_or_internal(resolved_file.relative_to(root).parts):
                    continue
                if folder_prefix and not rel_posix.startswith(folder_prefix):
                    continue
                stat = resolved_file.stat()
            except OSError:
                continue

            ext = resolved_file.suffix.lower()
            parent_rel = resolved_file.parent.relative_to(root).as_posix()
            items.append(
                SandboxFileItem(
                    path=rel_posix,
                    name=fname,
                    directory="" if parent_rel == "." else parent_rel,
                    extension=ext,
                    size_bytes=stat.st_size,
                    modified_at=datetime.fromtimestamp(stat.st_mtime, tz=UTC),
                    previewable=ext in TEXT_PREVIEW_EXTENSIONS,
                    is_report=rel_posix.startswith("reports/") or rel_posix.startswith("drafts/"),
                    is_instruction=rel_posix.startswith(f"{INSTRUCTIONS_DIR_NAME}/"),
                )
            )

    items.sort(key=lambda item: (-item.modified_at.timestamp(), item.path.lower()))
    return items


@router.get("/content", response_model=SandboxFileContentOut)
async def read_sandbox_file_content(
    project_id: str,
    path: str = Query(min_length=1, max_length=512),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> SandboxFileContentOut:
    """Devuelve el contenido textual de un archivo/reporte para previsualizarlo."""
    await get_owned_project(project_id, current_user, session)
    root = settings.sandbox_root.resolve()
    target, rel_posix = _resolve_safe_file_path(root, path)
    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Archivo no encontrado")

    stat = target.stat()
    raw = target.read_bytes()
    truncated = len(raw) > MAX_PREVIEW_BYTES
    snippet = raw[:MAX_PREVIEW_BYTES]
    if b"\x00" in snippet:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="El archivo es binario y no se puede previsualizar.",
        )

    text = snippet.decode("utf-8", errors="replace")
    return SandboxFileContentOut(
        path=rel_posix,
        name=target.name,
        extension=target.suffix.lower(),
        size_bytes=stat.st_size,
        modified_at=datetime.fromtimestamp(stat.st_mtime, tz=UTC),
        content=text,
        truncated=truncated,
    )


@router.get("/download")
async def download_sandbox_file(
    project_id: str,
    path: str = Query(min_length=1, max_length=512),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> FileResponse:
    """Descarga un archivo o reporte generado del sandbox."""
    await get_owned_project(project_id, current_user, session)
    root = settings.sandbox_root.resolve()
    target, _ = _resolve_safe_file_path(root, path)
    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Archivo no encontrado")

    media_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
    return FileResponse(path=target, media_type=media_type, filename=target.name)


MAX_UPLOAD_BYTES = 15 * 1024 * 1024
_SAFE_FILENAME_RE = re.compile(r"[^a-zA-Z0-9._-]+")
_SAFE_FOLDER_RE = re.compile(r"[^a-zA-Z0-9_-]+")


@router.post("/upload", response_model=SandboxFileItem, status_code=status.HTTP_201_CREATED)
async def upload_sandbox_file(
    project_id: str,
    file: UploadFile = File(...),
    conversation_id: str | None = Form(default=None),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> SandboxFileItem:
    """Sube un archivo adjunto (hasta 15 MB) a `sandbox_root/uploads/<conv>/`."""
    await get_owned_project(project_id, current_user, session)
    raw_bytes = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(raw_bytes) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail="El archivo supera el límite de 15 MB.",
        )

    raw_name = Path(file.filename or "archivo").name
    safe_name = _SAFE_FILENAME_RE.sub("_", raw_name).strip("._") or "archivo"
    safe_folder = _SAFE_FOLDER_RE.sub("", (conversation_id or "general").strip()) or "general"
    unique_name = f"{uuid4().hex[:8]}_{safe_name}"

    root = settings.sandbox_root.resolve()
    dest_dir = (root / "uploads" / safe_folder).resolve()
    if root not in dest_dir.parents:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Ruta inválida")
    dest_dir.mkdir(parents=True, exist_ok=True)
    target = dest_dir / unique_name
    target.write_bytes(raw_bytes)

    rel_posix = target.relative_to(root).as_posix()
    ext = target.suffix.lower()
    stat = target.stat()
    return SandboxFileItem(
        path=rel_posix,
        name=safe_name,
        directory=f"uploads/{safe_folder}",
        extension=ext,
        size_bytes=stat.st_size,
        modified_at=datetime.fromtimestamp(stat.st_mtime, tz=UTC),
        previewable=ext in TEXT_PREVIEW_EXTENSIONS,
        is_report=False,
    )


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
async def delete_sandbox_file(
    project_id: str,
    path: str = Query(min_length=1, max_length=512),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
) -> None:
    """Elimina un archivo o reporte generado del sandbox."""
    await get_owned_project(project_id, current_user, session)
    root = settings.sandbox_root.resolve()
    target, _ = _resolve_safe_file_path(root, path)
    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Archivo no encontrado")
    target.unlink()
