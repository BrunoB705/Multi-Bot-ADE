from __future__ import annotations

import re

# Captura @slug cuando no está precedido por un carácter alfanumérico (evita emails como a@b.com)
_MENTION_RE = re.compile(r"(?<![A-Za-z0-9._%+-])@([a-zA-Z0-9][a-zA-Z0-9_-]{1,62})\b")
_FENCED_CODE_RE = re.compile(r"```[\s\S]*?```")
_INLINE_CODE_RE = re.compile(r"`[^`\n]+`")


def _strip_code_blocks(content: str) -> str:
    """Remueve bloques de código Markdown para evitar falsas @menciones en snippets."""
    without_fenced = _FENCED_CODE_RE.sub(" ", content)
    return _INLINE_CODE_RE.sub(" ", without_fenced)


def extract_mentions(content: str, *, ignore_code_blocks: bool = False) -> list[str]:
    """Extrae slugs mencionados con `@slug` en orden de aparición, sin duplicados."""
    text = _strip_code_blocks(content) if ignore_code_blocks else content
    seen: set[str] = set()
    ordered: list[str] = []
    for match in _MENTION_RE.finditer(text):
        slug = match.group(1).lower()
        if slug not in seen:
            seen.add(slug)
            ordered.append(slug)
    return ordered
