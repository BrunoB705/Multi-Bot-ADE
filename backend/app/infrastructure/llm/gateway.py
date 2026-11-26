from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Protocol

from openai import AsyncOpenAI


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
    provider_name: str = "mock"
    model_id: str = "mock-default"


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
        self._client = AsyncOpenAI(
            base_url=base_url,
            api_key=api_key or "not-required-local",
            max_retries=2,
        )

    async def complete(
        self,
        *,
        model_id: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        timeout_seconds: float = 60.0,
        extra_headers: dict[str, str] | None = None,
        max_tokens: int | None = None,
    ) -> ModelResponse:
        kwargs: dict[str, Any] = {
            "model": model_id,
            "messages": messages,
            "timeout": timeout_seconds,
        }
        if tools:
            kwargs["tools"] = tools
        if extra_headers:
            kwargs["extra_headers"] = extra_headers
        if max_tokens is not None and max_tokens > 0:
            kwargs["max_tokens"] = max_tokens

        try:
            completion = await self._client.chat.completions.create(**kwargs)
        except Exception as exc:
            raise ModelGatewayError(f"Error de proveedor ({self._provider_name}): {exc}") from exc

        choice = completion.choices[0].message
        parsed_calls: list[ModelToolCall] = []
        for tc in choice.tool_calls or []:
            raw_args = tc.function.arguments or "{}"
            try:
                args_dict = json.loads(raw_args)
                if not isinstance(args_dict, dict):
                    args_dict = {"_raw": args_dict}
            except json.JSONDecodeError:
                args_dict = {"_parse_error": raw_args}
            parsed_calls.append(
                ModelToolCall(
                    id=tc.id,
                    name=tc.function.name,
                    arguments=args_dict,
                    raw_arguments=raw_args,
                )
            )

        usage = getattr(completion, "usage", None)
        return ModelResponse(
            content=choice.content or "",
            tool_calls=parsed_calls,
            input_tokens=getattr(usage, "prompt_tokens", 0) or 0,
            output_tokens=getattr(usage, "completion_tokens", 0) or 0,
            provider_name=self._provider_name,
            model_id=model_id,
        )


class DeterministicMockAdapter:
    """Adaptador determinista para tests y demo offline sin API keys."""

    def __init__(self, scripted_responses: list[ModelResponse] | None = None) -> None:
        self._queue: list[ModelResponse] = list(scripted_responses or [])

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
                provider_name="mock",
                model_id=model_id,
            )

        return ModelResponse(
            content=f"[Mock {model_id}] Recibido: {user_text}",
            input_tokens=20,
            output_tokens=15,
            provider_name="mock",
            model_id=model_id,
        )
