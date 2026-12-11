from pathlib import Path

import pytest

from cortexterm.permissions import PermissionManager
from cortexterm.tools.edit_file import edit_file_tool
from cortexterm.tools.multi_edit import multi_edit_tool
from cortexterm.tools.notebook_edit import notebook_edit_tool
from cortexterm.tools.run_command import _build_execution_command, split_command_line
from cortexterm.tools.patch_file import patch_file_tool
from cortexterm.tools.run_command import run_command_tool
from cortexterm.tools.write_file import write_file_tool
from cortexterm.tooling import ToolContext


@pytest.mark.parametrize("tool, arguments, original", [
    (edit_file_tool, {"path": "demo", "old": "80", "new": "100"}, "width=80\n"),
    (patch_file_tool, {"path": "demo", "replacements": [{"search": "80", "replace": "100"}]}, "width=80\n"),
    (write_file_tool, {"path": "demo", "content": "replacement"}, None),
    (multi_edit_tool, {"changes": [{"file": "demo", "old": "80", "new": "100"}]}, "width=80\n"),
    (notebook_edit_tool, {"path": "demo", "cells": [{"source": "print(1)"}]}, '{"cells": []}'),
])
def test_edit_during_review_preserves_new_contents(tmp_path, tool, arguments, original):
    target = tmp_path / "demo"
    if original is not None:
        target.write_text(original, encoding="utf-8")

    def approve(request):
        target.write_text("saved in editor", encoding="utf-8")
        return {"decision": "allow_once"}

    context = ToolContext(cwd=str(tmp_path), permissions=PermissionManager(str(tmp_path), prompt=approve))
    result = tool.run(tool.validator(arguments), context)
    assert not result.ok and "changed since" in result.output
    assert target.read_text(encoding="utf-8") == "saved in editor"


def test_test_runner_reports_failure_beyond_the_tenth_file(tmp_path):
    from cortexterm.tools.test_runner import test_runner_tool as tool

    for index in range(11):
        (tmp_path / f"test_case_{index:02}.py").write_text(
            f"def test_example():\n    assert {index} < 10\n", encoding="utf-8")
    result = tool.run(tool.validator({"path": ".", "framework": "pytest"}), ToolContext(cwd=str(tmp_path)))
    assert not result.ok
    assert "Passed:  10" in result.output and "Failed:  1" in result.output


def test_test_runner_auto_without_pytest_runs_single_unittest_file(tmp_path, monkeypatch):
    from cortexterm.tools import test_runner

    (tmp_path / "sample_test.py").write_text(
        "import unittest\nclass Example(unittest.TestCase):\n    def test_one(self): pass\n", encoding="utf-8")
    monkeypatch.setattr(test_runner, "find_spec", lambda name: None)
    tool = test_runner.test_runner_tool
    result = tool.run(tool.validator({"path": "sample_test.py"}), ToolContext(cwd=str(tmp_path)))
    assert result.ok and "Framework: unittest" in result.output and "Passed:  1" in result.output


def test_split_command_line_supports_quotes() -> None:
    import os

    result = split_command_line("git commit -m 'hello world'")
    assert result[:3] == ["git", "commit", "-m"]
    # On Windows, shlex.split(posix=False) preserves the quotes around
    # the argument; on Unix, posix=True strips them.
    if os.name == "nt":
        assert result[3] == "'hello world'"
    else:
        assert result[3] == "hello world"


def test_write_file_tool_writes_after_review(tmp_path: Path) -> None:
    permissions = PermissionManager(str(tmp_path), prompt=lambda request: {"decision": "allow_once"})
    result = write_file_tool.run(
        {"path": "demo.txt", "content": "hello"},
        ToolContext(cwd=str(tmp_path), permissions=permissions),
    )

    assert result.ok is True
    assert (tmp_path / "demo.txt").read_text(encoding="utf-8") == "hello"


def test_patch_file_tool_applies_multiple_replacements(tmp_path: Path) -> None:
    permissions = PermissionManager(str(tmp_path), prompt=lambda request: {"decision": "allow_once"})
    target = tmp_path / "demo.txt"
    target.write_text("hello world\nhello cc\n", encoding="utf-8")

    result = patch_file_tool.run(
        {
            "path": "demo.txt",
            "replacements": [
                {"search": "hello world", "replace": "hi world"},
                {"search": "hello cc", "replace": "hi cc"},
            ],
        },
        ToolContext(cwd=str(tmp_path), permissions=permissions),
    )

    assert result.ok is True
    assert "2 replacement" in result.output
    assert target.read_text(encoding="utf-8") == "hi world\nhi cc\n"


def test_build_execution_command_uses_cmd_for_windows_shell_builtins() -> None:
    command, args = _build_execution_command(
        "echo hello world",
        "echo",
        ["hello", "world"],
        use_shell=False,
        background_shell=False,
    )

    if __import__("os").name == "nt":
        assert command == "cmd"
        assert args[:3] == ["/d", "/s", "/c"]
        assert args[3] == "echo hello world"
    else:
        assert command == "echo"
        assert args == ["hello", "world"]


def test_run_command_tool_supports_echo_on_current_platform(tmp_path: Path) -> None:
    permissions = PermissionManager(str(tmp_path), prompt=lambda request: {"decision": "allow_once"})
    result = run_command_tool.run(
        {"command": "echo hello"},
        ToolContext(cwd=str(tmp_path), permissions=permissions),
    )

    assert result.ok is True
    assert "hello" in result.output.lower()
