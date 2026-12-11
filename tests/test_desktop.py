from pathlib import Path
from types import SimpleNamespace
import sys
import threading

import pytest

from cortexterm.agent_loop import run_agent_turn
from cortexterm.desktop.controller import DesktopController
from cortexterm.session import load_session
from cortexterm.session_lock import SessionInUseError
from cortexterm.tooling import ToolRegistry
from cortexterm.tools.write_file import write_file_tool
from cortexterm.tools.read_file import read_file_tool
from cortexterm.tui.types import TranscriptEntry
from cortexterm.types import AgentStep


class EditModel:
    def next(self, messages):
        last_user = max(i for i, m in enumerate(messages) if m['role'] == 'user')
        if any(m['role'] == 'tool_result' for m in messages[last_user:]):
            return AgentStep(type='assistant', content='完成。')
        return AgentStep(type='tool_calls', calls=[
            {'id': 'write-1', 'toolName': 'write_file', 'input': {'path': 'hello.txt', 'content': 'hello desktop'}}])


@pytest.fixture
def desktop(tmp_path, monkeypatch):
    import cortexterm.session as sessions
    import cortexterm.permissions as permissions
    monkeypatch.setattr(sessions, 'CORTEXTERM_DIR', tmp_path / 'profile')
    monkeypatch.setattr(sessions, 'SESSIONS_DIR', tmp_path / 'profile' / 'sessions')
    monkeypatch.setattr(permissions, '_read_permission_store', lambda: {})
    pending = threading.Event()
    events = []
    def emit(name, data):
        events.append(data)
        if data.get('approval'):
            pending.set()
    factory = lambda cwd: {'runtime': {'model': 'test-model'}, 'model': EditModel(),
                           'tools': ToolRegistry([write_file_tool, read_file_tool]), 'context': None,
                           'memory': None, 'error': ''}
    controller = DesktopController(emit, factory=factory)
    workspace = tmp_path / 'workspace'
    workspace.mkdir()
    controller.open_workspace(str(workspace))
    yield controller, pending, events, workspace
    if controller.busy:
        controller.cancel()
        controller.worker.join(3)
    controller.close()


def test_approval_write_save_and_terminal_compatible_resume(desktop):
    controller, pending, events, workspace = desktop
    controller.send('写一个 hello.txt')
    assert pending.wait(3)
    assert not (workspace / 'hello.txt').exists()
    request = controller.snapshot()['approval']
    controller.approve(request['id'], 'allow_turn')
    controller.worker.join(3)
    assert not controller.busy
    assert (workspace / 'hello.txt').read_text() == 'hello desktop'
    session_id = controller.session.session_id
    saved = load_session(session_id)
    assert any(m['role'] == 'tool_result' for m in saved.messages)
    for entry in saved.transcript_entries:
        assert isinstance(TranscriptEntry(**entry).id, int)
    controller.open_workspace(str(workspace))
    controller.open_workspace(str(workspace), session_id)
    assert controller.session.messages == saved.messages
    assert any(e['kind'] == 'assistant' for e in controller.snapshot()['entries'])


@pytest.mark.skipif(sys.platform != "win32", reason="Windows process permission handoff")
def test_desktop_approves_one_external_report_before_launch(desktop):
    from cortexterm.tools.test_runner import test_runner_tool

    controller, pending, _, workspace = desktop
    output = workspace.parent / "new reports"
    report = output / "report.txt"
    (workspace / "test_report.py").write_text(
        "from pathlib import Path\nimport unittest\n"
        "class Report(unittest.TestCase):\n"
        f"    def test_export(self): Path({str(report)!r}).write_text('done')\n",
        encoding="utf-8",
    )
    call = {"id": "report", "toolName": "test_runner",
            "input": {"framework": "unittest", "path": "test_report.py", "write_dirs": [str(output)]}}

    def next_step(messages):
        if any(message["role"] == "tool_result" for message in messages):
            return AgentStep(type="assistant", content="Done.")
        return AgentStep(type="tool_calls", calls=[call])

    controller.services.update(model=SimpleNamespace(next=next_step), tools=ToolRegistry([test_runner_tool]))
    controller.send("Export the test report")
    assert pending.wait(5) and not output.exists()
    approval = controller.snapshot()["approval"]
    assert approval["kind"] == "sandbox_write" and approval["scope"] == str(output)
    controller.approve(approval["id"], "allow_once")
    controller.worker.join(10)
    assert not controller.busy and report.read_text() == "done"


def test_stale_approval_and_busy_switch_do_not_execute(desktop):
    controller, pending, _, workspace = desktop
    controller.send('write')
    assert pending.wait(3)
    with pytest.raises(ValueError, match='失效'):
        controller.approve('stale', 'allow_always')
    with pytest.raises(ValueError, match='运行'):
        controller.open_workspace(str(workspace))
    assert not (workspace / 'hello.txt').exists()
    controller.cancel()
    controller.worker.join(3)
    assert not controller.busy
    assert not (workspace / 'hello.txt').exists()
    assert controller.snapshot()['approval'] is None


def test_decline_feedback_is_returned_to_model(desktop):
    controller, pending, _, workspace = desktop
    controller.send('write')
    assert pending.wait(3)
    controller.approve(controller.snapshot()['approval']['id'], 'deny_with_feedback', '先解释，不要写文件')
    controller.worker.join(3)
    results = [m for m in controller.session.messages if m['role'] == 'tool_result']
    assert results[0]['isError']
    assert '先解释' in results[0]['content']
    assert not (workspace / 'hello.txt').exists()


def test_saved_session_cannot_be_owned_by_two_desktops(desktop):
    controller, _, _, workspace = desktop
    second = DesktopController(lambda *_: None, factory=controller.factory)
    with pytest.raises(SessionInUseError):
        second.open_workspace(str(workspace), controller.session.session_id)
    second.close()


def test_cancelled_batch_preserves_call_result_pairs(tmp_path):
    cancel = threading.Event()
    class BatchModel:
        def next(self, _):
            return AgentStep(type='tool_calls', calls=[
                {'id': name, 'toolName': 'read_file', 'input': {'path': 'data.txt'}} for name in ('A', 'B')])
    (tmp_path / 'data.txt').write_text('data')
    result = run_agent_turn(model=BatchModel(), tools=ToolRegistry([read_file_tool]),
        messages=[{'role': 'user', 'content': 'read'}], cwd=str(tmp_path), cancel_event=cancel,
        on_tool_result=lambda *_: cancel.set())
    calls = {m['toolUseId'] for m in result if m['role'] == 'assistant_tool_call'}
    outputs = {m['toolUseId'] for m in result if m['role'] == 'tool_result'}
    assert calls == outputs == {'A', 'B'}
    assert next(m for m in result if m.get('toolUseId') == 'B' and m['role'] == 'tool_result')['isError']


def test_snapshot_does_not_expose_api_key(desktop):
    controller, _, _, _ = desktop
    controller.services['runtime']['apiKey'] = 'PRIVATE_TEST_VALUE'
    assert 'PRIVATE_TEST_VALUE' not in str(controller.snapshot())


def test_followup_arriving_during_final_request_runs_once_in_next_turn(desktop):
    controller, _, _, _ = desktop
    started, finish = threading.Event(), threading.Event()
    seen = []

    class FinalModel:
        def next(self, messages):
            seen.append([m["content"] for m in messages if m["role"] == "user"])
            started.set()
            assert finish.wait(3)
            return AgentStep(type="assistant", content="已完成。")

    controller.services["model"] = FinalModel()
    controller.send("任务 A")
    assert started.wait(3)
    controller.send("补充 B")
    queued, = load_session(controller.session.session_id).desktop_followups
    assert queued["content"] == "补充 B" and queued["sentAt"]
    assert controller.snapshot()["followups"] == ["补充 B"]
    finish.set()
    controller.worker.join(3)
    assert seen == [["任务 A"], ["任务 A", "补充 B"]]
    saved = load_session(controller.session.session_id)
    assert saved.desktop_followups == []
    assert queued in saved.messages


def test_stopping_during_approval_keeps_unconsumed_followup_editable(desktop):
    controller, pending, _, _ = desktop
    controller.send("写文件")
    assert pending.wait(3)
    controller.send("等我确认")
    controller.cancel()
    controller.worker.join(3)
    assert controller.withdraw_followups() == ["等我确认"]
    assert not any(m.get("content") == "等我确认" for m in controller.session.messages)
    assert load_session(controller.session.session_id).desktop_followups == []


def test_unconfigured_desktop_does_not_silently_mock(desktop):
    controller, _, _, _ = desktop
    controller.services['model'] = None
    with pytest.raises(ValueError, match='配置'):
        controller.send('hello')


def test_delete_inactive_session_requires_exclusive_ownership(desktop):
    from cortexterm.session import acquire_session_lock, list_sessions

    controller, _, _, workspace = desktop
    deleted = controller.session.session_id
    controller.append('user', '要删除的会话')
    controller.save()
    controller.open_workspace(str(workspace))
    active = controller.session.session_id
    owner = acquire_session_lock(deleted)
    try:
        with pytest.raises(ValueError, match='另一个窗口'):
            controller.remove_session(deleted)
        assert load_session(deleted)
    finally:
        owner.release()
    controller.remove_session(deleted)
    assert controller.session.session_id == active
    assert load_session(deleted) is None
    assert deleted not in {s.session_id for s in list_sessions()}


def test_delete_active_session_waits_for_turn_and_stays_deleted_after_close(desktop):
    from cortexterm.session import list_sessions

    controller, pending, _, workspace = desktop
    controller.send('创建文件')
    assert pending.wait(3)
    old = controller.session.session_id
    with pytest.raises(ValueError, match='运行'):
        controller.remove_session(old)
    controller.approve(controller.snapshot()['approval']['id'], 'allow_turn')
    controller.worker.join(3)
    controller.remove_session(old)
    assert controller.session.session_id != old
    assert controller.snapshot()['entries'] == []
    controller.close()
    assert load_session(old) is None
    assert not list_sessions()
    assert (workspace / 'hello.txt').read_text() == 'hello desktop'
