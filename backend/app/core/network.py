from __future__ import annotations

import functools
import socket
from pathlib import Path
from urllib.parse import urlparse, urlunparse

_DOCKER_ONLY_HOSTS = frozenset({"playwright-mcp", "host.docker.internal"})


def _is_running_in_container() -> bool:
    return Path("/.dockerenv").exists()


@functools.lru_cache(maxsize=16)
def _host_resolves(hostname: str) -> bool:
    try:
        socket.getaddrinfo(hostname, None)
        return True
    except OSError:
        return False


def resolve_container_url_for_host(url: str) -> str:
    """Reescribe hostnames Docker (`playwright-mcp`, `host.docker.internal`) a `127.0.0.1`."""
    clean = (url or "").strip()
    if not clean or "://" not in clean or _is_running_in_container():
        return url
    parsed = urlparse(clean)
    hostname = (parsed.hostname or "").lower()
    if hostname not in _DOCKER_ONLY_HOSTS or _host_resolves(hostname):
        return url
    netloc = "127.0.0.1"
    if parsed.port is not None:
        netloc = f"{netloc}:{parsed.port}"
    if parsed.username:
        auth = parsed.username
        if parsed.password:
            auth = f"{auth}:{parsed.password}"
        netloc = f"{auth}@{netloc}"
    return urlunparse(parsed._replace(netloc=netloc))
