from __future__ import annotations

import difflib
import threading
from dataclasses import dataclass
from pathlib import Path

from cortexterm.tooling import ToolContext, ToolResult

_commit_lock = threading.Lock()


@dataclass(frozen=True)
class FileSnapshot:
    raw: bytes | None

    @classmethod
    def read(cls, path: str | Path) -> FileSnapshot:
        try:
            return cls(Path(path).read_bytes())
        except FileNotFoundError:
            return cls(None)

    @property
    def text(self) -> str:
        return (self.raw or b"").decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")


def build_unified_diff(file_path: str, before: str, after: str) -> str:
    if before == after:
        return f"(no changes for {file_path})"
    diff = difflib.unified_diff(
        before.splitlines(),
        after.splitlines(),
        fromfile=f"a/{file_path}",
        tofile=f"b/{file_path}",
        lineterm="",
        n=3,
    )
    # Strip redundant separator lines (e.g. "=" lines) for compact display
    lines = [line for line in diff if not (line.startswith("=") and set(line.strip()) == {"="})]
    return "\n".join(lines)


def load_existing_file(target_path: str | Path) -> str:
    return FileSnapshot.read(target_path).text


def apply_reviewed_file_change(
    context: ToolContext,
    file_path: str,
    target_path: str | Path,
    next_content: str,
    *,
    base: FileSnapshot | None = None,
) -> ToolResult:
    target = Path(target_path)
    if base is None:
        base = FileSnapshot.read(target)
    previous_content = base.text
    unchanged = base.raw is not None and previous_content == next_content
    if not unchanged and context.permissions is not None:
        diff = (f"Create empty file {file_path}" if base.raw is None and not next_content
                else build_unified_diff(file_path, previous_content, next_content))
        context.permissions.ensure_edit(str(target), diff)

    conflict = f"{file_path} changed since the edit was prepared. Read the current file and prepare a new edit."
    # Serialize the final check and write across this process's reviewed tools.
    # The human approval above holds no lock.
    with _commit_lock:
        if FileSnapshot.read(target) != base:
            return ToolResult(ok=False, output=conflict)
        if unchanged:
            return ToolResult(ok=True, output=f"No changes needed for {file_path}")
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            with target.open("x" if base.raw is None else "w", encoding="utf-8") as stream:
                stream.write(next_content)
        except FileExistsError:
            return ToolResult(ok=False, output=conflict)
    return ToolResult(ok=True, output=f"Applied reviewed changes to {file_path}")
