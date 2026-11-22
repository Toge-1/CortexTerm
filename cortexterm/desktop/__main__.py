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
    from .workspace import DesktopWorkspace
    controller = DesktopWorkspace(lambda name, data: write({"event": name, "data": data}))
    controller.startup(args.workspace)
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
                result = controller.dispatch(method, request.get("params", {}))
                write({"id": request["id"], "result": result})
            except Exception as exc:
                write({"id": request.get("id"), "error": str(exc)})
    finally:
        controller.disconnect()


if __name__ == "__main__":
    main()
