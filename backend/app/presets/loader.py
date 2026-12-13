from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

SKILLS_DIR = Path(__file__).resolve().parent / "skills"


@dataclass(frozen=True, slots=True)
class AgentPreset:
    slug: str
    name: str
    description: str
    system_instructions: str
    recommended_tools: tuple[str, ...]
    skill_filename: str


def _parse_skill_markdown(raw: str, filename: str) -> AgentPreset:
    text = raw.replace("\r\n", "\n").strip()
    meta: dict[str, str] = {}
    body = text

    if text.startswith("---\n"):
        end_idx = text.find("\n---\n", 4)
        if end_idx != -1:
            header_block = text[4:end_idx]
            body = text[end_idx + 5 :].strip()
            for line in header_block.splitlines():
                stripped = line.strip()
                if not stripped or stripped.startswith("#") or ":" not in stripped:
                    continue
                key, value = stripped.split(":", 1)
                meta[key.strip().lower()] = value.strip().strip('"').strip("'")

    slug = meta.get("slug") or filename.removesuffix(".SKILL.md").lower()
    name = meta.get("name") or slug.capitalize()
    description = meta.get("description") or ""
    raw_tools = meta.get("recommended_tools", "")
    recommended_tools = tuple(
        t.strip() for t in raw_tools.split(",") if t.strip()
    )

    return AgentPreset(
        slug=slug,
        name=name,
        description=description,
        system_instructions=body,
        recommended_tools=recommended_tools,
        skill_filename=filename,
    )


@lru_cache(maxsize=1)
def list_agent_presets() -> tuple[AgentPreset, ...]:
    if not SKILLS_DIR.exists():
        return ()
    presets: list[AgentPreset] = []
    for path in sorted(SKILLS_DIR.glob("*.SKILL.md")):
        presets.append(_parse_skill_markdown(path.read_text(encoding="utf-8"), path.name))
    return tuple(presets)
