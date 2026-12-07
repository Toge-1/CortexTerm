"""Thread-safe desktop sessions and approval handoff, independent of Electron."""
from __future__ import annotations

from contextlib import ExitStack
from copy import deepcopy
from dataclasses import asdict, fields
from pathlib import Path
import re
import subprocess
import threading
import time
import uuid

from cortexterm.agent_loop import run_agent_turn
from cortexterm.anthropic_adapter import AnthropicModelAdapter
from cortexterm.config import load_runtime_config
from cortexterm.context_manager import ContextManager
from cortexterm.memory_v2.runtime import create_memory_manager
from cortexterm.permissions import PermissionManager
from cortexterm.prompt import build_system_prompt, new_user_message
from cortexterm.session import acquire_session_lock, create_new_session, delete_session, list_sessions, load_session, save_session
from cortexterm.session_lock import SessionInUseError
from cortexterm.tools import create_default_tool_registry
from cortexterm.tui.types import TranscriptEntry


def build_services(cwd: str) -> dict:
    error = ""
    try:
        runtime = load_runtime_config(cwd)
    except Exception as exc:
        runtime, error = None, str(exc)
    tools = create_default_tool_registry(cwd, runtime=runtime)
    compaction = (runtime or {}).get("compaction", {})
    return {
        "runtime": runtime, "error": error, "tools": tools,
        "model": AnthropicModelAdapter(runtime, tools) if runtime else None,
        "memory": create_memory_manager(cwd, runtime),
        "context": ContextManager(model=runtime["model"], strategy=compaction.get("strategy", "pi"),
                                  enabled=compaction.get("enabled", True),
                                  reserve_tokens=compaction.get("reserveTokens", 16384),
                                  keep_recent_tokens=compaction.get("keepRecentTokens", 20000)) if runtime else None,
    }


class DesktopController:
    def __init__(self, emit, *, factory=build_services):
        self.emit = emit
        self.factory = factory
        self.lock = threading.RLock()
        self.services = {}
        self.session = self.session_lock = self.permissions = None
        self.cwd = ""
        self.busy = False
        self.status = "就绪"
        self.approval = None
        self.approval_result = None
        self.approval_event = threading.Event()
        self.cancel_event = threading.Event()
        self.worker = None
        self.last_save = 0.0
        self.closed = False
        self.sessions = [asdict(item) for item in list_sessions()]

    def snapshot(self):
        with self.lock:
            runtime = self.services.get("runtime") or {}
            tools = self.services.get("tools")
            return deepcopy({
                "workspace": self.cwd, "sessionId": self.session.session_id if self.session else None,
                "title": next((m.get("content", "")[:70] for m in self.session.messages
                               if m.get("role") == "user"), "新会话") if self.session else "新会话",
                "entries": self.session.transcript_entries if self.session else [],
                "followups": [m["content"] for m in self.session.desktop_followups] if self.session else [],
                "sessions": self.sessions, "busy": self.busy, "status": self.status,
                "stopping": self.cancel_event.is_set() and self.busy,
                "approval": self.approval, "configured": self.services.get("model") is not None,
                "configError": self.services.get("error", ""), "model": runtime.get("model", "尚未配置模型"),
                "baseUrl": runtime.get("baseUrl", ""),
                "skills": [{"name": s.get("name", ""), "description": s.get("description", "")}
                           for s in tools.get_skills()] if tools else [],
                "mcp": [{k: s.get(k) for k in ("name", "status", "toolCount", "error")} for s in tools.get_mcp_servers()] if tools else [],
                "toolCount": len(tools.list()) if tools else 0,
                "savedAt": self.last_save,
            })

    def publish(self):
        self.emit("state", self.snapshot())

    def require_idle(self):
        if self.busy:
            raise ValueError("当前任务仍在运行，请先停止或等待任务完成。")

    def open_workspace(self, workspace, session_id=None):
        self.require_idle()
        cwd = str(Path(workspace).expanduser().resolve())
        if not Path(cwd).is_dir():
            raise ValueError("项目目录不存在。")
        if session_id and not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", session_id):
            raise ValueError("无效的会话 ID。")
        if self.session and self.session.session_id == session_id:
            return self.snapshot()
        # Own the destination before loading; a failed switch leaves the old session intact.
        new_session = None
        new_lock = None
        if session_id:
            new_lock = acquire_session_lock(session_id)
            try:
                new_session = load_session(session_id)
                if new_session is None:
                    raise ValueError("会话不存在。")
                cwd = str(Path(new_session.workspace).resolve())
                if not Path(cwd).is_dir():
                    raise ValueError("这个会话的项目目录已不存在。")
            except Exception:
                new_lock.release()
                raise
        else:
            new_session = create_new_session(cwd)
            new_lock = acquire_session_lock(new_session.session_id)
        try:
            services = self.services if cwd == self.cwd and self.services else self.factory(cwd)
            self.save()
        except Exception:
            new_lock.release()
            raise
        if self.session_lock:
            self.session_lock.release()
        if services is not self.services:
            self.dispose_services()
        with self.lock:
            self.cwd, self.services = cwd, services
            self.activate_session(new_session, new_lock, new_session.updated_at if session_id else 0,
                                  PermissionManager(cwd, prompt=self.permission_prompt))
        self.publish()
        return self.snapshot()

    def activate_session(self, session, owner, saved_at, permissions):
        self.permissions = permissions
        self.session, self.session_lock = session, owner
        self.approval = None
        self.cancel_event.clear()
        self.status = "就绪"
        self.last_save = saved_at
        if not session.messages:
            session.messages = [{"role": "system", "content": ""}]
        if not session.transcript_entries:
            session.transcript_entries = self.restore_entries(session.messages)
        for entry in session.transcript_entries:
            if entry.get("status") == "running":
                entry.update(status="error", body=entry.get("body", "") + "\n上一进程已结束，未自动重新执行。")

    def remove_session(self, session_id, workspace=None):
        if not isinstance(session_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", session_id):
            raise ValueError("无效的会话 ID。")
        with self.lock, ExitStack() as cleanup:
            current = self.session is not None and self.session.session_id == session_id
            if not any(s["session_id"] == session_id and Path(s["workspace"]) == Path(workspace or self.cwd)
                       for s in self.sessions):
                raise ValueError("在指定项目中找不到这条会话。")
            if current:
                self.require_idle()
                owner = self.session_lock
                replacement = create_new_session(self.cwd)
                permissions = PermissionManager(self.cwd, prompt=self.permission_prompt)
                replacement_lock = acquire_session_lock(replacement.session_id)
                cleanup.callback(replacement_lock.release)
            else:
                try:
                    owner = acquire_session_lock(session_id)
                except SessionInUseError as exc:
                    raise ValueError("会话正在另一个窗口或终端中使用，关闭该会话后才能删除。") from exc
                cleanup.callback(owner.release)
            if not delete_session(session_id, session_lock=owner):
                raise OSError("删除失败。请检查会话文件是否存在，以及是否有写入权限。")
            if current:
                self.activate_session(replacement, replacement_lock, 0, permissions)
                cleanup.pop_all()  # Ownership passes to the new active session.
                owner.release()
            self.sessions = [asdict(item) for item in list_sessions()]
        self.publish()
        return {"deleted": session_id}

    @staticmethod
    def restore_entries(messages):
        entries = []
        for message in messages:
            role = message.get("role")
            if role not in {"user", "assistant", "assistant_progress", "tool_result"}:
                continue
            if message.get("isCompactionSummary"):
                continue
            entries.append({"id": len(entries) + 1,
                            "kind": {"tool_result": "tool", "assistant_progress": "progress"}.get(role, role),
                            "body": str(message.get("content", "")), "toolName": message.get("toolName"),
                            "status": ("error" if message.get("isError") else "success") if role == "tool_result" else None})
        return entries

    def append(self, kind, body, **fields):
        with self.lock:
            next_id = max((e["id"] for e in self.session.transcript_entries), default=0) + 1
            entry = {"id": next_id, "kind": kind, "body": body, **fields}
            self.session.transcript_entries.append(entry)
        self.publish()
        return entry

    def permission_prompt(self, request):
        with self.lock:
            if self.cancel_event.is_set():
                raise RuntimeError("用户已停止任务。")
            self.approval_event.clear()
            self.approval_result = None
            self.approval = {**deepcopy(request), "id": uuid.uuid4().hex}
            self.status = "等待你的审批"
        self.publish()
        self.approval_event.wait()
        with self.lock:
            result = self.approval_result
            self.approval = None
            self.status = "正在执行"
        self.publish()
        if self.cancel_event.is_set() or result is None:
            raise RuntimeError("用户已停止任务。")
        return result

    def approve(self, request_id, decision, feedback=""):
        with self.lock:
            if not self.approval or self.approval["id"] != request_id or self.approval_result is not None:
                raise ValueError("这条审批已失效或已处理。")
            if decision not in {c["decision"] for c in self.approval["choices"]}:
                raise ValueError("无效的审批选项。")
            if decision == "deny_with_feedback" and not feedback.strip():
                raise ValueError("请填写修改意见。")
            self.approval_result = {"decision": decision, "feedback": feedback[:10000]}
            self.approval_event.set()
        return {"accepted": True}

    def send(self, text):
        if self.session is None:
            raise ValueError("请先打开一个项目。")
        if not self.services.get("model"):
            raise ValueError("请先配置模型 API，然后重新加载配置。")
        text = str(text).strip()
        if not text or len(text) > 200000:
            raise ValueError("消息不能为空，且不能超过 200000 字符。")
        with self.lock:
            if self.busy and self.cancel_event.is_set():
                raise ValueError("正在停止任务，请稍后发送。")
            self.session.desktop_followups.append(new_user_message(text))
            start = not self.busy
            if start:
                self.cancel_event.clear()
                self.busy, self.status = True, "正在思考"
                self._consume_followups(first_only=True)
        self.publish()
        try:
            self.save()
        except OSError as exc:
            self.append("progress", f"暂时无法保存会话：{exc}。任务仍会继续，结束时再次尝试保存。", status="error")
        if start:
            self.worker = threading.Thread(target=self.run_turn, daemon=True, name="desktop-agent")
            self.worker.start()
        return {"accepted": True}

    def _consume_followups(self, *, first_only=False):
        # Update saved model context and transcript together, including during a turn.
        queue = self.session.desktop_followups
        if not queue:
            return []
        count = 1 if first_only else len(queue)
        messages = queue[:count]
        del queue[:count]
        next_id = max((e["id"] for e in self.session.transcript_entries), default=0) + 1
        for index, message in enumerate(messages):
            self.session.messages.append(message)
            text = message["content"]
            self.session.history.append(text)
            self.session.transcript_entries.append({"id": next_id + index, "kind": "user", "body": text})
        return messages

    def take_followups(self):
        with self.lock:
            messages = [] if self.cancel_event.is_set() else self._consume_followups()
        if messages:
            self.publish()
        return messages

    def withdraw_followups(self):
        with self.lock:
            messages = self.session.desktop_followups[:]
            self.session.desktop_followups.clear()
            try:
                self.save()
            except Exception:
                self.session.desktop_followups[:] = messages
                raise
        self.publish()
        return [message["content"] for message in messages]

    def run_turn(self):
        while True:
            self._run_one_turn()
            with self.lock:
                stopped = self.cancel_event.is_set()
                if self.session.desktop_followups and not stopped:
                    # The previous request already returned its final answer.
                    self._consume_followups(first_only=True)
                    self.status = "正在思考"
                    again = True
                else:
                    self.busy, self.status = False, "已停止" if stopped else "就绪"
                    again = False
            self.publish()
            if not again:
                return

    def _run_one_turn(self):
        pending = {}
        def tool_start(name, tool_input):
            self.status = f"正在执行 {name}"
            entry = self.append("tool", "", toolName=name, input=deepcopy(tool_input), status="running")
            pending.setdefault(name, []).append(entry)
        def tool_result(name, output, is_error):
            with self.lock:
                entries = pending.get(name, [])
                if entries:
                    entries.pop(0).update(body=output, status="error" if is_error else "success")
                self.status = "正在思考"
            self.publish()
        def checkpoint(messages):
            with self.lock:
                self.session.messages = deepcopy(messages)
            if time.time() - self.last_save >= 30:
                self.save()
        def context_event(event, payload):
            labels = {"compact_start": "正在压缩上下文", "compact_done": "上下文压缩完成",
                      "compact_retry": "正在重试上下文压缩", "context_blocked": "上下文超出预算，任务已暂停",
                      "compact_failed": "上下文压缩失败，原文已保留"}
            self.append("progress", labels.get(event, event))
        try:
            tools, memory = self.services["tools"], self.services.get("memory")
            self.permissions.begin_turn()
            prompt = build_system_prompt(self.cwd, self.permissions.get_summary(), {
                "skills": tools.get_skills(), "mcpServers": tools.get_mcp_servers(),
                "memory_context": memory.get_relevant_context() if memory else ""})
            with self.lock:
                if self.session.messages[0].get("role") == "system" and not self.session.messages[0].get("isCompactionSummary"):
                    self.session.messages[0] = {"role": "system", "content": prompt}
                else:
                    self.session.messages.insert(0, {"role": "system", "content": prompt})
                messages = deepcopy(self.session.messages)
            result = run_agent_turn(model=self.services["model"], tools=tools, messages=messages,
                cwd=self.cwd, permissions=self.permissions, context_manager=self.services.get("context"),
                on_tool_start=tool_start, on_tool_result=tool_result,
                on_assistant_message=lambda text: self.append("assistant", text),
                on_progress_message=lambda text: self.append("progress", text), on_context_event=context_event,
                memory_service=getattr(memory, "v2", None), memory_session=self.session.session_id,
                cancel_event=self.cancel_event, on_checkpoint=checkpoint, take_followups=self.take_followups)
            checkpoint(result)
        except Exception as exc:
            self.append("progress", f"任务执行失败：{exc}", status="error")
        finally:
            self.permissions.end_turn()
            with self.lock:
                for entries in pending.values():
                    for entry in entries:
                        entry.update(status="error", body="任务已结束，工具未返回结果。")
                self.approval = None
            try:
                self.save()
            except Exception as exc:
                self.append("progress", f"会话保存失败：{exc}", status="error")

    def cancel(self):
        with self.lock:
            if self.busy:
                self.cancel_event.set()
                self.status = "正在停止，等待当前请求或工具返回"
                self.approval_event.set()
        self.publish()
        return {"accepted": True}

    def save(self):
        if not self.session or not self.session.has_meaningful_content():
            return
        with self.lock:
            self.session.permissions_summary = self.permissions.get_summary()
            self.session.skills = self.services["tools"].get_skills()
            self.session.mcp_servers = self.services["tools"].get_mcp_servers()
            snapshot = deepcopy(self.session)
            supported = {f.name for f in fields(TranscriptEntry)}
            snapshot.transcript_entries = [{k: v for k, v in e.items() if k in supported}
                                           for e in snapshot.transcript_entries]
            if not save_session(snapshot, session_lock=self.session_lock):
                raise OSError("无法写入会话文件。")
            self.last_save = time.time()
            self.sessions = [asdict(item) for item in list_sessions()]

    def refresh_config(self):
        self.require_idle()
        services = self.factory(self.cwd)
        self.dispose_services()
        self.services = services
        self.publish()
        return self.snapshot()

    def changes(self):
        def git(*args):
            return subprocess.run(["git", "-C", self.cwd, *args], capture_output=True, encoding="utf8",
                                  errors="replace", timeout=12, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            root = git("rev-parse", "--show-toplevel")
            if root.returncode:
                return {"files": [], "branch": "", "isRepository": False}
            branch = git("branch", "--show-current").stdout.strip() or "detached HEAD"
            raw = git("status", "--porcelain=v1", "--untracked-files=all", "-z", "--", ".").stdout.split("\0")
            files = []
            skip = False
            for row in raw:
                if skip:
                    skip = False
                    continue
                if len(row) < 4:
                    continue
                status, path = row[:2], row[3:]
                skip = "R" in status or "C" in status
                absolute = (Path(root.stdout.strip()) / path).resolve()
                if absolute.is_relative_to(Path(self.cwd)):
                    files.append({"path": absolute.relative_to(self.cwd).as_posix(), "status": status.strip()})
            return {"files": files[:200], "branch": branch, "isRepository": True}
        except (OSError, subprocess.TimeoutExpired) as exc:
            return {"files": [], "branch": "", "isRepository": False, "error": str(exc)}

    def diff(self, path):
        target = (Path(self.cwd) / path).resolve()
        if not target.is_relative_to(Path(self.cwd).resolve()):
            raise ValueError("文件不在当前项目中。")
        result = subprocess.run(["git", "-C", self.cwd, "diff", "--no-ext-diff", "--no-textconv", "--no-color", "HEAD", "--", path],
                                capture_output=True, encoding="utf8", errors="replace", timeout=12,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        content = result.stdout
        kind = "diff"
        if not content and target.is_file():
            with target.open("rb") as stream:
                data = stream.read(180001)
            kind = "binary" if b"\0" in data else "text"
            content = "二进制文件，不展示文本预览。" if kind == "binary" else data.decode("utf8", errors="replace")
            truncated = len(data) > 180000
        else:
            truncated = len(content) > 180000
        return {"path": path, "content": content[:180000], "kind": kind, "truncated": truncated}

    def dispose_services(self):
        memory = self.services.get("memory")
        if getattr(memory, "v2", None):
            memory.v2.close()
        if self.services.get("tools"):
            self.services["tools"].dispose()

    def close(self):
        if self.closed:
            return
        self.require_idle()
        self.save()
        if self.session_lock:
            self.session_lock.release()
        self.dispose_services()
        self.closed = True
