"""Read-only, loopback-only live dashboard for the recall evaluation."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import statistics
import subprocess
import threading
import time
from urllib.parse import urlsplit

GPU_CACHE = {"at": 0, "value": None}
GPU_LOCK = threading.Lock()


def gpu_status():
    with GPU_LOCK:
        if time.monotonic() - GPU_CACHE["at"] > 10:
            try:
                r = subprocess.run(["nvidia-smi", "--query-gpu=utilization.gpu,memory.used,memory.total",
                                    "--format=csv,noheader,nounits"], capture_output=True, text=True,
                                   timeout=3, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                values = [int(v.strip()) for v in r.stdout.splitlines()[0].split(",")]
                GPU_CACHE["value"] = dict(zip(("utilization", "memory_used", "memory_total"), values))
            except (OSError, ValueError, IndexError, subprocess.SubprocessError):
                GPU_CACHE["value"] = None
            GPU_CACHE["at"] = time.monotonic()
        return GPU_CACHE["value"]


def snapshot(folder):
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    result_path = folder / "results.jsonl"
    rows = []
    if result_path.exists():
        for line in result_path.read_text(encoding="utf-8").splitlines():
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                pass  # The writer may be midway through the final line.
    ids = sorted(manifest["settings"]["test_ids"], key=lambda s: hashlib.sha256(
        f"order:{manifest['settings']['seed']}:{s}".encode()).hexdigest())
    by_id = {r["question_id"]: r for r in rows}
    scored = [r for r in rows if r["included_in_recall"]]
    started = datetime.fromisoformat(manifest["created_at"]).timestamp()
    elapsed = max(1, time.time() - started)
    total, done = len(ids), len(by_id)
    log_path = folder / "run.log"
    log = log_path.read_text(encoding="utf-8", errors="replace") if log_path.exists() else ""
    tail = log.splitlines()[-12:]
    heartbeat = max((p.stat().st_mtime for p in (result_path, log_path) if p.exists()), default=started)
    state = "complete" if done == total else "error" if "Traceback (most recent call last)" in "\n".join(log.splitlines()[-50:]) else "stale" if time.time() - heartbeat > 180 else "running"
    arms = {}
    for arm in ("bm25", "e5", "bm25_e5_rrf"):
        def mean(k, metric):
            values = [r["arms"][arm][str(k)]["metrics"]["message"][metric] for r in scored
                      if r["arms"][arm][str(k)]["metrics"]["message"] is not None]
            return statistics.mean(values) if values else None
        arms[arm] = {"recall5": mean(5, "recall"), "hit5": mean(5, "any_hit"),
                     "all5": mean(5, "all_hit"), "recall10": mean(10, "recall")}
    diffs = [r["arms"]["bm25_e5_rrf"]["5"]["metrics"]["message"]["recall"] -
             r["arms"]["bm25"]["5"]["metrics"]["message"]["recall"] for r in scored]
    cases = []
    current = next((i for i in ids if i not in by_id), None)
    for qid in ids:
        r = by_id.get(qid)
        entry = {"id": qid, "state": "current" if qid == current and state == "running" else "pending"}
        if r:
            entry.update(state="done" if r["included_in_recall"] else "excluded", question=r["question"],
                         kind=r["question_type"], exclusion=r.get("exclusion"))
            if r["included_in_recall"]:
                entry["scores"] = {arm: r["arms"][arm]["5"]["metrics"]["message"]["recall"] for arm in arms}
        cases.append(entry)
    return {"state": state, "done": done, "total": total, "scored": len(scored),
            "excluded": done - len(scored), "elapsed": elapsed,
            "rate": done / elapsed * 60, "eta": elapsed / done * (total - done) if done else None,
            "gpu": gpu_status(), "arms": arms, "cases": cases,
            "paired": {"better": sum(d > 0 for d in diffs), "worse": sum(d < 0 for d in diffs),
                       "same": sum(d == 0 for d in diffs)},
            "last_heartbeat": heartbeat, "log": tail, "paid_api_calls": 0,
            "device": manifest["settings"].get("execution", {}).get("device", "CPU"),
            "updated_at": datetime.now(timezone.utc).isoformat()}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--folder", type=Path, default=Path("artifacts/recall-20261101-gpu"))
    p.add_argument("--port", type=int, default=8765)
    args = p.parse_args()
    folder = args.folder.resolve()
    html = Path(__file__).with_suffix(".html")

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            route = urlsplit(self.path).path
            try:
                if route == "/":
                    data, mime = html.read_bytes(), "text/html; charset=utf-8"
                elif route == "/api/status":
                    data, mime = json.dumps(snapshot(folder), ensure_ascii=False).encode(), "application/json; charset=utf-8"
                elif route == "/report":
                    data, mime = (folder / "report.md").read_bytes(), "text/plain; charset=utf-8"
                else:
                    self.send_error(404); return
                self.send_response(200)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers(); self.wfile.write(data)
            except (OSError, ValueError, KeyError) as error:
                self.send_error(503, type(error).__name__)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"Recall dashboard: http://127.0.0.1:{args.port}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
