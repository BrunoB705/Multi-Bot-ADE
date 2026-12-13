from __future__ import annotations

import hashlib
import json
import re
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx
from openai import AsyncOpenAI

from app.core.network import resolve_container_url_for_host

_MAX_POOLED_CLIENTS = 32
_CLIENT_POOL: OrderedDict[tuple[str, str], AsyncOpenAI] = OrderedDict()
_INVALID_TOOL_NAME_RE = re.compile(r"[^a-zA-Z0-9_-]")


def _sanitize_tool_name(name: str) -> str:
    """Convierte nombres de tools (p. ej. `sandbox.read_file`) al patrón `^[a-zA-Z0-9_-]+$`."""
    return _INVALID_TOOL_NAME_RE.sub("_", name)


def _prepare_tools_and_messages(
    tools: list[dict[str, Any]] | None,
    messages: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]] | None, list[dict[str, Any]], dict[str, str]]:
    """Sanitiza nombres de tools salientes y devuelve el mapa inverso (sanitizado -> original)."""
    name_map: dict[str, str] = {}
    sanitized_tools: list[dict[str, Any]] | None = None
    if tools:
        sanitized_tools = []
        for tool in tools:
            fn = tool.get("function")
            if isinstance(fn, dict) and isinstance(fn.get("name"), str):
                orig = fn["name"]
                safe = _sanitize_tool_name(orig)
                name_map[safe] = orig
                if safe != orig:
                    sanitized_tools.append({**tool, "function": {**fn, "name": safe}})
                    continue
            sanitized_tools.append(tool)

    sanitized_messages: list[dict[str, Any]] = []
    for msg in messages:
        tcs = msg.get("tool_calls")
        if isinstance(tcs, list) and tcs:
            new_tcs = []
            changed = False
            for tc in tcs:
                fn = tc.get("function") if isinstance(tc, dict) else None
                if isinstance(fn, dict) and isinstance(fn.get("name"), str):
                    orig = fn["name"]
                    safe = _sanitize_tool_name(orig)
                    if safe != orig:
                        name_map.setdefault(safe, orig)
                        new_tcs.append({**tc, "function": {**fn, "name": safe}})
                        changed = True
                        continue
                new_tcs.append(tc)
            sanitized_messages.append({**msg, "tool_calls": new_tcs} if changed else msg)
        else:
            sanitized_messages.append(msg)

    return sanitized_tools, sanitized_messages, name_map


def _get_pooled_openai_client(base_url: str, api_key: str | None) -> AsyncOpenAI:
    """Reutiliza clientes AsyncOpenAI (y sus conexiones TLS/HTTP2) por proveedor+credencial."""
    key_hash = hashlib.sha256((api_key or "not-required-local").encode("utf-8")).hexdigest()[:24]
    pool_key = (base_url.rstrip("/"), key_hash)
    client = _CLIENT_POOL.get(pool_key)
    if client is not None:
        _CLIENT_POOL.move_to_end(pool_key)
        return client

    http_client: Any = httpx.AsyncClient(
        limits=httpx.Limits(max_connections=50, max_keepalive_connections=20),
        timeout=httpx.Timeout(connect=10.0, read=120.0, write=30.0, pool=10.0),
    )
    client = AsyncOpenAI(
        base_url=base_url,
        api_key=api_key or "not-required-local",
        max_retries=2,
        http_client=http_client,
    )
    _CLIENT_POOL[pool_key] = client
    while len(_CLIENT_POOL) > _MAX_POOLED_CLIENTS:
        _CLIENT_POOL.popitem(last=False)
    return client


def clear_openai_client_pool() -> None:
    _CLIENT_POOL.clear()


@dataclass(slots=True)
class ModelToolCall:
    id: str
    name: str
    arguments: dict[str, Any]
    raw_arguments: str = ""


@dataclass(slots=True)
class ModelResponse:
    content: str
    tool_calls: list[ModelToolCall] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    cached_input_tokens: int = 0
    reasoning_tokens: int = 0
    ttft_ms: int | None = None
    provider_name: str = "mock"
    model_id: str = "mock-default"
    finish_reason: str | None = None


class ModelGatewayError(RuntimeError):
    """Error normalizado de proveedor LLM."""


class ModelGateway(Protocol):
    async def complete(
        self,
        *,
        model_id: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        timeout_seconds: float = 60.0,
        extra_headers: dict[str, str] | None = None,
    ) -> ModelResponse: ...


def _extract_usage_tokens(usage: Any) -> tuple[int, int, int, int]:
    """Extrae (input_tokens, output_tokens, cached_input_tokens, reasoning_tokens)."""
    if usage is None:
        return 0, 0, 0, 0
    input_tokens = int(getattr(usage, "prompt_tokens", 0) or 0)
    output_tokens = int(getattr(usage, "completion_tokens", 0) or 0)
    prompt_details = getattr(usage, "prompt_tokens_details", None)
    cached_tokens = int(getattr(prompt_details, "cached_tokens", 0) or 0)
    # Compatibilidad con OpenRouter / Anthropic cache_read_input_tokens si viene directo
    if cached_tokens == 0:
        cached_tokens = int(getattr(usage, "cache_read_input_tokens", 0) or 0)
    completion_details = getattr(usage, "completion_tokens_details", None)
    reasoning_tokens = int(getattr(completion_details, "reasoning_tokens", 0) or 0)
    return input_tokens, output_tokens, cached_tokens, reasoning_tokens


def _parse_tool_args(raw_args: str) -> dict[str, Any]:
    raw = raw_args or "{}"
    try:
        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            return {"_raw": parsed}
        return parsed
    except json.JSONDecodeError:
        return {"_parse_error": raw}


def _normalize_reasoning_effort(value: str | None) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip().lower()
    return cleaned or None


class OpenAICompatibleAdapter:
    """Adaptador único para OpenAI, OpenRouter, Groq, Ollama, LM Studio y vLLM."""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str | None = None,
        provider_name: str = "openai_compatible",
    ) -> None:
        self._provider_name = provider_name
        self._base_url = resolve_container_url_for_host(base_url)
        self._client = _get_pooled_openai_client(self._base_url, api_key)

    async def complete(
        self,
        *,
        model_id: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        timeout_seconds: float = 60.0,
        extra_headers: dict[str, str] | None = None,
        max_tokens: int | None = None,
        reasoning_effort: str | None = None,
    ) -> ModelResponse:
        sanitized_tools, sanitized_messages, name_map = _prepare_tools_and_messages(
            tools, messages
        )
        kwargs: dict[str, Any] = {
            "model": model_id,
            "messages": sanitized_messages,
            "timeout": timeout_seconds,
        }
        if sanitized_tools:
            kwargs["tools"] = sanitized_tools
        if extra_headers:
            kwargs["extra_headers"] = extra_headers
        if max_tokens is not None and max_tokens > 0:
            kwargs["max_tokens"] = max_tokens
        effort = _normalize_reasoning_effort(reasoning_effort)
        if effort:
            kwargs["reasoning_effort"] = effort

        started = time.monotonic()
        try:
            completion = await self._client.chat.completions.create(**kwargs)
        except Exception as exc:
            if effort and "reasoning_effort" in kwargs:
                # Algunos proveedores OpenAI-compatible no aceptan `reasoning_effort`
                retry_kwargs = dict(kwargs)
                retry_kwargs.pop("reasoning_effort", None)
                try:
                    completion = await self._client.chat.completions.create(**retry_kwargs)
                except Exception as retry_exc:
                    raise ModelGatewayError(
                        f"Error de proveedor ({self._provider_name}): {retry_exc}"
                    ) from retry_exc
            else:
                raise ModelGatewayError(
                    f"Error de proveedor ({self._provider_name}): {exc}"
                ) from exc

        ttft_ms = int((time.monotonic() - started) * 1000)
        choice_obj = completion.choices[0]
        finish_reason = getattr(choice_obj, "finish_reason", None)
        choice = choice_obj.message
        parsed_calls: list[ModelToolCall] = []
        for tc in choice.tool_calls or []:
            raw_args = tc.function.arguments or "{}"
            parsed_calls.append(
                ModelToolCall(
                    id=tc.id,
                    name=name_map.get(tc.function.name, tc.function.name),
                    arguments=_parse_tool_args(raw_args),
                    raw_arguments=raw_args,
                )
            )

        in_tok, out_tok, cached_tok, reason_tok = _extract_usage_tokens(
            getattr(completion, "usage", None)
        )
        return ModelResponse(
            content=choice.content or "",
            tool_calls=parsed_calls,
            input_tokens=in_tok,
            output_tokens=out_tok,
            cached_input_tokens=cached_tok,
            reasoning_tokens=reason_tok,
            ttft_ms=ttft_ms,
            provider_name=self._provider_name,
            model_id=model_id,
            finish_reason=str(finish_reason) if finish_reason is not None else None,
        )

    async def stream_complete(
        self,
        *,
        model_id: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        timeout_seconds: float = 60.0,
        extra_headers: dict[str, str] | None = None,
        max_tokens: int | None = None,
        reasoning_effort: str | None = None,
        on_text_delta: Callable[[str], Awaitable[None]] | None = None,
    ) -> ModelResponse:
        """Completa con streaming real emitiendo deltas de texto conforme llegan del LLM."""
        sanitized_tools, sanitized_messages, name_map = _prepare_tools_and_messages(
            tools, messages
        )
        base_kwargs: dict[str, Any] = {
            "model": model_id,
            "messages": sanitized_messages,
            "timeout": timeout_seconds,
            "stream": True,
        }
        if sanitized_tools:
            base_kwargs["tools"] = sanitized_tools
        if extra_headers:
            base_kwargs["extra_headers"] = extra_headers
        if max_tokens is not None and max_tokens > 0:
            base_kwargs["max_tokens"] = max_tokens
        effort = _normalize_reasoning_effort(reasoning_effort)
        if effort:
            base_kwargs["reasoning_effort"] = effort

        started = time.monotonic()
        stream: Any = None
        try:
            stream = await self._client.chat.completions.create(
                **base_kwargs,
                stream_options={"include_usage": True},
            )
        except Exception:
            # Algunos endpoints OpenAI-compatible no aceptan `stream_options` o `reasoning_effort`
            try:
                stream = await self._client.chat.completions.create(**base_kwargs)
            except Exception:
                if effort and "reasoning_effort" in base_kwargs:
                    retry_kwargs = dict(base_kwargs)
                    retry_kwargs.pop("reasoning_effort", None)
                    try:
                        stream = await self._client.chat.completions.create(**retry_kwargs)
                    except Exception:
                        stream = None
                if stream is None:
                    # Degradación a llamada no-streaming si el proveedor falla con stream=True
                    resp = await self.complete(
                        model_id=model_id,
                        messages=messages,
                        tools=tools,
                        timeout_seconds=timeout_seconds,
                        extra_headers=extra_headers,
                        max_tokens=max_tokens,
                        reasoning_effort=effort,
                    )
                    if resp.content and on_text_delta is not None:
                        await on_text_delta(resp.content)
                    return resp

        content_parts: list[str] = []
        tool_acc: dict[int, dict[str, str]] = {}
        usage_obj: Any = None
        ttft_ms: int | None = None
        finish_reason: str | None = None

        try:
            async for chunk in stream:
                if getattr(chunk, "usage", None) is not None:
                    usage_obj = chunk.usage
                choices = getattr(chunk, "choices", None) or []
                if not choices:
                    continue
                chunk_finish = getattr(choices[0], "finish_reason", None)
                if chunk_finish:
                    finish_reason = str(chunk_finish)
                delta = getattr(choices[0], "delta", None)
                if delta is None:
                    continue

                piece = getattr(delta, "content", None)
                if piece:
                    if ttft_ms is None:
                        ttft_ms = int((time.monotonic() - started) * 1000)
                    content_parts.append(piece)
                    if on_text_delta is not None:
                        await on_text_delta(piece)

                delta_tcs = getattr(delta, "tool_calls", None) or []
                for tc_delta in delta_tcs:
                    if ttft_ms is None:
                        ttft_ms = int((time.monotonic() - started) * 1000)
                    idx = int(getattr(tc_delta, "index", 0) or 0)
                    entry = tool_acc.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                    if getattr(tc_delta, "id", None):
                        entry["id"] = str(tc_delta.id)
                    fn = getattr(tc_delta, "function", None)
                    if fn is not None:
                        if getattr(fn, "name", None):
                            entry["name"] += str(fn.name)
                        if getattr(fn, "arguments", None):
                            entry["arguments"] += str(fn.arguments)
        except Exception as exc:
            raise ModelGatewayError(
                f"Error durante streaming ({self._provider_name}): {exc}"
            ) from exc

        parsed_calls: list[ModelToolCall] = []
        for idx in sorted(tool_acc.keys()):
            entry = tool_acc[idx]
            raw_args = entry["arguments"] or "{}"
            parsed_calls.append(
                ModelToolCall(
                    id=entry["id"] or f"tc_stream_{idx}",
                    name=name_map.get(entry["name"], entry["name"]),
                    arguments=_parse_tool_args(raw_args),
                    raw_arguments=raw_args,
                )
            )

        in_tok, out_tok, cached_tok, reason_tok = _extract_usage_tokens(usage_obj)
        return ModelResponse(
            content="".join(content_parts),
            tool_calls=parsed_calls,
            input_tokens=in_tok,
            output_tokens=out_tok,
            cached_input_tokens=cached_tok,
            reasoning_tokens=reason_tok,
            ttft_ms=ttft_ms if ttft_ms is not None else int((time.monotonic() - started) * 1000),
            provider_name=self._provider_name,
            model_id=model_id,
            finish_reason=finish_reason,
        )


async def invoke_gateway(
    gateway: ModelGateway,
    *,
    model_id: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None = None,
    timeout_seconds: float = 60.0,
    extra_headers: dict[str, str] | None = None,
    max_tokens: int | None = None,
    reasoning_effort: str | None = None,
    on_text_delta: Callable[[str], Awaitable[None]] | None = None,
) -> ModelResponse:
    """Ejecuta `stream_complete` si está disponible, o hace fallback seguro a `complete`."""
    stream_fn = getattr(gateway, "stream_complete", None)
    if callable(stream_fn) and on_text_delta is not None:
        if isinstance(gateway, OpenAICompatibleAdapter):
            return await gateway.stream_complete(
                model_id=model_id,
                messages=messages,
                tools=tools,
                timeout_seconds=timeout_seconds,
                extra_headers=extra_headers,
                max_tokens=max_tokens,
                reasoning_effort=reasoning_effort,
                on_text_delta=on_text_delta,
            )
        return await stream_fn(
            model_id=model_id,
            messages=messages,
            tools=tools,
            timeout_seconds=timeout_seconds,
            extra_headers=extra_headers,
            on_text_delta=on_text_delta,
        )

    if isinstance(gateway, OpenAICompatibleAdapter):
        resp = await gateway.complete(
            model_id=model_id,
            messages=messages,
            tools=tools,
            timeout_seconds=timeout_seconds,
            extra_headers=extra_headers,
            max_tokens=max_tokens,
            reasoning_effort=reasoning_effort,
        )
    else:
        resp = await gateway.complete(
            model_id=model_id,
            messages=messages,
            tools=tools,
            timeout_seconds=timeout_seconds,
            extra_headers=extra_headers,
        )
    if resp.content and on_text_delta is not None:
        await on_text_delta(resp.content)
    return resp


class DeterministicMockAdapter:
    """Adaptador determinista para tests y demo offline sin API keys."""

    def __init__(self, scripted_responses: list[ModelResponse] | None = None) -> None:
        self._queue: list[ModelResponse] = list(scripted_responses or [])

    async def stream_complete(
        self,
        *,
        model_id: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        timeout_seconds: float = 60.0,
        extra_headers: dict[str, str] | None = None,
        on_text_delta: Callable[[str], Awaitable[None]] | None = None,
    ) -> ModelResponse:
        resp = await self.complete(
            model_id=model_id,
            messages=messages,
            tools=tools,
            timeout_seconds=timeout_seconds,
            extra_headers=extra_headers,
        )
        if resp.content and on_text_delta is not None:
            mid = max(1, len(resp.content) // 2)
            await on_text_delta(resp.content[:mid])
            if mid < len(resp.content):
                await on_text_delta(resp.content[mid:])
        return resp

    async def complete(
        self,
        *,
        model_id: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        timeout_seconds: float = 60.0,
        extra_headers: dict[str, str] | None = None,
    ) -> ModelResponse:
        if self._queue:
            resp = self._queue.pop(0)
            return resp

        last_msg = messages[-1] if messages else {}
        if last_msg.get("role") == "tool":
            tool_out = last_msg.get("content", "")
            return ModelResponse(
                content=f"Herramienta ejecutada y verificada. Resultado: {tool_out}",
                input_tokens=40,
                output_tokens=25,
                ttft_ms=5,
                provider_name="mock",
                model_id=model_id,
            )

        user_text = str(last_msg.get("content", ""))
        lower = user_text.lower()
        if "delegar a @" in lower:
            target = lower.split("delegar a @", 1)[1].split()[0].strip(".,;:!?")
            return ModelResponse(
                content=f"Delego la subtarea al agente @{target}.",
                tool_calls=[
                    ModelToolCall(
                        id="tc_delegate_1",
                        name="orchestrator.delegate_task",
                        arguments={
                            "target_agent_slug": target,
                            "objective": f"Ejecutar subtarea solicitada: {user_text[:200]}",
                            "relevant_facts": ["Incidente #12 confirmado en checkout-worker."],
                            "expected_output": "Plan breve y verificable.",
                        },
                    )
                ],
                input_tokens=30,
                output_tokens=25,
                ttft_ms=5,
                provider_name="mock",
                model_id=model_id,
            )
        if "leer incidente" in lower or "read_file" in lower:
            return ModelResponse(
                content="Voy a leer el archivo de incidente en el sandbox.",
                tool_calls=[
                    ModelToolCall(
                        id="tc_read_1",
                        name="sandbox.read_file",
                        arguments={"relative_path": "incident_12.md"},
                    )
                ],
                input_tokens=30,
                output_tokens=20,
                ttft_ms=5,
                provider_name="mock",
                model_id=model_id,
            )
        if "escribir reporte" in lower or "write_draft_report" in lower:
            return ModelResponse(
                content="Preparo el borrador del reporte para tu aprobación.",
                tool_calls=[
                    ModelToolCall(
                        id="tc_write_1",
                        name="sandbox.write_draft_report",
                        arguments={
                            "filename": "reporte_incidente_12.md",
                            "content": (
                                "# Plan de mitigación\n"
                                "Agregar pool limit y circuit breaker."
                            ),
                        },
                    )
                ],
                input_tokens=35,
                output_tokens=25,
                ttft_ms=5,
                provider_name="mock",
                model_id=model_id,
            )
        if "borrar todo" in lower or "critical" in lower:
            return ModelResponse(
                content="Intentando operación crítica.",
                tool_calls=[
                    ModelToolCall(
                        id="tc_crit_1",
                        name="sandbox.delete_all",
                        arguments={"confirm": True},
                    )
                ],
                input_tokens=20,
                output_tokens=15,
                ttft_ms=5,
                provider_name="mock",
                model_id=model_id,
            )

        return ModelResponse(
            content=f"[Mock {model_id}] Recibido: {user_text}",
            input_tokens=20,
            output_tokens=15,
            ttft_ms=5,
            provider_name="mock",
            model_id=model_id,
        )
