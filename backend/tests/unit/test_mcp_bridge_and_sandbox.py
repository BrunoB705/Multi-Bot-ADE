from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import Settings
from app.core.security import SecretVault
from app.domain.enums import PermissionPolicy, ToolExecutionStatus
from app.infrastructure.db.base import Base
from app.infrastructure.db.models import (
    AgentProfile,
    AgentRun,
    McpServerConfig,
    Project,
    ToolPermission,
    User,
)
from app.tools.gateway import ToolGateway, _sandbox_search_text
from app.tools.github_adapter import ToolExecutionContext
from app.tools.mcp_bridge import McpHttpBridge
from tests.helpers import TEST_MASTER_KEY


@pytest.mark.asyncio
async def test_mcp_bridge_reuses_session_and_reconnects_on_expired_404() -> None:
    calls: list[dict[str, Any]] = []
    session_counter = 0
    current_session: str | None = None
    force_expire_next_call = False

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal session_counter, current_session, force_expire_next_call
        payload = json.loads(request.content.decode("utf-8"))
        method = payload.get("method")
        sid = request.headers.get("mcp-session-id")
        calls.append({"method": method, "sid": sid})

        if method == "initialize":
            session_counter += 1
            current_session = f"sess-{session_counter}"
            return httpx.Response(
                200,
                headers={"Mcp-Session-Id": current_session},
                json={
                    "jsonrpc": "2.0",
                    "id": payload["id"],
                    "result": {"protocolVersion": "2024-11-05"},
                },
            )
        if method == "notifications/initialized":
            return httpx.Response(202, json={})

        if force_expire_next_call and sid == "sess-1":
            force_expire_next_call = False
            return httpx.Response(404, json={"error": "Session expired"})

        if sid != current_session or current_session is None:
            return httpx.Response(400, json={"error": "Session required"})

        return httpx.Response(
            200,
            json={
                "jsonrpc": "2.0",
                "id": payload["id"],
                "result": {"content": [{"type": "text", "text": f"ok:{sid}"}], "session": sid},
            },
        )

    bridge = McpHttpBridge(
        url="https://mcp.local.test/mcp",
        http_transport=httpx.MockTransport(_handler),
    )
    try:
        res1 = await bridge.call_tool("browser_navigate", {"url": "https://example.com"})
        res2 = await bridge.call_tool("browser_snapshot", {})
        assert res1["session"] == "sess-1"
        assert res2["session"] == "sess-1"
        # Primera llamada: tools/call(400) -> initialize -> notifications/initialized -> tools/call
        # Segunda llamada: 1 solo round-trip directo con sess-1
        init_calls = [c for c in calls if c["method"] == "initialize"]
        assert len(init_calls) == 1

        # Simular expiración de sesión (404) -> debe reconectar automáticamente a sess-2
        force_expire_next_call = True
        res3 = await bridge.call_tool("browser_click", {"ref": "btn"})
        assert res3["session"] == "sess-2"
        init_calls = [c for c in calls if c["method"] == "initialize"]
        assert len(init_calls) == 2
    finally:
        await bridge.aclose()


@pytest.mark.asyncio
async def test_tool_gateway_caches_mcp_bridge_and_invalidates_on_url_change(tmp_path: Path) -> None:
    init_count = 0
    active_sessions: dict[str, str] = {}

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal init_count
        payload = json.loads(request.content.decode("utf-8"))
        method = payload.get("method")
        sid = request.headers.get("mcp-session-id")
        url = str(request.url)

        if method == "initialize":
            init_count += 1
            new_sid = f"gw-sess-{init_count}"
            active_sessions[url] = new_sid
            return httpx.Response(
                200,
                headers={"Mcp-Session-Id": new_sid},
                json={"jsonrpc": "2.0", "id": payload["id"], "result": {}},
            )
        if method == "notifications/initialized":
            return httpx.Response(202, json={})
        if not sid or sid != active_sessions.get(url):
            return httpx.Response(400, json={"error": "No session"})
        return httpx.Response(
            200,
            json={"jsonrpc": "2.0", "id": payload["id"], "result": {"sid": sid, "url": url}},
        )

    db_file = tmp_path / "mcp_cache.db"
    settings = Settings(
        master_key=TEST_MASTER_KEY,
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        sandbox_root=tmp_path / "sandbox",
    )
    engine = create_async_engine(settings.database_url, echo=False, future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    gateway = ToolGateway(
        settings,
        secret_vault=SecretVault(settings.master_key),
        http_transport=httpx.MockTransport(_handler),
    )

    try:
        async with session_factory() as session:
            user = User(
                email="u@test.local",
                display_name="Test User",
                password_hash="x",
                is_active=True,
            )
            session.add(user)
            await session.flush()
            proj = Project(owner_user_id=user.id, name="P")
            session.add(proj)
            await session.flush()
            agent = AgentProfile(project_id=proj.id, slug="bot", name="Bot")
            session.add(agent)
            await session.flush()
            run = AgentRun(project_id=proj.id, agent_id=agent.id)
            session.add(run)
            mcp_cfg = McpServerConfig(
                project_id=proj.id,
                name="pw",
                url="https://mcp-a.test/mcp",
                is_enabled=True,
            )
            session.add(mcp_cfg)
            session.add(
                ToolPermission(
                    project_id=proj.id,
                    agent_id=agent.id,
                    tool_name="mcp:pw",
                    action_name="browser_snapshot",
                    policy=PermissionPolicy.ALLOW_AUTO.value,
                )
            )
            await session.commit()

            r1 = await gateway.execute(
                session,
                project_id=proj.id,
                agent_id=agent.id,
                run_id=run.id,
                step_index=1,
                tool_call_id="c1",
                full_tool_name="mcp:pw.browser_snapshot",
                arguments={},
            )
            r2 = await gateway.execute(
                session,
                project_id=proj.id,
                agent_id=agent.id,
                run_id=run.id,
                step_index=2,
                tool_call_id="c2",
                full_tool_name="mcp:pw.browser_snapshot",
                arguments={},
            )
            assert r1.status == ToolExecutionStatus.SUCCEEDED
            assert r2.status == ToolExecutionStatus.SUCCEEDED
            assert init_count == 1

            # Cambiar URL del servidor MCP debe invalidar el bridge cacheado y abrir nueva sesión
            mcp_cfg.url = "https://mcp-b.test/mcp"
            await session.commit()
            r3 = await gateway.execute(
                session,
                project_id=proj.id,
                agent_id=agent.id,
                run_id=run.id,
                step_index=3,
                tool_call_id="c3",
                full_tool_name="mcp:pw.browser_snapshot",
                arguments={},
            )
            assert r3.status == ToolExecutionStatus.SUCCEEDED
            assert init_count == 2
            assert "gw-sess-2" in r3.output_text
    finally:
        await gateway.aclose()
        await engine.dispose()


@pytest.mark.asyncio
async def test_sandbox_search_text_runs_in_thread_skips_heavy_dirs_and_caps(tmp_path: Path) -> None:
    sandbox = tmp_path / "sandbox"
    (sandbox / "src").mkdir(parents=True)
    (sandbox / ".mypy_cache").mkdir(parents=True)
    (sandbox / "dist").mkdir(parents=True)

    (sandbox / "src" / "main.py").write_text("needle_here = True\n", encoding="utf-8")
    (sandbox / "src" / "logo.png").write_bytes(b"needle_here_in_png\x00binary")
    (sandbox / ".mypy_cache" / "cached.json").write_text("needle_here", encoding="utf-8")
    (sandbox / "dist" / "bundle.js").write_text("needle_here", encoding="utf-8")

    # Crear varios archivos con matches para verificar corte limpio con truncated=True
    for i in range(6):
        (sandbox / "src" / f"extra_{i}.txt").write_text(f"needle_here line {i}\n", encoding="utf-8")

    settings = Settings(master_key=TEST_MASTER_KEY, sandbox_root=sandbox)
    ctx = ToolExecutionContext(settings=settings, workspace_root=sandbox)

    ticks = 0

    async def _ticker() -> None:
        nonlocal ticks
        for _ in range(5):
            await asyncio.sleep(0)
            ticks += 1

    search_task = asyncio.create_task(
        _sandbox_search_text({"query": "needle_here", "max_matches": 3}, ctx)
    )
    ticker_task = asyncio.create_task(_ticker())
    res, _ = await asyncio.gather(search_task, ticker_task)

    assert ticks == 5
    assert res["truncated"] is True
    assert len(res["matches"]) == 3
    paths = [m["path"] for m in res["matches"]]
    assert all(not p.startswith((".mypy_cache", "dist")) for p in paths)
    assert all(not p.endswith(".png") for p in paths)
