from __future__ import annotations

from pathlib import Path

from app.core.config import Settings
from app.domain.enums import (
    ConversationChatMode,
    ConversationType,
    MessageSenderType,
    MessageType,
    ParticipantType,
    RunTriggerType,
)
from app.infrastructure.db.models import (
    AgentProfile,
    AgentRun,
    Conversation,
    ConversationMemory,
    ConversationParticipant,
    Message,
    Project,
    Task,
    User,
)
from app.infrastructure.db.session import (
    create_engine_from_settings,
    create_session_factory,
    init_db_schema,
)
from app.runtime.context_builder import build_agent_context
from tests.helpers import TEST_MASTER_KEY


async def test_context_builder_immutable_system_prompt_siblings_and_referenced(
    tmp_path: Path,
) -> None:
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{(tmp_path / 'ctx.db').as_posix()}",
        conversation_recent_messages_limit=3,
        conversation_history_max_chars=4000,
    )
    engine = create_engine_from_settings(settings)
    await init_db_schema(engine)
    sf = create_session_factory(engine)

    async with sf() as session:
        user = User(email="ctx@test.ade", display_name="Owner", password_hash="x")
        session.add(user)
        await session.flush()
        proj = Project(owner_user_id=user.id, name="CtxProj")
        session.add(proj)
        await session.flush()

        be = AgentProfile(
            project_id=proj.id,
            slug="backend",
            name="Backend",
            description="APIs",
            system_instructions="Usá FastAPI.",
        )
        fe = AgentProfile(
            project_id=proj.id,
            slug="frontend",
            name="Frontend",
            description="React",
        )
        session.add_all([be, fe])
        await session.flush()

        conv = Conversation(
            project_id=proj.id,
            type=ConversationType.GROUP.value,
            title="Sala",
            instructions="Diseñar API de pagos",
            chat_mode=ConversationChatMode.NATURAL.value,
            allow_agent_to_agent=True,
        )
        session.add(conv)
        await session.flush()
        session.add_all(
            [
                ConversationParticipant(
                    conversation_id=conv.id,
                    participant_type=ParticipantType.AGENT.value,
                    participant_id=be.id,
                ),
                ConversationParticipant(
                    conversation_id=conv.id,
                    participant_type=ParticipantType.AGENT.value,
                    participant_id=fe.id,
                ),
            ]
        )

        # Mensaje antiguo #1 que luego será citado vía reply_to_message_id
        old_msg = Message(
            conversation_id=conv.id,
            sequence=1,
            sender_type=MessageSenderType.USER.value,
            message_type=MessageType.CHAT.value,
            content="REGLA_ORIGINAL_VIEJA: usar idempotencia obligatoria.",
        )
        session.add(old_msg)
        await session.flush()

        # Mensajes intermedios para desplazar old_msg (#1) fuera de recent_limit=3
        session.add(
            Message(
                conversation_id=conv.id,
                sequence=2,
                sender_type=MessageSenderType.USER.value,
                message_type=MessageType.CHAT.value,
                content="Mensaje intermedio A.",
            )
        )
        session.add(
            Message(
                conversation_id=conv.id,
                sequence=3,
                sender_type=MessageSenderType.USER.value,
                message_type=MessageType.CHAT.value,
                content="Mensaje intermedio B.",
            )
        )
        # PROGRESS_ACK de un run ya respondido (debe filtrarse por answeredTurns)
        session.add(
            Message(
                conversation_id=conv.id,
                sequence=4,
                sender_type=MessageSenderType.AGENT.value,
                sender_id=be.id,
                message_type=MessageType.PROGRESS_ACK.value,
                content="ACK_RUIDOSO_DEBE_OMITIRSE",
                metadata_json={"run_id": "run_prev_1"},
            )
        )
        session.add(
            Message(
                conversation_id=conv.id,
                sequence=5,
                sender_type=MessageSenderType.AGENT.value,
                sender_id=be.id,
                message_type=MessageType.RESULT.value,
                content="Respuesta completada previa.",
                metadata_json={"run_id": "run_prev_1"},
            )
        )
        # Respuesta de un hermano en paralelo (debe ocultarse cuando está en sibling_run_ids)
        session.add(
            Message(
                conversation_id=conv.id,
                sequence=6,
                sender_type=MessageSenderType.AGENT.value,
                sender_id=fe.id,
                message_type=MessageType.RESULT.value,
                content="RESPUESTA_HERMANO_OCULTA",
                metadata_json={"run_id": "run_sibling_fe"},
            )
        )
        # Turno nuevo del usuario citando old_msg (#1)
        new_user_msg = Message(
            conversation_id=conv.id,
            sequence=7,
            reply_to_message_id=old_msg.id,
            sender_type=MessageSenderType.USER.value,
            message_type=MessageType.CHAT.value,
            content="Confirmemos ese punto inicial.",
        )
        session.add(new_user_msg)

        # Memoria de sala compartida
        session.add(
            ConversationMemory(
                conversation_id=conv.id,
                content="Usamos Postgres 18 y UUIDv7.",
                author_type="agent",
                author_id=be.id,
            )
        )
        await session.flush()

        run1 = AgentRun(
            project_id=proj.id,
            agent_id=be.id,
            conversation_id=conv.id,
            trigger_type=RunTriggerType.ENTRY_ROUTER.value,
            input_json={
                "message_id": new_user_msg.id,
                "sibling_run_ids": ["run_sibling_fe"],
                "sibling_agent_slugs": ["frontend"],
            },
        )
        session.add(run1)
        await session.commit()

        ctx1 = await build_agent_context(
            session, agent=be, run=run1, settings=settings, has_lazy_catalog=True
        )
        sys1 = ctx1.messages[0]["content"]
        room_ctx1 = ctx1.messages[1]["content"]
        all_dump1 = "\n".join(str(m["content"]) for m in ctx1.messages)

        # 1. El mensaje referenciado viejo aparece aunque recent_limit=3 lo hubiera excluido
        assert "REGLA_ORIGINAL_VIEJA" in room_ctx1
        # 2. Memoria de sala presente en room_context, NO en system
        assert "Usamos Postgres 18 y UUIDv7." in room_ctx1
        assert "Usamos Postgres 18 y UUIDv7." not in sys1
        # 3. PROGRESS_ACK de run ya respondido queda filtrado
        assert "ACK_RUIDOSO_DEBE_OMITIRSE" not in all_dump1
        # 4. Mensaje del hermano en paralelo queda oculto para evitar eco
        assert "RESPUESTA_HERMANO_OCULTA" not in all_dump1

        # 5. Cambiar estado dinámico (nueva tarea, nuevo resumen) NO debe alterar system prompt!
        conv.summary_text = "Resumen nuevo v1"
        conv.summary_through_sequence = 2
        session.add(Task(project_id=proj.id, title="Tarea nueva", assigned_agent_id=be.id))
        await session.commit()

        ctx2 = await build_agent_context(
            session, agent=be, run=run1, settings=settings, has_lazy_catalog=True
        )
        sys2 = ctx2.messages[0]["content"]
        assert sys1 == sys2
        assert "Tarea nueva" in ctx2.messages[1]["content"]
        assert "Resumen nuevo v1" in ctx2.messages[1]["content"]
