from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from app.infrastructure.llm.gateway import (
    DeterministicMockAdapter,
    OpenAICompatibleAdapter,
    invoke_gateway,
)


async def test_mock_gateway_text_and_tool_call_modes() -> None:
    adapter = DeterministicMockAdapter()

    plain = await adapter.complete(
        model_id="mock-default",
        messages=[{"role": "user", "content": "Hola bot"}],
    )
    assert plain.tool_calls == []
    assert "Hola bot" in plain.content
    assert plain.input_tokens > 0

    read_resp = await adapter.complete(
        model_id="mock-default",
        messages=[{"role": "user", "content": "Por favor leer incidente 12"}],
        extra_headers={"x-opencode-session": "ade-session-123"},
    )
    assert len(read_resp.tool_calls) == 1
    assert read_resp.tool_calls[0].name == "sandbox.read_file"
    assert read_resp.tool_calls[0].arguments["relative_path"] == "incident_12.md"


async def test_openai_compatible_adapter_propagates_reasoning_effort_with_fallback() -> None:
    seen_calls: list[dict[str, Any]] = []

    class _FakeCompletions:
        def __init__(self, *, reject_reasoning: bool = False) -> None:
            self._reject_reasoning = reject_reasoning

        async def create(self, **kwargs: Any) -> Any:
            seen_calls.append(dict(kwargs))
            if self._reject_reasoning and "reasoning_effort" in kwargs:
                raise ValueError("Unsupported parameter: reasoning_effort")
            return SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(content="Respuesta ok", tool_calls=[])
                    )
                ],
                usage=SimpleNamespace(
                    prompt_tokens=12,
                    completion_tokens=6,
                    prompt_tokens_details=None,
                    completion_tokens_details=None,
                ),
            )

    adapter = OpenAICompatibleAdapter(
        base_url="http://localhost:9999/v1", api_key="sk-test", provider_name="test"
    )
    adapter._client = SimpleNamespace(
        chat=SimpleNamespace(completions=_FakeCompletions(reject_reasoning=False))
    )

    resp = await invoke_gateway(
        adapter,
        model_id="deepseek-v4.1-flash",
        messages=[{"role": "user", "content": "Hola"}],
        reasoning_effort="LOW",
    )
    assert resp.content == "Respuesta ok"
    assert seen_calls[-1]["reasoning_effort"] == "low"

    # Si el proveedor rechaza reasoning_effort, degrada sin fallar
    seen_calls.clear()
    adapter._client = SimpleNamespace(
        chat=SimpleNamespace(completions=_FakeCompletions(reject_reasoning=True))
    )
    resp2 = await invoke_gateway(
        adapter,
        model_id="legacy-model",
        messages=[{"role": "user", "content": "Hola"}],
        reasoning_effort="high",
    )
    assert resp2.content == "Respuesta ok"
    assert len(seen_calls) == 2
    assert seen_calls[0]["reasoning_effort"] == "high"
    assert "reasoning_effort" not in seen_calls[1]


async def test_openai_compatible_adapter_captures_finish_reason_on_truncated_tool_call() -> None:
    class _FakeTruncatedCompletions:
        async def create(self, **kwargs: Any) -> Any:
            return SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        finish_reason="length",
                        message=SimpleNamespace(
                            content="",
                            tool_calls=[
                                SimpleNamespace(
                                    id="tc_trunc_1",
                                    function=SimpleNamespace(
                                        name="sandbox_write_report",
                                        arguments='{"relative_path":"Kronii.json","content":"{\\"thread\\":',
                                    ),
                                )
                            ],
                        ),
                    )
                ],
                usage=SimpleNamespace(
                    prompt_tokens=100,
                    completion_tokens=3072,
                    prompt_tokens_details=None,
                    completion_tokens_details=None,
                ),
            )

    adapter = OpenAICompatibleAdapter(
        base_url="http://localhost:9999/v1", api_key="sk-test", provider_name="test"
    )
    adapter._client = SimpleNamespace(
        chat=SimpleNamespace(completions=_FakeTruncatedCompletions())
    )

    resp = await adapter.complete(
        model_id="test-model",
        messages=[{"role": "user", "content": "Generar reporte"}],
        tools=[
            {
                "type": "function",
                "function": {"name": "sandbox.write_report", "parameters": {}},
            }
        ],
    )
    assert resp.finish_reason == "length"
    assert len(resp.tool_calls) == 1
    assert resp.tool_calls[0].name == "sandbox.write_report"
    assert "_parse_error" in resp.tool_calls[0].arguments
