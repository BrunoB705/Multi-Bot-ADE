"""Allowlists de los adaptadores externos: sin constraint explícito no hay ejecución."""

from __future__ import annotations

import asyncio
import socket
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from app.core.config import Settings
from app.tools.github_adapter import ToolExecutionContext, github_get_issue
from app.tools.ops_adapters import cloudflare_purge_cache, http_probe, posthog_query_events

MASTER_KEY = "test-master-key-0123456789abcdef"


def _ctx(
    constraints: dict[str, Any] | None = None,
    handler: Callable[[httpx.Request], httpx.Response] | None = None,
    secret_value: str | None = None,
) -> ToolExecutionContext:
    """Contexto de ejecución con transporte falso; nunca toca la red real."""
    return ToolExecutionContext(
        settings=Settings(master_key=MASTER_KEY, github_api_base_url="https://api.github.com"),
        secret_value=secret_value,
        constraints=constraints,
        http_transport=httpx.MockTransport(handler) if handler else None,
    )


def _github_issue_handler(request: httpx.Request) -> httpx.Response:
    assert str(request.url) == "https://api.github.com/repos/bruno/repo-sandbox/issues/12"
    return httpx.Response(
        200,
        json={
            "number": 12,
            "title": "Timeout en webhooks",
            "state": "open",
            "body": "Cuerpo del issue",
            "html_url": "https://github.com/bruno/repo-sandbox/issues/12",
        },
    )


@pytest.mark.parametrize(
    "constraints",
    [
        {},
        {"allowed_repos": []},
        {"allowed_repos": "bruno/repo-sandbox"},
        {"allowed_repos": None},
    ],
)
async def test_github_sin_allowed_repos_deniega(constraints: dict[str, Any]) -> None:
    ctx = _ctx(constraints=constraints)

    with pytest.raises(PermissionError, match="allowed_repos"):
        await github_get_issue({"repo": "bruno/repo-sandbox", "issue_number": 12}, ctx)


async def test_github_con_repo_ajeno_deniega() -> None:
    ctx = _ctx(constraints={"allowed_repos": ["bruno/repo-sandbox"]})

    with pytest.raises(PermissionError, match="fuera de allowed_repos"):
        await github_get_issue({"repo": "bruno/otro-repo", "issue_number": 1}, ctx)


async def test_github_con_repo_permitido_devuelve_issue() -> None:
    ctx = _ctx(
        constraints={"allowed_repos": ["BRUNO/Repo-Sandbox"]},
        handler=_github_issue_handler,
    )

    result = await github_get_issue({"repo": "bruno/repo-sandbox", "issue_number": 12}, ctx)

    assert result["repo"] == "bruno/repo-sandbox"
    assert result["number"] == 12
    assert result["title"] == "Timeout en webhooks"


@pytest.mark.parametrize(
    "constraints",
    [
        {},
        {"allowed_zones": []},
        {"allowed_zones": "zone_123"},
    ],
)
async def test_cloudflare_sin_allowed_zones_deniega(constraints: dict[str, Any]) -> None:
    ctx = _ctx(constraints=constraints)

    with pytest.raises(PermissionError, match="allowed_zones"):
        await cloudflare_purge_cache({"zone_id": "zone_123"}, ctx)


async def test_cloudflare_con_zona_fuera_de_lista_deniega() -> None:
    ctx = _ctx(constraints={"allowed_zones": ["zone_123"]})

    with pytest.raises(PermissionError, match="fuera de allowed_zones"):
        await cloudflare_purge_cache({"zone_id": "zone_999"}, ctx)


@pytest.mark.parametrize(
    ("body", "expected_success"),
    [
        ({"success": True}, True),
        ({"success": False}, False),
        ({"result": {}}, False),
    ],
)
async def test_cloudflare_zona_permitida_refleja_el_body(
    body: dict[str, Any], expected_success: bool
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url).endswith("/zones/zone_123/purge_cache")
        return httpx.Response(200, json=body)

    ctx = _ctx(constraints={"allowed_zones": ["zone_123"]}, handler=handler)

    result = await cloudflare_purge_cache({"zone_id": "zone_123", "files": ["/a.css"]}, ctx)

    assert result["success"] is expected_success


@pytest.mark.parametrize(
    ("base_url", "constraints"),
    [
        ("http://app.posthog.com", {"allowed_domains": ["app.posthog.com"]}),
        ("https://evil.example.test", {"allowed_domains": ["app.posthog.com"]}),
        ("https://evil.example.test", {}),
    ],
)
async def test_posthog_override_no_permitido_deniega(
    base_url: str, constraints: dict[str, Any]
) -> None:
    constraints = {**constraints, "posthog_base_url": base_url}
    ctx = _ctx(constraints=constraints)

    with pytest.raises(PermissionError):
        await posthog_query_events({"posthog_project_id": "1"}, ctx)


async def test_posthog_override_permitido_usa_ese_host() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        assert request.headers["Authorization"] == "Bearer phx_test_token"
        return httpx.Response(200, json={"results": [{"event": "signup", "timestamp": "t1"}]})

    ctx = _ctx(
        constraints={
            "posthog_base_url": "https://eu.posthog.example.test/",
            "allowed_domains": ["eu.posthog.example.test"],
        },
        handler=handler,
        secret_value="phx_test_token",
    )

    result = await posthog_query_events({"posthog_project_id": "42"}, ctx)

    assert seen[0].startswith("https://eu.posthog.example.test/api/projects/42/events/")
    assert result["count"] == 1
    assert result["events"][0]["event"] == "signup"


async def test_posthog_sin_override_usa_default_fijo() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200, json={"results": []})

    ctx = _ctx(constraints={"allowed_domains": ["otro.example.test"]}, handler=handler)

    result = await posthog_query_events({"posthog_project_id": "7"}, ctx)

    assert seen[0] == "https://app.posthog.com/api/projects/7/events/?limit=10"
    assert result == {"count": 0, "events": []}


@pytest.mark.parametrize(
    ("url", "allowed_domain"),
    [
        ("http://127.0.0.1/", "127.0.0.1"),
        ("http://localhost/", "localhost"),
        ("http://[::1]/", "::1"),
    ],
)
async def test_http_probe_rechaza_destinos_no_globales(url: str, allowed_domain: str) -> None:
    ctx = _ctx(constraints={"allowed_domains": [allowed_domain]})

    with pytest.raises(PermissionError):
        await http_probe({"url": url}, ctx)


async def test_http_probe_contra_ip_global_permitida_devuelve_status() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "http://93.184.216.34/health"
        return httpx.Response(200, text="ok")

    ctx = _ctx(constraints={"allowed_domains": ["93.184.216.34"]}, handler=handler)

    result = await http_probe({"url": "http://93.184.216.34/health"}, ctx)

    assert result["status_code"] == 200
    assert result["body_preview"] == "ok"


async def test_http_probe_rechaza_hostname_resuelto_a_rango_privado(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_getaddrinfo(self: asyncio.BaseEventLoop, host: str, port: Any) -> list[Any]:
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.7", 0)),
        ]

    monkeypatch.setattr(asyncio.BaseEventLoop, "getaddrinfo", fake_getaddrinfo)
    ctx = _ctx(constraints={"allowed_domains": ["status.example.test"]})

    with pytest.raises(PermissionError, match="no pública"):
        await http_probe({"url": "https://status.example.test/"}, ctx)
