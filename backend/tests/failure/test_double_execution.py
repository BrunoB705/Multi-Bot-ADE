from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.security import SecretVault
from app.domain.enums import MessageSenderType, MessageType, RunStatus
from app.infrastructure.db.models import (
    AgentProfile,
    AgentRun,
    Conversation,
    ExecutionEvent,
    Message,
    Project,
    User,
)
from app.infrastructure.db.session import (
    create_engine_from_settings,
    create_session_factory,
    init_db_schema,
)
from app.infrastructure.llm.gateway import ModelResponse
from app.runtime.runner import AgentRuntime
from tests.helpers import TEST_MASTER_KEY


class BlockingGateway:
    """Gateway que señaliza la entrada y espera una liberación explícita del test."""

    def __init__(self) -> None:
        self.entered = asyncio.Event()
        self.release = asyncio.Event()
        self.calls = 0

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
        self.entered.set()
        await self.release.wait()
        return ModelResponse(
            content="Corrida única",
            input_tokens=10,
            output_tokens=5,
            model_id=model_id,
            provider_name="proveedor-falso",
        )


class ExplodingGateway:
    """Gateway que falla si algo vuelve a llamar al modelo sobre un run terminal."""

    async def complete(
        self,
        *,
        model_id: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        timeout_seconds: float = 60.0,
        extra_headers: dict[str, str] | None = None,
    ) -> ModelResponse:
        raise AssertionError("Un run terminal no debe volver a llamar al modelo")


async def _prepare_environment(
    db_file: Path,
) -> tuple[Settings, AsyncEngine, async_sessionmaker[AsyncSession]]:
    """Crea una base SQLite temporal con el esquema completo."""
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
    )
    engine = create_engine_from_settings(settings)
    await init_db_schema(engine)
    return settings, engine, create_session_factory(engine)


async def _seed_project(session: AsyncSession) -> tuple[AgentProfile, Conversation]:
    """Crea usuario, proyecto, agente y conversación directa."""
    user = User(email="doble-ejecucion@local.ade", display_name="Owner", password_hash="x")
    session.add(user)
    await session.flush()
    project = Project(owner_user_id=user.id, name="Doble ejecución")
    session.add(project)
    await session.flush()
    agent = AgentProfile(project_id=project.id, slug="bot-doble", name="Bot doble")
    session.add(agent)
    await session.flush()
    conversation = Conversation(project_id=project.id, title="Chat doble")
    session.add(conversation)
    await session.flush()
    return agent, conversation


async def _execute_in_new_session(
    session_factory: async_sessionmaker[AsyncSession],
    runtime: AgentRuntime,
    run_id: str,
) -> AgentRun:
    """Ejecuta el run con una sesión propia, como haría un worker."""
    async with session_factory() as session:
        return await runtime.execute_run(session, run_id)


async def _count_messages(session: AsyncSession, conversation_id: str) -> int:
    result = await session.execute(
        select(func.count(Message.id)).where(Message.conversation_id == conversation_id)
    )
    return int(result.scalar_one())


async def _count_events(session: AsyncSession, run_id: str, event_type: str) -> int:
    result = await session.execute(
        select(func.count(ExecutionEvent.id)).where(
            ExecutionEvent.run_id == run_id,
            ExecutionEvent.event_type == event_type,
        )
    )
    return int(result.scalar_one())


async def test_concurrent_execute_run_creates_one_message_and_one_completion(
    tmp_path: Path,
) -> None:
    settings, engine, sf = await _prepare_environment(tmp_path / "doble.db")
    gateway = BlockingGateway()
    runtime = AgentRuntime(
        settings=settings,
        secret_vault=SecretVault(settings.master_key),
        model_gateway_override=gateway,
    )
    first: asyncio.Task[AgentRun] | None = None
    try:
        async with sf() as setup:
            agent, conversation = await _seed_project(setup)
            run = AgentRun(
                project_id=conversation.project_id,
                agent_id=agent.id,
                conversation_id=conversation.id,
                status=RunStatus.QUEUED.value,
            )
            setup.add(run)
            await setup.commit()
            run_id = run.id
            conversation_id = conversation.id

        first = asyncio.create_task(_execute_in_new_session(sf, runtime, run_id))
        # El primer ejecutor ya reclamó el run y lo commiteó antes de llamar al modelo.
        await asyncio.wait_for(gateway.entered.wait(), timeout=5)

        async with sf() as second_session:
            duplicate = await runtime.execute_run(second_session, run_id)
            assert duplicate.status == RunStatus.RUNNING.value
            assert duplicate.step_count == 1
            # El segundo ejecutor no crea mensajes ni eventos.
            assert await _count_messages(second_session, conversation_id) == 0
            assert await _count_events(second_session, run_id, "run_completed") == 0
            assert await _count_events(second_session, run_id, "run_started") == 1

        gateway.release.set()
        finished = await asyncio.wait_for(first, timeout=10)
        assert finished.status == RunStatus.COMPLETED.value
        assert finished.step_count == 1
        assert gateway.calls == 1

        async with sf() as check:
            messages = (
                (
                    await check.execute(
                        select(Message).where(Message.conversation_id == conversation_id)
                    )
                )
                .scalars()
                .all()
            )
            assert len(messages) == 1
            assert messages[0].sender_type == MessageSenderType.AGENT.value
            assert messages[0].message_type == MessageType.RESULT.value
            assert await _count_events(check, run_id, "run_completed") == 1
            assert await _count_events(check, run_id, "run_started") == 1

            stored = await check.get(AgentRun, run_id)
            assert stored is not None
            assert stored.step_count == 1
            assert stored.model_id == "mock-default"
            assert stored.provider_name == "proveedor-falso"
    finally:
        gateway.release.set()
        if first is not None and not first.done():
            first.cancel()
            await asyncio.gather(first, return_exceptions=True)
        await engine.dispose()


async def test_execute_run_does_not_rerun_terminal_run(tmp_path: Path) -> None:
    settings, engine, sf = await _prepare_environment(tmp_path / "terminal.db")
    runtime = AgentRuntime(
        settings=settings,
        secret_vault=SecretVault(settings.master_key),
        model_gateway_override=ExplodingGateway(),
    )
    try:
        async with sf() as setup:
            agent, conversation = await _seed_project(setup)
            run = AgentRun(
                project_id=conversation.project_id,
                agent_id=agent.id,
                conversation_id=conversation.id,
                status=RunStatus.COMPLETED.value,
                step_count=1,
                result_text="Listo",
            )
            setup.add(run)
            await setup.flush()
            setup.add(
                Message(
                    conversation_id=conversation.id,
                    sender_type=MessageSenderType.AGENT.value,
                    sender_id=agent.id,
                    message_type=MessageType.RESULT.value,
                    content="Listo",
                    metadata_json={"run_id": run.id},
                )
            )
            setup.add(
                ExecutionEvent(
                    project_id=conversation.project_id,
                    run_id=run.id,
                    event_type="run_completed",
                    payload_json={"steps": 1},
                )
            )
            await setup.commit()
            run_id = run.id
            conversation_id = conversation.id

        async with sf() as session:
            retried = await runtime.execute_run(session, run_id)
            assert retried.status == RunStatus.COMPLETED.value
            assert retried.step_count == 1
            assert await _count_messages(session, conversation_id) == 1
            assert await _count_events(session, run_id, "run_completed") == 1
            assert await _count_events(session, run_id, "run_started") == 0

            asserted_run = await session.get(AgentRun, run_id)
            assert asserted_run is not None
            assert asserted_run.status == RunStatus.COMPLETED.value
            assert asserted_run.finished_at is None
    finally:
        await engine.dispose()
