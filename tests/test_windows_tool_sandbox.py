import subprocess
import sys
import time

import pytest

from cortexterm.background_tasks import get_background_task
from cortexterm.permissions import PermissionManager
from cortexterm.tool_process import run_tool_process
from cortexterm.tooling import ToolContext, ToolRegistry
from cortexterm.tools.run_command import run_command_tool
from cortexterm.tools.run_with_debug import run_with_debug_tool
from cortexterm.tools.test_runner import test_runner_tool as runner_tool


requires_windows = pytest.mark.skipif(sys.platform != "win32", reason="native Microsoft MXC test")


def test_sandbox_writes_require_a_new_decision_even_after_read_approval(tmp_path, monkeypatch):
    monkeypatch.setattr("cortexterm.permissions._read_permission_store", lambda: {})
    outside = tmp_path.parent / "export"
    requests = []
    decisions = iter(["allow_once", "deny_once"])

    def review(req):
        requests.append(req)
        return {"decision": next(decisions)}

    permissions = PermissionManager(str(tmp_path), prompt=review)
    permissions.session_allowed_paths.add(str(outside))
    permissions.ensure_sandbox_writes([outside], ["test"], tmp_path)
    with pytest.raises(PermissionError):
        permissions.ensure_sandbox_writes([outside], ["test"], tmp_path)
    assert [req["kind"] for req in requests] == ["sandbox_write", "sandbox_write"]
    assert requests[0]["scope"] == str(outside)


@requires_windows
@pytest.mark.parametrize("tool", [run_command_tool, run_with_debug_tool, runner_tool], ids=lambda tool: tool.name)
def test_real_tool_obeys_project_and_one_call_export(tmp_path, monkeypatch, tool):
    monkeypatch.setattr("cortexterm.permissions._read_permission_store", lambda: {})
    monkeypatch.setenv("CORTEXTERM_TEST_PRIVATE", "not-for-the-child")
    work = tmp_path / "project"
    work.mkdir()
    export = tmp_path / "output"
    export.mkdir()
    report = export / "report.txt"
    report.write_text("original")
    other = tmp_path / "other.txt"
    other.write_text("original")
    script = work / "test_export.py"
    script.write_text(
        "import os, sys, unittest\nfrom pathlib import Path\n"
        "class ExportTest(unittest.TestCase):\n"
        "    def test_export(self):\n"
        "        self.assertNotIn('CORTEXTERM_TEST_PRIVATE', os.environ)\n"
        "        with Path('calls').open('a') as f: f.write('x')\n"
        "        with self.assertRaises(PermissionError):\n"
        f"            Path({str(other)!r}).write_text('should be blocked')\n"
        f"        Path({str(report)!r}).write_text('exported')\n"
        "if __name__ == '__main__': unittest.main()\n",
        encoding="utf-8",
    )
    arguments = {
        "run_command": {"command": sys.executable, "args": [script.name]},
        "run_with_debug": {"command": subprocess.list2cmdline([sys.executable, script.name])},
        "test_runner": {"framework": "unittest", "path": script.name},
    }[tool.name]
    prompts = []

    def approve(request):
        prompts.append(request)
        return {"decision": "allow_once"}

    context = ToolContext(str(work), PermissionManager(str(work), prompt=approve))
    registry = ToolRegistry([tool])
    denied = registry.execute(tool.name, arguments, context)
    assert not denied.ok and "write_dirs" in denied.output, denied.output
    assert report.read_text() == "original"
    allowed = registry.execute(tool.name, {**arguments, "write_dirs": [str(export)]}, context)
    assert allowed.ok, allowed.output
    assert report.read_text() == "exported" and other.read_text() == "original"
    assert [req["scope"] for req in prompts if req["kind"] == "sandbox_write"] == [str(export)]
    report.write_text("reset")
    assert not registry.execute(tool.name, arguments, context).ok
    assert report.read_text() == "reset" and (work / "calls").read_text() == "xxx"
    context.permissions.prompt = lambda req: {"decision": "deny_once"}
    new_directory = tmp_path / "declined"
    assert not registry.execute(tool.name, {**arguments, "write_dirs": [str(new_directory)]}, context).ok
    assert not new_directory.exists() and (work / "calls").read_text() == "xxx"


@requires_windows
def test_background_and_timed_out_children_stay_contained(tmp_path):
    work = tmp_path / "project"
    work.mkdir()
    outside = tmp_path / "outside"
    script = work / "worker.py"
    script.write_text(
        "from pathlib import Path\n"
        "Path('started').write_text('ok')\n"
        f"Path({str(outside)!r}).write_text('blocked')\n", encoding="utf-8",
    )
    result = ToolRegistry([run_command_tool]).execute(
        "run_command", {"command": "python worker.py &"}, ToolContext(str(work))
    )
    assert result.ok and result.backgroundTask, result.output
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and get_background_task(result.backgroundTask.taskId)["status"] == "running":
        time.sleep(0.05)
    assert get_background_task(result.backgroundTask.taskId)["status"] == "failed"
    assert (work / "started").is_file() and not outside.exists()

    marker = work / "late"
    code = "import time; from pathlib import Path; time.sleep(2); Path('late').touch()"
    child = work / "child.py"
    child.write_text(code, encoding="utf-8")
    parent = ("import subprocess,sys,time; from pathlib import Path; "
              "subprocess.Popen([sys.executable,'child.py']); Path('child-started').touch(); time.sleep(8)")
    with pytest.raises(subprocess.TimeoutExpired):
        run_tool_process([sys.executable, "-c", parent], workspace=work, cwd=work, timeout=1, capture_output=True)
    time.sleep(2)
    assert (work / "child-started").exists() and not marker.exists()
