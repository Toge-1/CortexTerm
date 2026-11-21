"""Private JSON-lines IPC; no network listener and no credentials sent to the renderer."""
import argparse
import json
import sys
import threading


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace", required=True)
    args = parser.parse_args()
    wire = sys.stdout
    wire.reconfigure(encoding="utf8")
    sys.stdin.reconfigure(encoding="utf8")
    sys.stdout = sys.stderr  # Third-party diagnostics cannot corrupt the IPC stream.
    write_lock = threading.Lock()
    def write(value):
        with write_lock:
            wire.write(json.dumps(value, ensure_ascii=False) + "\n")
            wire.flush()
    from .controller import DesktopController
    controller = DesktopController(lambda name, data: write({"event": name, "data": data}))
    try:
        controller.open_workspace(args.workspace)
    except Exception as exc:
        controller.cwd = args.workspace
        controller.services["error"] = str(exc)
        write({"event": "fatal", "data": str(exc)})
    methods = {"snapshot": controller.snapshot, "open_workspace": controller.open_workspace,
               "delete_session": controller.remove_session,
               "send": controller.send, "approve": controller.approve, "cancel": controller.cancel,
               "refresh_config": controller.refresh_config, "changes": controller.changes, "diff": controller.diff}
    try:
        for line in sys.stdin:
            request = {}
            try:
                request = json.loads(line)
                method = request["method"]
                if method == "shutdown":
                    controller.close()
                    write({"id": request["id"], "result": True})
                    return
                if method not in methods:
                    raise ValueError("不支持的操作。")
                result = methods[method](**request.get("params", {}))
                write({"id": request["id"], "result": result})
            except Exception as exc:
                write({"id": request.get("id"), "error": str(exc)})
    finally:
        controller.cancel()
        if controller.worker:
            controller.worker.join(timeout=2)
        if not controller.busy:
            controller.close()


if __name__ == "__main__":
    main()
