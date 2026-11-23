from __future__ import annotations

from app.infrastructure.llm.gateway import DeterministicMockAdapter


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
