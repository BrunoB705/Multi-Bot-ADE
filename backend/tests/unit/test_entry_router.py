from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.domain.enums import (
    ConversationChatMode,
    ConversationType,
    MessageSenderType,
    MessageType,
    RunTriggerType,
)
from app.infrastructure.db.models import AgentProfile, Conversation, Message, Project, User
from app.infrastructure.db.session import (
    create_engine_from_settings,
    create_session_factory,
    init_db_schema,
)
from app.infrastructure.llm.gateway import ModelGatewayError, ModelResponse
from app.orchestration.policies import ParticipantAgentInfo
from app.runtime.entry_router import (
    has_broadcast_mention,
    parse_entry_router_json,
    route_user_message,
)
from tests.helpers import TEST_MASTER_KEY


class FakeRouterGateway:
    def __init__(self, response_text: str | Exception) -> None:
        self._response = response_text
        self.calls: int = 0

    async def complete(
        self,
        *,
        model_id: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        timeout_seconds: float = 60.0,
        extra_headers: dict[str, str] | None = None,
    ) -> ModelResponse:
        self.calls += 1
        if isinstance(self._response, Exception):
            raise self._response
        return ModelResponse(content=self._response, model_id=model_id)


def test_broadcast_and_json_parser() -> None:
    assert has_broadcast_mention("@todos qué opinan?") is True
    assert has_broadcast_mention("Hola @everyone, revisemos esto") is True
    assert has_broadcast_mention("escribí a user@todos.com") is False

    ids, idle = parse_entry_router_json(
        '{"agent_ids": ["m2", "m1"]}',
        key_to_agent_id={"m1": "a1", "m2": "a2"},
        slug_to_agent_id={"backend": "a1", "frontend": "a2"},
    )
    assert ids == ["a2", "a1"]
    assert idle is False

    ids2, idle2 = parse_entry_router_json(
        '{"idle": true}',
        key_to_agent_id={"m1": "a1"},
        slug_to_agent_id={"backend": "a1"},
    )
    assert ids2 == []
    assert idle2 is True

    ids3, idle3 = parse_entry_router_json(
        "no es json",
        key_to_agent_id={"m1": "a1"},
        slug_to_agent_id={"backend": "a1"},
    )
    assert ids3 is None and idle3 is False


async def _setup_group_fixture(
    tmp_path: Path,
) -> tuple[Any, Settings, Conversation, list[AgentProfile]]:
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{(tmp_path / 'router.db').as_posix()}",
    )
    engine = create_engine_from_settings(settings)
    await init_db_schema(engine)
    sf = create_session_factory(engine)

    async with sf() as session:
        user = User(email="u@test.ade", display_name="User", password_hash="x")
        session.add(user)
        await session.flush()
        proj = Project(owner_user_id=user.id, name="P")
        session.add(proj)
        await session.flush()
        a1 = AgentProfile(
            project_id=proj.id,
            slug="coord",
            name="Coord",
            description="Coordinador general",
            model_id="pro-model",
            talker_model_id="fast-model",
        )
        a2 = AgentProfile(
            project_id=proj.id,
            slug="backend",
            name="Backend",
            description="APIs y SQL",
            model_id="pro-model",
        )
        a3 = AgentProfile(
            project_id=proj.id,
            slug="frontend",
            name="Frontend",
            description="React y CSS",
            model_id="pro-model",
        )
        session.add_all([a1, a2, a3])
        await session.flush()
        conv = Conversation(
            project_id=proj.id,
            type=ConversationType.GROUP.value,
            title="Equipo",
            chat_mode=ConversationChatMode.NATURAL.value,
            coordinator_agent_id=a1.id,
            allow_agent_to_agent=True,
        )
        session.add(conv)
        await session.commit()
        await session.refresh(conv)
        return sf, settings, conv, [a1, a2, a3]


async def test_entry_router_deterministic_and_parallel_llm_selection(tmp_path: Path) -> None:
    sf, settings, conv, agents = await _setup_group_fixture(tmp_path)
    a1, a2, a3 = agents
    participants = [ParticipantAgentInfo(id=a.id, slug=a.slug, is_enabled=True) for a in agents]
    agents_by_id = {a.id: a for a in agents}

    async with sf() as session:
        assert isinstance(session, AsyncSession)
        # 1. @todos activa a los 3 sin llamar al LLM
        gw = FakeRouterGateway('{"agent_ids": ["m1"]}')
        d_all = await route_user_message(
            session,
            conv=conv,
            content="@todos revisemos la arquitectura",
            reply_to_message_id=None,
            participants=participants,
            agents_by_id=agents_by_id,
            settings=settings,
            gateway_override=gw,
        )
        assert d_all.target_agent_ids == [a1.id, a2.id, a3.id]
        assert d_all.routing_reason == "broadcast_mention"
        assert gw.calls == 0

        # 2. reply_to_message_id dirigido a @backend -> 0 LLM
        be_msg = Message(
            conversation_id=conv.id,
            sequence=1,
            sender_type=MessageSenderType.AGENT.value,
            sender_id=a2.id,
            message_type=MessageType.RESULT.value,
            content="Propongo usar PostgreSQL.",
        )
        session.add(be_msg)
        await session.commit()

        d_rep = await route_user_message(
            session,
            conv=conv,
            content="¿Y cómo manejamos migraciones?",
            reply_to_message_id=be_msg.id,
            participants=participants,
            agents_by_id=agents_by_id,
            settings=settings,
            gateway_override=gw,
        )
        assert d_rep.target_agent_ids == [a2.id]
        assert d_rep.routing_reason == "reply_to_agent_message"
        assert gw.calls == 0

        # 3. Sin mención -> Router LLM elige backend + frontend en paralelo
        gw_par = FakeRouterGateway(json.dumps({"agent_ids": ["m2", "m3"]}))
        d_par = await route_user_message(
            session,
            conv=conv,
            content="¿Qué opinan de cookies HttpOnly vs Bearer?",
            reply_to_message_id=None,
            participants=participants,
            agents_by_id=agents_by_id,
            settings=settings,
            gateway_override=gw_par,
        )
        assert d_par.target_agent_ids == [a2.id, a3.id]
        assert d_par.trigger_type == RunTriggerType.ENTRY_ROUTER
        assert d_par.used_llm_router is True
        assert gw_par.calls == 1

        # 4. Error/timeout del router -> fallback seguro al coordinador
        gw_err = FakeRouterGateway(ModelGatewayError("timeout"))
        d_fb = await route_user_message(
            session,
            conv=conv,
            content="Pregunta general",
            reply_to_message_id=None,
            participants=participants,
            agents_by_id=agents_by_id,
            settings=settings,
            gateway_override=gw_err,
        )
        assert d_fb.target_agent_ids == [a1.id]
        assert d_fb.routing_reason == "entry_router_fallback_coordinator"
