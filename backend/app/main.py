from __future__ import annotations

import asyncio
import os
import sys
from contextlib import asynccontextmanager

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.agents import router as agents_router
from app.api.auth import router as auth_router
from app.api.automation import global_router as global_routines_router
from app.api.automation import router as automation_router
from app.api.browser_live import router as browser_live_router
from app.api.channels import router as channels_router
from app.api.coder import router as coder_router
from app.api.conversations import router as conversations_router
from app.api.deps import bootstrap_owner_user
from app.api.files import router as files_router
from app.api.git_workspace import router as git_workspace_router
from app.api.handoff_rules import router as handoff_rules_router
from app.api.inbox_and_push import router as inbox_and_push_router
from app.api.integrations import router as integrations_router
from app.api.library import router as library_router
from app.api.onboarding import router as onboarding_router
from app.api.projects import router as projects_router
from app.api.runs_and_approvals import router as runs_and_approvals_router
from app.api.search import router as search_router
from app.api.skills import router as skills_router
from app.api.voice import router as voice_router
from app.api.webhooks import router as webhooks_router
from app.api.workflows import router as workflows_router
from app.api.workspace import router as workspace_router
from app.core.config import Settings, get_settings
from app.core.security import SecretVault, SessionManager
from app.infrastructure.db.session import (
    create_engine_from_settings,
    create_session_factory,
    init_db_schema,
)
from app.infrastructure.realtime.bus import get_realtime_bus


def create_app(settings_override: Settings | None = None) -> FastAPI:
    settings = settings_override or get_settings()
    engine = create_engine_from_settings(settings)
    session_factory = create_session_factory(engine)
    session_manager = SessionManager(
        secret=settings.session_secret,
        max_age_seconds=settings.session_max_age_seconds,
    )
    secret_vault = SecretVault(settings.master_key)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await init_db_schema(engine)
        async with session_factory() as session:
            await bootstrap_owner_user(session, settings)
        yield
        await engine.dispose()

    app = FastAPI(
        title=settings.app_display_name,
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.session_manager = session_manager
    app.state.secret_vault = secret_vault
    app.state.realtime_bus = get_realtime_bus(settings.database_url)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/healthz", tags=["system"])
    async def healthz() -> dict[str, str]:
        return {
            "status": "ok",
            "app": settings.app_display_name,
            "env": settings.env,
        }

    app.include_router(auth_router)
    app.include_router(projects_router)
    app.include_router(agents_router)
    app.include_router(conversations_router)
    app.include_router(runs_and_approvals_router)
    app.include_router(workspace_router)
    app.include_router(integrations_router)
    app.include_router(voice_router)
    app.include_router(automation_router)
    app.include_router(global_routines_router)
    app.include_router(files_router)
    app.include_router(git_workspace_router)
    app.include_router(handoff_rules_router)
    app.include_router(inbox_and_push_router)
    app.include_router(search_router)
    app.include_router(skills_router)
    app.include_router(browser_live_router)
    app.include_router(workflows_router)
    app.include_router(webhooks_router)
    app.include_router(library_router)
    app.include_router(channels_router)
    app.include_router(coder_router)
    app.include_router(onboarding_router)
    return app


app = create_app()


def run_api_server() -> None:
    """Inicia la API asegurando `SelectorEventLoop` en Windows para psycopg async."""
    import uvicorn

    port = int(os.environ.get("ADE_API_PORT", "8001"))
    host = os.environ.get("ADE_API_HOST", "0.0.0.0")
    if sys.platform == "win32":
        config = uvicorn.Config("app.main:app", host=host, port=port, loop="none")
        server = uvicorn.Server(config)
        asyncio.run(server.serve(), loop_factory=asyncio.SelectorEventLoop)
    else:
        uvicorn.run("app.main:app", host=host, port=port)


if __name__ == "__main__":
    run_api_server()
