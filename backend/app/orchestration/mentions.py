from __future__ import annotations

import re

# Captura @slug cuando no está precedido por un carácter alfanumérico (evita emails como a@b.com)
_MENTION_RE = re.compile(r"(?<![A-Za-z0-9._%+-])@([a-zA-Z0-9][a-zA-Z0-9_-]{1,62})\b")


def extract_mentions(content: str) -> list[str]:
    """Extrae slugs mencionados con `@slug` en orden de aparición, sin duplicados."""
    seen: set[str] = set()
    ordered: list[str] = []
    for match in _MENTION_RE.finditer(content):
        slug = match.group(1).lower()
        if slug not in seen:
            seen.add(slug)
            ordered.append(slug)
    return ordered
