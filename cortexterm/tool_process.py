"""Launch local tool commands under the Windows workspace policy."""

from __future__ import annotations

import base64
import ctypes
import json
import os
import subprocess
import sys
import tempfile
import threading
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import Sequence

from cortexterm import mxc_runtime


WRITE_DIRS_PROPERTY = {
    "type": "array",
    "items": {"type": "string"},
    "description": "Windows only. Additional output directories for this invocation, absolute or relative to the workspace. "
                   "Request only the specific directories the user intends to write. Requires explicit approval.",
}
SANDBOX_PROPERTIES = {"write_dirs": WRITE_DIRS_PROPERTY} if sys.platform == "win32" else {}
_DEVELOPMENT_ENV = (
    "SystemRoot", "SystemDrive", "LOCALAPPDATA", "APPDATA", "USERPROFILE", "HOMEDRIVE", "HOMEPATH",
    "ProgramFiles", "ProgramFiles(x86)", "ProgramW6432", "ProgramData", "windir", "ComSpec", "PATH",
    "PATHEXT", "TEMP", "TMP", "USERNAME", "USERDOMAIN", "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS",
    "VIRTUAL_ENV", "JAVA_HOME", "INCLUDE", "LIB", "LIBPATH",
)


def validate_write_dirs(data: dict) -> list[str]:
    paths = data.get("write_dirs", [])
    if not isinstance(paths, list) or any(not isinstance(p, str) or not p.strip() or "\x00" in p for p in paths):
        raise ValueError("write_dirs must be a list of nonempty directory paths")
    if paths and sys.platform != "win32":
        raise ValueError("write_dirs requires the Windows MXC sandbox")
    return paths


def sandbox_write_hint(output: str) -> str:
    message = output.lower()
    if sys.platform == "win32" and any(text in message for text in (
        "permissionerror", "permission denied", "access is denied", "unauthorizedaccessexception", "拒绝访问",
    )):
        return ("\nIf the task needs an output outside the workspace, request its directory in write_dirs "
                "on a new tool call. Check which steps already completed before retrying.")
    return ""


def _writable_dirs(workspace: str | Path, cwd: Path, argv: list[str], requested: Sequence[str], permissions) -> list[Path]:
    workspace = Path(workspace).resolve()
    protected = mxc_runtime.runtime_root().resolve()
    directories = list(dict.fromkeys((workspace / p).resolve() for p in requested))
    external = [p for p in directories if not p.is_relative_to(workspace)]
    for path in [workspace, *external]:
        if path.is_relative_to(protected):
            raise PermissionError(f"MXC runtime files are read-only: {path}")
        if path.exists() and not path.is_dir():
            raise ValueError(f"Expected a writable directory, got a file: {path}")
    if external:
        if permissions is None:
            raise PermissionError("Approval is required to write outside the workspace: " + ", ".join(map(str, external)))
        permissions.ensure_sandbox_writes(external, argv, cwd)
        for path in external:
            if path.resolve() != path:
                raise PermissionError(f"Output directory changed during approval: {path}")
            path.mkdir(parents=True, exist_ok=True)
            if path.resolve() != path:
                raise PermissionError(f"Output directory changed during approval: {path}")
    return [workspace, *external]


def _policy(workspace: str | Path, cwd: Path, argv: list[str], requested: Sequence[str], permissions, timeout) -> dict:
    writable = _writable_dirs(workspace, cwd, argv, requested, permissions)
    # Build tools may live on other volumes. Ordinary source and tool reads use
    # the user's existing access, while writes require a more specific grant.
    kernel32 = ctypes.windll.kernel32
    mask = kernel32.GetLogicalDrives()
    volumes = [f"{chr(65 + i)}:\\" for i in range(26) if mask & (1 << i)]
    readonly = {Path(volume) for volume in volumes if kernel32.GetDriveTypeW(ctypes.c_wchar_p(volume)) == 3}  # DRIVE_FIXED
    readonly.update(Path(p.anchor) for p in [*writable, cwd] if p.anchor)
    readonly.add(mxc_runtime.runtime_root().resolve())
    readonly.difference_update(writable)
    # A Windows volume-root grant covers the root itself. Named child folders
    # need their own grants to give a drive-root workspace recursive writes.
    for path in tuple(writable):
        if path.parent == path:
            for child in path.iterdir():
                if child.is_dir() and child.resolve() == child and child not in readonly:
                    writable.append(child)
    # The runner supplies a private TEMP. Carry through development-tool paths,
    # without exporting the agent's provider keys to the command.
    env = [f"{key}={os.environ[key]}" for key in _DEVELOPMENT_ENV if key in os.environ]
    env.append("PYTHONIOENCODING=utf-8")
    return {
        "version": "1.0.0",
        "containment": "processcontainer",
        "fallback": {"allowDaclMutation": False},
        "process": {"commandLine": subprocess.list2cmdline(argv), "cwd": str(cwd),
                    "timeout": int((timeout + 2) * 1000) if timeout else 0, "env": env},
        "filesystem": {"readwritePaths": list(map(str, writable)), "readonlyPaths": sorted(map(str, readonly))},
        "processContainer": {"capabilities": ["registryRead"]},
        "ui": {"disable": False, "clipboard": "none", "injection": False},
        # This is a filesystem-write sandbox. Preserve package downloads and
        # access to development servers, including servers on host loopback.
        "network": {"egress": {"default": "allow"}, "ingress": {"default": "allow", "hostLoopback": "allow"}},
    }


@contextmanager
def _invocation(argv, workspace, cwd, write_dirs, permissions, timeout):
    if sys.platform != "win32":
        if write_dirs:
            raise ValueError("write_dirs requires the Windows MXC sandbox")
        yield argv, cwd
        return
    runner = mxc_runtime.executor()
    policy = _policy(workspace, Path(cwd).resolve(), argv, write_dirs, permissions, timeout)
    document = json.dumps(policy, ensure_ascii=False).encode("utf-8")
    args = [str(runner), "--config-base64", base64.b64encode(document).decode("ascii")]
    if len(subprocess.list2cmdline(args).encode("utf-16-le")) < 65532:
        yield args, runner.parent
        return
    # Keep Windows' command-line limit available to the workload itself.
    with tempfile.TemporaryDirectory(dir=runner.parent) as directory:
        config = Path(directory) / "policy.json"
        config.write_bytes(document)
        yield [str(runner), "--config", str(config)], runner.parent


def run_tool_process(argv, *, workspace, cwd, timeout, write_dirs=(), permissions=None, **options):
    with _invocation(argv, workspace, cwd, write_dirs, permissions, timeout) as (command, launcher_cwd):
        return subprocess.run(command, cwd=launcher_cwd, timeout=timeout, **options)


def start_tool_process(argv, *, workspace, cwd, write_dirs=(), permissions=None, **options):
    with ExitStack() as stack:
        command, launcher_cwd = stack.enter_context(_invocation(argv, workspace, cwd, write_dirs, permissions, None))
        if sys.platform == "win32":
            # Background stderr is discarded. Report an unsupported policy now.
            probe = subprocess.run([command[0], "--probe", *command[1:]], cwd=launcher_cwd,
                                   capture_output=True, encoding="utf-8", errors="replace", timeout=15)
            if probe.returncode:
                raise RuntimeError(f"Windows MXC cannot start this background command: {probe.stderr or probe.stdout}")
        child = subprocess.Popen(command, cwd=launcher_cwd, **options)
        if sys.platform == "win32" and "--config" in command[:2]:
            # A long command has an on-disk policy. Keep it until the runner exits.
            resources = stack.pop_all()

            def cleanup():
                with resources:
                    child.wait()

            threading.Thread(target=cleanup, daemon=True).start()
        return child
