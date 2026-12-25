from __future__ import annotations

import json
from unittest.mock import Mock

import pytest

from cortexterm.agent_loop import run_agent_turn
from cortexterm.anthropic_adapter import AnthropicModelAdapter
from cortexterm.memory_v2.model import MemoryModel
from cortexterm.memory_v2.service import MemoryService, TurnRecorder
from cortexterm.memory_v2.store import make_record
from cortexterm.tooling import ToolContext, ToolRegistry
from cortexterm.tools import create_default_tool_registry
from cortexterm.tools.memory_tools import memory_search_tool, memory_status_tool


@pytest.fixture
def memory(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    return MemoryService(root, tmp_path / "memory.sqlite3")


class Extractor:
    def __init__(self, scope="local", statement="pytest interpreter convention", action="ADD", targets=None):
        self.scope, self.statement, self.action, self.targets = scope, statement, action, targets or []

    def extract(self, turn, existing):
        return {"memories": [{"statement": self.statement, "scope": self.scope,
                              "evidence_ids": list(turn["source_fragments"])[-1:]}]}

    def consolidate(self, candidates, existing, comparisons):
        return {"decisions": [{"candidate_id": c["id"], "action": self.action, "targets": self.targets}
                              for c in candidates]}


def capture(memory, identity="turn", text="pytest interpreter convention", session=""):
    recorder = TurnRecorder(text, session=session, turn_id=identity)
    memory.capture(recorder)
    return recorder


def test_model_selects_fragments_and_program_supplies_exact_original_quotes(memory):
    text = "unrelated logs\n" * 210 + "\nUse pytest with this interpreter — 中文标点！\n" * 10
    recorder = capture(memory, text=text)
    old = make_record(project=memory.project, workspace=memory.workspace, statement="old pytest interpreter")
    memory.store.apply([old])
    model = MemoryModel({"model": "test", "baseUrl": "https://api.anthropic.com"})
    selected = {}

    def request(body):
        data = json.loads(body["messages"][0]["content"])
        if "events" in data:
            selected.update(data["events"][0]["fragments"][-1])
            result = {"memories": [{"statement": "Use pytest with this interpreter", "scope": "local",
                                    "evidence_ids": [selected["id"]]}]}
        else:
            assert data["evidence"][0]["quote"] == selected["text"]
            assert len(data["evidence"][0]["quote"]) <= 1000
            assert data["candidates"][0]["evidence_ids"] == [selected["id"]]
            result = {"decisions": [{"candidate_id": data["candidates"][0]["id"], "action": "ADD", "targets": []}]}
        return {"content": [{"type": "text", "text": json.dumps(result)}]}

    model.adapter._request = request
    memory.model = model
    memory.process_one()
    assert len(model.calls) == 2
    new = next(r for r in memory.store.records(memory.project, memory.workspace) if r["origin"] == "extracted")
    assert "quote" not in new["evidence"][0]  # Store offsets, not another copy of original text.
    assert new["source_ids"] == [recorder.events[0]["id"]]
    assert memory.read(new["id"])["evidence"][0]["quote"] == selected["text"]
    assert memory.read(selected["id"])["quote"] == selected["text"]
    assert memory.read(new["source_ids"][0])["content"] == text


@pytest.mark.parametrize("scope", ["local", "project", "user"])
def test_scope_selection_visibility_and_exact_source_access(memory, tmp_path, scope):
    recorder = TurnRecorder("shared convention", turn_id="source")
    recorder.append({"role": "assistant", "content": "unrelated private response"})
    memory.capture(recorder)

    class Scoped(Extractor):
        def extract(self, turn, existing):
            return {"memories": [{"statement": "shared convention", "scope": scope,
                                  "evidence_ids": [next(iter(turn["source_fragments"]))]}]}

    memory.model = Scoped()
    memory.process_one()
    record = memory.store.records(memory.project, memory.workspace)[0]
    other_dir = tmp_path / "other"
    other_dir.mkdir()
    other = MemoryService(other_dir, memory.store.path)
    other.project = "different-repository"
    assert bool(other.read(record["id"])) is (scope == "user")
    other.project = memory.project  # Another checkout of the same repository.
    assert bool(other.read(record["id"])) is (scope != "local")
    if scope != "local":
        assert other.read("source:0")["content"] == "shared convention"
        assert other.read("source:1") is None
        assert other.read("source") is None
    else:
        assert other.read("source:0") is None


@pytest.mark.parametrize("scope", ["project", "user"])
def test_narrower_identical_fact_cannot_suppress_broader_fact(memory, scope):
    old = make_record(project=memory.project, workspace=memory.workspace, statement="pytest interpreter convention")
    memory.store.apply([old])
    capture(memory)
    memory.model = Extractor(scope=scope)
    memory.process_one()
    assert {r["scope"] for r in memory.store.records(memory.project, memory.workspace)} == {"local", scope}


@pytest.mark.parametrize("scope", ["project", "user"])
def test_background_can_correct_old_remember_record_within_same_scope(memory, scope):
    old = make_record(project=memory.project if scope == "project" else "", workspace="", scope=scope,
                      statement="old pytest interpreter convention", origin="explicit")
    memory.store.apply([old])
    capture(memory, text="Replace the old pytest interpreter convention")
    memory.model = Extractor(scope=scope, action="SUPERSEDE", targets=[old["id"]])
    memory.process_one()
    assert memory.read(old["id"])["status"] == "superseded"
    assert '"action": "SUPERSEDE"' in memory.feedback()


def test_old_checkpoint_quotation_is_ignored_and_original_is_read(memory):
    capture(memory, text="actual original text")
    turn = memory.store.claim(memory.project, memory.workspace)
    memory.store.save_candidates(turn["id"], {"memories": [{"statement": "derived observation",
        "evidence": [{"event_id": "turn:0", "quote": "copied incorrectly"}]}]}, turn["attempts"])
    memory.store.defer(turn["id"], turn["attempts"])
    memory.model = Extractor()
    memory.process_one()
    record = memory.store.records(memory.project, memory.workspace)[0]
    assert memory.read(record["id"])["evidence"][0]["quote"] == "actual original text"


def test_background_completion_leaves_search_and_next_turn_prefix_intact(memory):
    capture(memory, session="chat")
    memory.store.recent_outcomes = Mock(wraps=memory.store.recent_outcomes)
    tools = ToolRegistry([memory_search_tool, memory_status_tool])
    model = AnthropicModelAdapter({"model": "test"}, tools)
    final = {"content": [{"type": "text", "text": "<final>done</final>"}]}
    model._request = Mock(side_effect=[
        {"content": [{"type": "tool_use", "id": "A", "name": "memory_search", "input": {"query": "pytest"}}]},
        final, final,
    ])

    def finish_extraction(*args):
        memory.model = Extractor()
        assert memory.process_one()
        memory.model = None

    params = dict(model=model, tools=tools, cwd=str(memory.root), memory_service=memory, memory_session="chat")
    result = run_agent_turn(**params, messages=[
        {"role": "system", "content": "stale", "isRuntimeMemoryContext": True},
        {"role": "system", "content": "fixed policy"},
        {"role": "user", "content": "Which interpreter for pytest?"},
    ], on_tool_result=finish_extraction)
    run_agent_turn(**params, messages=result + [{"role": "user", "content": "next task"}])

    memory.store.recent_outcomes.assert_not_called()
    one, two, three = [call.args[0] for call in model._request.call_args_list]
    assert one["system"] == two["system"] == three["system"] == "fixed policy"
    assert one["tools"] == two["tools"] == three["tools"]
    assert two["messages"][:len(one["messages"])] == one["messages"]
    assert three["messages"][:len(two["messages"])] == two["messages"]
    hit = two["messages"][-1]["content"][0]
    assert hit["tool_use_id"] == "A"
    assert json.loads(hit["content"])["results"][0]["source_turn_ids"] == ["turn"]
    assert not any(m.get("isRuntimeMemoryContext") for m in result)
    assert '"action": "ADD"' in memory.feedback("chat")


def test_status_is_one_scoped_tool_result_and_not_new_extraction_evidence(memory):
    capture(memory, session="chat")
    memory.model = Extractor()
    assert memory.process_one()
    memory.model = None
    capture(memory, identity="unrelated", session="other")
    memory.store.recent_outcomes = Mock(wraps=memory.store.recent_outcomes)
    tools = create_default_tool_registry(str(memory.root))
    model = AnthropicModelAdapter({"model": "test"}, tools)
    model._request = Mock(side_effect=[
        {"content": [{"type": "tool_use", "id": "S", "name": "memory_status", "input": {}}]},
        {"content": [{"type": "text", "text": "<final>saved</final>"}]},
    ])
    try:
        run_agent_turn(model=model, tools=tools, cwd=str(memory.root), memory_service=memory, memory_session="chat",
                       messages=[{"role": "user", "content": "Was my last preference saved?"}])
    finally:
        tools.dispose()
    memory.store.recent_outcomes.assert_called_once_with(memory.project, memory.workspace, "chat")
    before, after = [call.args[0] for call in model._request.call_args_list]
    assert before["system"] == after["system"] == ""
    assert after["messages"][:-2] == before["messages"]
    report = after["messages"][-1]["content"][0]
    assert report["type"] == "tool_result" and report["tool_use_id"] == "S"
    assert '"action": "ADD"' in report["content"] and "unrelated" not in report["content"]
    turns = memory.store.turns(memory.project, memory.workspace)
    assert any(e.get("toolName") == "memory_status" for t in turns for e in t["events"])
    memory.model = Mock(spec=Extractor)
    memory.model.extract.return_value = {"memories": []}
    assert memory.process_one()
    assert memory.process_one()
    events = next(call.args[0]["events"] for call in memory.model.extract.call_args_list
                  if call.args[0]["session"] == "chat")
    assert [e["role"] for e in events] == ["user", "assistant"]


def test_memory_status_rejects_session_override_and_handles_empty_history(memory):
    tools = ToolRegistry([memory_status_tool])
    ctx = ToolContext(cwd=str(memory.root), memory_service=memory, memory_session="chat")
    assert not tools.execute("memory_status", {"session": "other"}, ctx).ok
    result = tools.execute("memory_status", {}, ctx)
    assert result.ok and "No previous turns" in result.output
    ctx.memory_session = ""
    assert not tools.execute("memory_status", {}, ctx).ok
    ctx.memory_service = None
    assert not tools.execute("memory_status", {}, ctx).ok


def test_duplicate_and_failure_feedback_do_not_claim_new_memory_was_saved(memory):
    old = make_record(project=memory.project, workspace=memory.workspace, statement="pytest interpreter convention")
    memory.store.apply([old])
    capture(memory)
    memory.model = Extractor()
    memory.process_one()
    outcome = memory.store.recent_outcomes(memory.project, memory.workspace, "")[0]["outcomes"][0]
    assert outcome["action"] == "NOOP" and outcome["memory_id"] is None and outcome["targets"] == [old["id"]]
    memory.model = None
    capture(memory, identity="bad")
    memory.model = Extractor(scope="invalid")
    memory.process_one()
    status = memory.store.recent_outcomes(memory.project, memory.workspace, "")[0]
    assert status["state"] == "running" and status["error"] and status["outcomes"] == []
    assert "retry is automatic" in memory.feedback()
