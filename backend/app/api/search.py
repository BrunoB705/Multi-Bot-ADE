from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db_session
from app.infrastructure.db.models import (
    AgentWorktree,
    BoardNote,
    Conversation,
    ConversationMemory,
    Message,
    Project,
    User,
)

router = APIRouter(prefix="/api/v1/search", tags=["search"])


@router.get("")
async def global_search(
    q: str = Query(min_length=1, max_length=200),
    project_id: str | None = Query(default=None),
    limit: int = Query(default=25, ge=1, le=50),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Búsqueda global en mensajes, salas, memorias, notas de board y resúmenes de worktrees."""
    query_clean = q.strip()
    if not query_clean:
        return {"query": "", "results": []}

    proj_stmt = select(Project).where(Project.owner_user_id == current_user.id)
    if project_id:
        proj_stmt = proj_stmt.where(Project.id == project_id)
    projects = (await session.execute(proj_stmt)).scalars().all()
    if not projects:
        return {"query": query_clean, "results": []}

    project_ids = [p.id for p in projects]
    project_names = {p.id: p.name for p in projects}
    pattern = f"%{query_clean}%"
    per_kind = max(5, limit // 3)

    results: list[dict[str, Any]] = []

    # 1. Conversaciones (título o resumen histórico)
    convs = (
        await session.execute(
            select(Conversation)
            .where(
                Conversation.project_id.in_(project_ids),
                or_(
                    Conversation.title.ilike(pattern),
                    Conversation.summary_text.ilike(pattern),
                    Conversation.instructions.ilike(pattern),
                ),
            )
            .order_by(Conversation.created_at.desc())
            .limit(per_kind)
        )
    ).scalars().all()
    for c in convs:
        snippet = (c.summary_text or c.instructions or c.title)[:220]
        results.append(
            {
                "kind": "conversation",
                "id": c.id,
                "project_id": c.project_id,
                "project_name": project_names.get(c.project_id, ""),
                "conversation_id": c.id,
                "title": c.title,
                "snippet": snippet,
                "created_at": c.created_at.isoformat(),
            }
        )

    # 2. Mensajes de chat
    msg_rows = (
        await session.execute(
            select(Message, Conversation)
            .join(Conversation, Message.conversation_id == Conversation.id)
            .where(
                Conversation.project_id.in_(project_ids),
                Message.content.ilike(pattern),
            )
            .order_by(Message.created_at.desc())
            .limit(per_kind)
        )
    ).all()
    for msg, conv in msg_rows:
        results.append(
            {
                "kind": "message",
                "id": msg.id,
                "project_id": conv.project_id,
                "project_name": project_names.get(conv.project_id, ""),
                "conversation_id": conv.id,
                "title": f"{conv.title} (#{msg.sequence or 0})",
                "snippet": msg.content[:220],
                "created_at": msg.created_at.isoformat(),
            }
        )

    # 3. Memorias compartidas de sala
    mem_rows = (
        await session.execute(
            select(ConversationMemory, Conversation)
            .join(Conversation, ConversationMemory.conversation_id == Conversation.id)
            .where(
                Conversation.project_id.in_(project_ids),
                ConversationMemory.content.ilike(pattern),
            )
            .order_by(ConversationMemory.created_at.desc())
            .limit(per_kind)
        )
    ).all()
    for mem, conv in mem_rows:
        results.append(
            {
                "kind": "room_memory",
                "id": mem.id,
                "project_id": conv.project_id,
                "project_name": project_names.get(conv.project_id, ""),
                "conversation_id": conv.id,
                "title": f"Memoria en {conv.title}",
                "snippet": mem.content[:220],
                "created_at": mem.created_at.isoformat(),
            }
        )

    # 4. Notas del Board (decisiones, findings, blockers)
    notes = (
        await session.execute(
            select(BoardNote)
            .where(
                BoardNote.project_id.in_(project_ids),
                or_(BoardNote.title.ilike(pattern), BoardNote.content.ilike(pattern)),
            )
            .order_by(BoardNote.created_at.desc())
            .limit(per_kind)
        )
    ).scalars().all()
    for n in notes:
        results.append(
            {
                "kind": "board_note",
                "id": n.id,
                "project_id": n.project_id,
                "project_name": project_names.get(n.project_id, ""),
                "conversation_id": None,
                "title": f"[{n.kind}] {n.title}",
                "snippet": n.content[:220],
                "created_at": n.created_at.isoformat(),
            }
        )

    # 5. Resúmenes de Worktrees Git
    wts = (
        await session.execute(
            select(AgentWorktree)
            .where(
                AgentWorktree.project_id.in_(project_ids),
                or_(
                    AgentWorktree.branch_name.ilike(pattern),
                    AgentWorktree.change_summary.ilike(pattern),
                ),
            )
            .order_by(AgentWorktree.updated_at.desc())
            .limit(per_kind)
        )
    ).scalars().all()
    for w in wts:
        results.append(
            {
                "kind": "worktree",
                "id": w.id,
                "project_id": w.project_id,
                "project_name": project_names.get(w.project_id, ""),
                "conversation_id": w.conversation_id,
                "title": f"Worktree {w.branch_name} ({w.status})",
                "snippet": (w.change_summary or w.diff_stat or w.branch_name)[:220],
                "created_at": w.updated_at.isoformat(),
            }
        )

    results.sort(key=lambda item: item["created_at"], reverse=True)
    return {"query": query_clean, "results": results[:limit]}
