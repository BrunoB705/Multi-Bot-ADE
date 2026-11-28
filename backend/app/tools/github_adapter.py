from __future__ import annotations

import base64
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from app.core.config import Settings


@dataclass(slots=True)
class ToolExecutionContext:
    settings: Settings
    secret_value: str | None = None
    constraints: dict[str, Any] | None = None
    http_transport: httpx.AsyncBaseTransport | None = None
    workspace_root: Path | None = None


def _parse_repo(args: dict[str, Any], constraints: dict[str, Any] | None) -> tuple[str, str]:
    repo_full = str(args.get("repo", "")).strip()
    if "/" not in repo_full or len(repo_full.split("/")) != 2:
        raise ValueError("repo debe tener formato 'owner/nombre'")
    owner, name = (part.strip() for part in repo_full.split("/", 1))
    if not owner or not name:
        raise ValueError("repo inválido")

    allowed = (constraints or {}).get("allowed_repos")
    if not isinstance(allowed, list) or not allowed:
        raise PermissionError("github.* requiere allowed_repos explícitos en constraints_json")
    normalized_allowed = {str(r).strip().lower() for r in allowed}
    if f"{owner}/{name}".lower() not in normalized_allowed:
        raise PermissionError(f"Repositorio '{owner}/{name}' fuera de allowed_repos permitidos")
    return owner, name


def _build_github_headers(token: str | None) -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "mb-ade-tool-gateway/0.1",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _client_for(ctx: ToolExecutionContext) -> httpx.AsyncClient:
    kwargs: dict[str, Any] = {
        "base_url": ctx.settings.github_api_base_url.rstrip("/"),
        "headers": _build_github_headers(ctx.secret_value),
        "timeout": ctx.settings.default_tool_timeout_seconds,
    }
    if ctx.http_transport is not None:
        kwargs["transport"] = ctx.http_transport
    return httpx.AsyncClient(**kwargs)


async def github_list_issues(args: dict[str, Any], ctx: ToolExecutionContext) -> dict[str, Any]:
    owner, repo = _parse_repo(args, ctx.constraints)
    state = str(args.get("state", "open"))
    limit = min(max(int(args.get("limit", 10) or 10), 1), 30)
    async with _client_for(ctx) as client:
        resp = await client.get(
            f"/repos/{owner}/{repo}/issues",
            params={"state": state, "per_page": limit},
        )
        resp.raise_for_status()
        items = resp.json()
    return {
        "repo": f"{owner}/{repo}",
        "issues": [
            {
                "number": it.get("number"),
                "title": it.get("title"),
                "state": it.get("state"),
                "html_url": it.get("html_url"),
            }
            for it in items
            if isinstance(it, dict)
        ],
    }


async def github_get_issue(args: dict[str, Any], ctx: ToolExecutionContext) -> dict[str, Any]:
    owner, repo = _parse_repo(args, ctx.constraints)
    issue_number = int(args["issue_number"])
    async with _client_for(ctx) as client:
        resp = await client.get(f"/repos/{owner}/{repo}/issues/{issue_number}")
        resp.raise_for_status()
        data = resp.json()
    return {
        "repo": f"{owner}/{repo}",
        "number": data.get("number"),
        "title": data.get("title"),
        "state": data.get("state"),
        "body": str(data.get("body") or "")[:6000],
        "html_url": data.get("html_url"),
    }


async def github_read_file(args: dict[str, Any], ctx: ToolExecutionContext) -> dict[str, Any]:
    owner, repo = _parse_repo(args, ctx.constraints)
    file_path = str(args.get("path", "")).strip().lstrip("/")
    if not file_path or ".." in file_path.split("/"):
        raise ValueError("path inválido")
    params = {"ref": str(args["ref"])} if args.get("ref") else None
    async with _client_for(ctx) as client:
        resp = await client.get(f"/repos/{owner}/{repo}/contents/{file_path}", params=params)
        resp.raise_for_status()
        data = resp.json()
    raw_b64 = str(data.get("content", ""))
    decoded = base64.b64decode(raw_b64).decode("utf-8", errors="replace")[:12000]
    return {"repo": f"{owner}/{repo}", "path": file_path, "content": decoded}


async def github_create_issue(args: dict[str, Any], ctx: ToolExecutionContext) -> dict[str, Any]:
    owner, repo = _parse_repo(args, ctx.constraints)
    title = str(args.get("title", "")).strip()
    body = str(args.get("body", "")).strip()
    if not title:
        raise ValueError("title es obligatorio")
    payload: dict[str, Any] = {"title": title, "body": body}
    if isinstance(args.get("labels"), list):
        payload["labels"] = [str(lb) for lb in args["labels"][:10]]
    async with _client_for(ctx) as client:
        resp = await client.post(f"/repos/{owner}/{repo}/issues", json=payload)
        resp.raise_for_status()
        data = resp.json()
    return {
        "repo": f"{owner}/{repo}",
        "number": data.get("number"),
        "html_url": data.get("html_url"),
        "title": data.get("title"),
    }


async def github_add_issue_comment(
    args: dict[str, Any], ctx: ToolExecutionContext
) -> dict[str, Any]:
    owner, repo = _parse_repo(args, ctx.constraints)
    issue_number = int(args["issue_number"])
    body = str(args.get("body", "")).strip()
    if not body:
        raise ValueError("body es obligatorio")
    async with _client_for(ctx) as client:
        resp = await client.post(
            f"/repos/{owner}/{repo}/issues/{issue_number}/comments",
            json={"body": body},
        )
        resp.raise_for_status()
        data = resp.json()
    return {
        "repo": f"{owner}/{repo}",
        "issue_number": issue_number,
        "comment_id": data.get("id"),
        "html_url": data.get("html_url"),
    }


async def github_list_prs(args: dict[str, Any], ctx: ToolExecutionContext) -> dict[str, Any]:
    owner, repo = _parse_repo(args, ctx.constraints)
    state = str(args.get("state", "open") or "open").strip().lower()
    if state not in {"open", "closed", "all"}:
        state = "open"
    limit = min(max(int(args.get("limit", 10) or 10), 1), 30)
    async with _client_for(ctx) as client:
        resp = await client.get(
            f"/repos/{owner}/{repo}/pulls",
            params={"state": state, "per_page": limit},
        )
        resp.raise_for_status()
        items = resp.json()
    return {
        "repo": f"{owner}/{repo}",
        "pull_requests": [
            {
                "number": it.get("number"),
                "title": it.get("title"),
                "state": it.get("state"),
                "draft": bool(it.get("draft", False)),
                "html_url": it.get("html_url"),
                "head_ref": (it.get("head") or {}).get("ref")
                if isinstance(it.get("head"), dict)
                else None,
                "base_ref": (it.get("base") or {}).get("ref")
                if isinstance(it.get("base"), dict)
                else None,
                "user": (it.get("user") or {}).get("login")
                if isinstance(it.get("user"), dict)
                else None,
            }
            for it in items
            if isinstance(it, dict)
        ],
    }


async def github_get_pr(args: dict[str, Any], ctx: ToolExecutionContext) -> dict[str, Any]:
    owner, repo = _parse_repo(args, ctx.constraints)
    pr_number = int(args["pr_number"])
    async with _client_for(ctx) as client:
        resp = await client.get(f"/repos/{owner}/{repo}/pulls/{pr_number}")
        resp.raise_for_status()
        data = resp.json()
    return {
        "repo": f"{owner}/{repo}",
        "number": data.get("number"),
        "title": data.get("title"),
        "state": data.get("state"),
        "draft": bool(data.get("draft", False)),
        "body": str(data.get("body") or "")[:6000],
        "html_url": data.get("html_url"),
        "head_ref": (data.get("head") or {}).get("ref")
        if isinstance(data.get("head"), dict)
        else None,
        "base_ref": (data.get("base") or {}).get("ref")
        if isinstance(data.get("base"), dict)
        else None,
        "user": (data.get("user") or {}).get("login")
        if isinstance(data.get("user"), dict)
        else None,
        "changed_files": data.get("changed_files"),
        "additions": data.get("additions"),
        "deletions": data.get("deletions"),
        "mergeable_state": data.get("mergeable_state"),
    }


async def github_delete_repo(args: dict[str, Any], ctx: ToolExecutionContext) -> dict[str, Any]:
    raise PermissionError("github.delete_repo es crítica y está bloqueada por política")
