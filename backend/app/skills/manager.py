"""Parseo e importación de Skills modulares (`SKILL.md`) desde texto, sandbox o GitHub."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

MAX_SKILL_BYTES = 131_072  # 128 KB
_SLUG_INVALID_RE = re.compile(r"[^a-z0-9_-]+")
_GITHUB_BLOB_RE = re.compile(
    r"^https?://github\.com/([^/]+)/([^/]+)/blob/([^/]+)/(.+)$",
    re.IGNORECASE,
)


class SkillImportError(ValueError):
    """Error controlado al parsear o importar una Skill."""


@dataclass(frozen=True, slots=True)
class ParsedSkill:
    slug: str
    name: str
    description: str
    content_md: str
    metadata: dict[str, Any] = field(default_factory=dict)


def normalize_skill_slug(raw: str) -> str:
    cleaned = _SLUG_INVALID_RE.sub("-", (raw or "").strip().lower()).strip("-_")
    if not cleaned:
        raise SkillImportError("El slug de la skill no puede quedar vacío")
    return cleaned[:80]


def parse_skill_markdown(
    raw_md: str,
    *,
    fallback_slug: str | None = None,
    fallback_name: str | None = None,
) -> ParsedSkill:
    """Extrae frontmatter YAML simple + cuerpo Markdown de un archivo `SKILL.md`."""
    text = (raw_md or "").replace("\r\n", "\n").strip()
    if not text:
        raise SkillImportError("El contenido Markdown de la skill está vacío")

    meta: dict[str, str] = {}
    body = text
    if text.startswith("---\n"):
        end_idx = text.find("\n---\n", 4)
        if end_idx != -1:
            header = text[4:end_idx]
            body = text[end_idx + 5 :].strip()
            for line in header.splitlines():
                stripped = line.strip()
                if not stripped or stripped.startswith("#") or ":" not in stripped:
                    continue
                key, value = stripped.split(":", 1)
                meta[key.strip().lower()] = value.strip().strip('"').strip("'")

    # Si no hay frontmatter, intentar tomar el primer título `# ...` como nombre.
    heading_title = ""
    for line in body.splitlines():
        s = line.strip()
        if s.startswith("# "):
            heading_title = s[2:].strip()
            break

    raw_slug = (
        meta.get("slug") or meta.get("name") or fallback_slug or heading_title or "custom-skill"
    )
    slug = normalize_skill_slug(raw_slug)
    name = (meta.get("name") or fallback_name or heading_title or slug).strip()[:160]
    description = (meta.get("description") or "").strip()[:1000]
    extra_meta: dict[str, Any] = {
        k: v for k, v in meta.items() if k not in ("slug", "name", "description")
    }
    return ParsedSkill(
        slug=slug,
        name=name,
        description=description,
        content_md=body or text,
        metadata=extra_meta,
    )


def normalize_github_raw_url(url: str) -> str:
    """Convierte URLs `github.com/.../blob/...` a `raw.githubusercontent.com/...`."""
    clean = (url or "").strip()
    parsed = urlparse(clean)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise SkillImportError("URL inválida: debe usar http:// o https://")
    m = _GITHUB_BLOB_RE.match(clean)
    if m:
        owner, repo, ref, path = m.groups()
        return f"https://raw.githubusercontent.com/{owner}/{repo}/{ref}/{path}"
    return clean


async def fetch_skill_from_url(
    url: str,
    *,
    http_transport: httpx.AsyncBaseTransport | None = None,
    max_bytes: int = MAX_SKILL_BYTES,
) -> tuple[str, str]:
    """Descarga un `SKILL.md` remoto y devuelve `(resolved_url, markdown_text)`."""
    resolved_url = normalize_github_raw_url(url)
    client_kwargs: dict[str, Any] = {"timeout": 12.0, "follow_redirects": True}
    if http_transport is not None:
        client_kwargs["transport"] = http_transport
    try:
        async with httpx.AsyncClient(**client_kwargs) as client:
            resp = await client.get(resolved_url)
            resp.raise_for_status()
            raw = resp.content
    except Exception as exc:
        raise SkillImportError(
            f"No se pudo descargar la skill desde {resolved_url}: {exc}"
        ) from exc

    if len(raw) > max_bytes:
        raise SkillImportError(f"La skill supera el máximo permitido ({max_bytes} bytes)")
    return resolved_url, raw.decode("utf-8", errors="replace")


def load_skill_from_sandbox(
    sandbox_root: Path,
    relative_path: str,
    *,
    max_bytes: int = MAX_SKILL_BYTES,
) -> str:
    """Lee un archivo `.md` dentro de `sandbox_root` bloqueando path traversal."""
    clean = (relative_path or "").strip().replace("\\", "/").lstrip("/")
    if not clean:
        raise SkillImportError("Debés indicar una ruta relativa dentro del sandbox")
    root = sandbox_root.resolve()
    target = (root / clean).resolve()
    if root not in target.parents:
        raise SkillImportError("Ruta fuera del sandbox permitido")
    if not target.exists() or not target.is_file():
        raise SkillImportError(f"Archivo no encontrado en sandbox: {clean}")
    if target.stat().st_size > max_bytes:
        raise SkillImportError(f"El archivo supera el máximo permitido ({max_bytes} bytes)")
    return target.read_text(encoding="utf-8")
