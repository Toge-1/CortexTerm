"""Route desktop actions to the selected chat while other chats keep running."""
from dataclasses import asdict
from threading import RLock

from cortexterm.session import list_sessions
from .controller import DesktopController


class DesktopWorkspace:
    def __init__(self, emit, *, controller_factory=DesktopController):
        self.emit = emit
        self.factory = controller_factory
        self.lock = RLock()
        self.live = set()
        self.current = None
        self.rows = {}
        self.revision = 0

    def _controller(self):
        chat = self.factory(lambda name, data: self._changed(chat, name, data))
        return chat

    def startup(self, workspace):
        try:
            self.open_workspace(workspace)
        except Exception as exc:
            # Keep the folder picker available if the previous workspace moved.
            self.current = self._controller()
            self.current.cwd = workspace
            self.current.services["error"] = str(exc)
            self.rows = {r["session_id"]: r for r in self.current.sessions}
            self._publish()

    def snapshot(self):
        with self.lock:
            state = self.current.snapshot()
            activity = []
            rows = self.rows.copy()
            for chat in self.live:
                with chat.lock:
                    if not chat.session or not chat.busy:
                        continue
                    sid = chat.session.session_id
                    title = next((e["body"][:70] for e in chat.session.transcript_entries
                                  if e["kind"] == "user"), "新会话")
                    activity.append({"id": sid, "workspace": chat.cwd, "title": title,
                                     "approval": bool(chat.approval), "status": chat.status})
                    rows.setdefault(sid, {**asdict(chat.session.metadata), "first_message": title})
            return {**state, "sessions": list(rows.values()), "activity": activity,
                    "anyBusy": bool(activity), "revision": self.revision}

    def _publish(self):
        self.revision += 1
        self.emit("state", self.snapshot())

    def _changed(self, chat, _name, _data):
        with self.lock:
            if chat not in self.live:
                return
            sid = chat.session.session_id
            row = next((r for r in chat.sessions if r["session_id"] == sid), None)
            if row:
                self.rows[sid] = row
            if chat is not self.current and not chat.busy:
                chat.close()
                self.live.remove(chat)
            self._publish()

    def open_workspace(self, workspace, session_id=None):
        with self.lock:
            target = next((c for c in self.live if c.session.session_id == session_id), None)
            previous = self.current
            if target is None:
                if previous and previous.session and not previous.busy:
                    target = previous
                else:
                    target = self._controller()
                try:
                    target.open_workspace(workspace, session_id)
                except Exception:
                    if target is not previous:
                        target.close()
                    raise
                self.rows.update((r["session_id"], r) for r in target.sessions)
            self.current = target
            self.live.add(target)
            if previous and previous is not target and not previous.busy:
                previous.close()
                self.live.discard(previous)
            self._publish()
            return self.snapshot()

    def dispatch(self, method, params):
        if method == "snapshot":
            return self.snapshot()
        if method == "open_workspace":
            return self.open_workspace(**params)
        if method == "cancel_all":
            with self.lock:
                for chat in list(self.live):
                    if chat.busy:
                        chat.cancel()
            return True
        chat = self.current
        viewer = params.pop("viewer_id", None)
        if viewer is not None and (not chat.session or viewer != chat.session.session_id):
            if method in {"changes", "diff"}:
                return {"obsolete": True}
            raise ValueError("已切换会话，请在目标会话重试。")
        if method == "delete_session":
            with self.lock:
                sid = params["session_id"]
                if any(c.busy and c.session.session_id == sid for c in self.live):
                    raise ValueError("会话仍在运行，请先停止或等待完成。")
                chat.sessions = [asdict(item) for item in list_sessions()]
                result = chat.remove_session(sid, workspace=params.get("workspace"))
                self.rows.pop(sid, None)
                self._publish()
                return result
        if method in {"send", "approve", "cancel", "withdraw_followups", "changes", "diff", "refresh_config"}:
            result = getattr(chat, method)(**params)
            return self.snapshot() if method == "refresh_config" else result
        raise ValueError("不支持的操作。")

    def close(self):
        with self.lock:
            for chat in self.live:
                chat.require_idle()
            for chat in self.live:
                chat.close()
            self.live.clear()

    def disconnect(self):
        with self.lock:
            chats = list(self.live)
        for chat in chats:
            chat.cancel()
        for chat in chats:
            if chat.worker:
                chat.worker.join(timeout=2)
            if not chat.busy:
                chat.close()
