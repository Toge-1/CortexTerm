from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from unittest.mock import Mock

import pytest

from cortexterm.agent_loop import run_agent_turn
from cortexterm.anthropic_adapter import AnthropicModelAdapter
from cortexterm.context_manager import ContextManager
from cortexterm.prompt import new_user_message, user_prompt_text
from cortexterm.tooling import ToolDefinition, ToolRegistry, ToolResult
from cortexterm.types import AgentStep


def set_clock(monkeypatch, *times):
    clock = Mock()
    clock.now.return_value.astimezone.side_effect = times
    monkeypatch.setattr("cortexterm.prompt.datetime", clock)
    return clock


def test_submitted_time_contains_local_utc_offset(monkeypatch):
    now = datetime(2026, 10, 21, 0, 1, 2, tzinfo=timezone(timedelta(hours=5, minutes=30)))
    set_clock(monkeypatch, now)
    message = new_user_message("what happened yesterday?")
    assert message == {"role": "user", "content": "what happened yesterday?",
                       "sentAt": "2026-10-21T00:01:02+05:30"}


@pytest.mark.parametrize("system", [None, "existing policy"])
def test_wire_prefix_survives_tool_calls_and_the_next_turn(monkeypatch, system):
    first = datetime.fromisoformat("2026-10-20T23:59:59+08:00")
    second = first + timedelta(seconds=2)
    clock = set_clock(monkeypatch, first, second)
    snapshots = []

    class Model(AnthropicModelAdapter):
        def _request(self, body):
            snapshots.append(deepcopy(body))
            if len(snapshots) == 1:
                return {"content": [{"type": "tool_use", "id": "1", "name": "echo", "input": {}}]}
            return {"content": [{"type": "text", "text": "<final>done</final>"}]}

    tools = ToolRegistry([ToolDefinition(
        name="echo", description="echo", input_schema={"type": "object"},
        validator=lambda data: data, run=lambda data, context: ToolResult(ok=True, output="ok"),
    )])
    model = Model({"model": "test"}, tools)
    # Include an old undated message to cover an existing session.
    original = [{"role": "user", "content": "old request"}, {"role": "assistant", "content": "old answer"}]
    if system:
        original.insert(0, {"role": "system", "content": system})
    original.append(new_user_message("what happened yesterday?"))
    before = deepcopy(original)
    result = run_agent_turn(model=model, tools=tools, messages=original, cwd=".")
    assert original == before
    assert clock.now.call_count == 1

    restored = json.loads(json.dumps(result))
    restored.append(new_user_message("how about today?"))
    run_agent_turn(model=model, tools=tools, messages=restored, cwd=".")
    assert clock.now.call_count == 2
    one, two, three = snapshots
    assert one["system"] == two["system"] == three["system"] == (system or "")
    assert one["tools"] == two["tools"] == three["tools"]
    assert two["messages"][:len(one["messages"])] == one["messages"]
    assert three["messages"][:len(two["messages"])] == two["messages"]
    assert two["messages"][-1]["content"][0]["tool_use_id"] == "1"
    assert three["messages"][0]["content"][0]["text"] == "old request"
    assert one["messages"][-1]["content"][0]["text"] == f"[Message sent at {first.isoformat()}]\nwhat happened yesterday?"
    assert three["messages"][-1]["content"][0]["text"] == f"[Message sent at {second.isoformat()}]\nhow about today?"


def test_message_time_is_included_in_token_budget():
    class Model:
        def next(self, messages):
            pytest.fail("The full request exceeds the input budget")

    original = [new_user_message("hi")]
    manager = ContextManager(context_window=40, reserve_tokens=30, enabled=False)
    result = run_agent_turn(model=Model(), tools=ToolRegistry([]), messages=original,
                            cwd=".", context_manager=manager)
    assert "disabled" in result[-1]["content"]
    assert result[:-1] == original
    assert manager.messages == result


def test_split_turn_keeps_the_anchor_if_summary_omits_it():
    request = {"role": "user", "content": "what happened yesterday?", "sentAt": "2026-10-21T23:59:59+08:00"}
    messages = [
        request, {"role": "assistant_tool_call", "toolUseId": "a", "toolName": "read_file", "input": {}},
        {"role": "tool_result", "toolUseId": "a", "toolName": "read_file", "content": "log " * 500},
        {"role": "assistant_progress", "content": "checking"},
    ]
    def summarize(prompt):
        assert user_prompt_text(request) in prompt
        return "The user wants to know what happened yesterday."
    manager = ContextManager(context_window=300, reserve_tokens=80, keep_recent_tokens=8, messages=messages)
    result = manager.compact_messages(summarize)
    summary = next(m for m in result if m.get("isCompactionSummary"))
    assert request["sentAt"] in summary["content"]
    assert request in summary["compactedMessages"]
    assert request not in result


def test_original_user_text_goes_to_memory():
    captured = []

    class Memory:
        def capture(self, recorder):
            captured.append(recorder)

    class Model:
        def next(self, messages):
            assert messages[-1]["sentAt"]
            return AgentStep(type="assistant", content="done")

    result = run_agent_turn(model=Model(), tools=ToolRegistry([]),
                            messages=[new_user_message("hello")],
                            cwd=".", memory_service=Memory())
    assert [m["role"] for m in result] == ["user", "assistant"]
    assert [m["role"] for m in captured[0].events] == ["user", "assistant"]
    assert captured[0].events[0]["content"] == "hello"
    assert "sentAt" not in captured[0].events[0]


def test_interrupt_preserves_submitted_time_in_context_manager():
    class Model:
        def next(self, messages):
            raise KeyboardInterrupt

    original = [new_user_message("hello")]
    manager = ContextManager()
    with pytest.raises(KeyboardInterrupt):
        run_agent_turn(model=Model(), tools=ToolRegistry([]), messages=original,
                       cwd=".", context_manager=manager)
    assert manager.messages == original
