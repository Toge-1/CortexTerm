"""Bounded, offline evidence collection; does not call an LLM or edit app state.

Run from the repository: python benchmarks/resume_evidence.py
The stdio server is a fault-injection fixture, not an external MCP product.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import logging
import math
import os
from pathlib import Path
import platform
import statistics
import subprocess
import sys
import threading
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def fixture_server(protocol):
    """Independent wire fixture, including fragmented frames and server death."""
    wire_lock = threading.Lock()

    def respond(message, fragmented=False):
        body = json.dumps(message, ensure_ascii=False).encode("utf-8")
        wire = body + b"\n" if protocol == "newline-json" else (
            f"Content-Length: {len(body)}\r\n\r\n".encode() + body
        )
        with wire_lock:
            if fragmented:
                cut = 5 if protocol == "newline-json" else wire.index(b"\r\n\r\n") + 9
                sys.stdout.buffer.write(wire[:cut])
                sys.stdout.buffer.flush()
                time.sleep(0.03)
                sys.stdout.buffer.write(wire[cut:])
            else:
                sys.stdout.buffer.write(wire)
            sys.stdout.buffer.flush()

    def handle(message):
        method, mid = message.get("method"), message.get("id")
        params = message.get("params", {})
        if mid is None:
            return
        if method == "hold":
            return
        if method == "exit":
            os._exit(23)
        if method == "error":
            respond({"jsonrpc": "2.0", "id": mid, "error": {"code": -32000, "message": "injected tool failure"}})
            return
        if method == "initialize":
            value = {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}}, "serverInfo": {"name": "evidence-fixture", "version": "1"}}
        elif method == "tools/list":
            value = {"tools": [{"name": "echo", "description": "echo", "inputSchema": {"type": "object"}}]}
        elif method == "tools/call":
            value = {"content": [{"type": "text", "text": params["arguments"]["text"]}]}
        else:
            time.sleep(params.get("delay_ms", 0) / 1000)
            value = params
        respond({"jsonrpc": "2.0", "id": mid, "result": value}, method == "fragment")

    while True:
        line = sys.stdin.buffer.readline()
        if not line:
            return
        if protocol == "newline-json":
            message = json.loads(line)
        else:
            length = int(line.decode().split(":", 1)[1])
            while sys.stdin.buffer.readline().strip():
                pass
            message = json.loads(sys.stdin.buffer.read(length))
        threading.Thread(target=handle, args=(message,), daemon=True).start()


def distribution(values):
    ordered = sorted(values)
    return {"n": len(values), "p50_ms": statistics.median(values),
            "p95_ms": ordered[math.ceil(.95 * len(ordered)) - 1], "max_ms": max(values)}


def measure_mcp(protocol):
    from cortexterm.mcp import StdioMcpClient

    @contextmanager
    def connected():
        client = StdioMcpClient("evidence-fixture", {
            "command": sys.executable, "args": [str(Path(__file__).resolve()), "--server", protocol],
            "protocol": protocol,
        }, str(ROOT))
        try:
            client.start()
            yield client
        finally:
            client.close()

    def error_of(fn):
        try:
            fn()
            return ""
        except Exception as error:
            return str(error)

    data = {"protocol": protocol, "fixture": "local Python subprocess; no LLM or remote network"}
    with connected() as client:
        data["discovery_and_unicode_tool"] = client.list_tools()[0]["name"] == "echo" and client.call_tool("echo", {"text": "中文✓"}).output == "中文✓"
        durations, matched = [], 0
        for i in range(500):
            payload = {"sequence": i, "text": "中文-x" * 64}
            started = time.perf_counter()
            actual = client.request("echo", payload)
            durations.append((time.perf_counter() - started) * 1000)
            matched += actual == payload
        data["sequential"] = {**distribution(durations), "matched": matched}

        def one(i):
            payload = {"sequence": i, "text": "中文-x" * 64, "delay_ms": [12, 0, 8, 4][i % 4]}
            started = time.perf_counter()
            try:
                actual = client.request("echo", payload, timeout_seconds=3)
                return i, actual == payload, (time.perf_counter() - started) * 1000, ""
            except Exception as error:
                return i, False, (time.perf_counter() - started) * 1000, str(error)

        started = time.perf_counter()
        with ThreadPoolExecutor(max_workers=8) as pool:
            completed = [future.result() for future in as_completed([pool.submit(one, i) for i in range(500)])]
        data["concurrent"] = {**distribution([r[2] for r in completed]), "workers": 8,
            "matched": sum(r[1] for r in completed), "wall_seconds": time.perf_counter() - started,
            "completion_order_not_submission_order": [r[0] for r in completed] != list(range(500)),
            "first_errors": [r[3] for r in completed if r[3]][:3],
            "injected_service_delays_ms": [0, 4, 8, 12]}
        started = time.perf_counter()
        timeout = error_of(lambda: client.request("echo", {"delay_ms": 150}, timeout_seconds=.03))
        data["timeout"] = {"reported": "timed out" in timeout, "elapsed_ms": (time.perf_counter() - started) * 1000,
                           "pending_after_timeout": len(client._pending)}
        time.sleep(.20)  # Deliberately let the expired reply arrive.
        data["late_reply_isolated"] = client.request("echo", {"probe": 42}) == {"probe": 42}
        data["remote_error_reported"] = "injected tool failure" in error_of(lambda: client.request("error", {}))
        data["usable_after_error"] = client.request("echo", {"probe": 43}) == {"probe": 43}

    with connected() as client:
        with ThreadPoolExecutor(max_workers=8) as pool:
            waiting = [pool.submit(error_of, lambda: client.request("hold", {}, timeout_seconds=4)) for _ in range(8)]
            deadline = time.monotonic() + 2
            while len(client._pending) < 8 and time.monotonic() < deadline:
                time.sleep(.005)
            pending_before = len(client._pending)
            started = time.perf_counter()
            exit_error = error_of(lambda: client.request("exit", {}, timeout_seconds=4))
            errors = [f.result(timeout=5) for f in waiting]
            data["server_exit"] = {"pending_before": pending_before, "waiters_woken": sum("process exited" in e for e in errors),
                "elapsed_ms": (time.perf_counter() - started) * 1000, "exit_request_error": exit_error,
                "actual_exit_code": client.process.wait(timeout=2), "pending_after": len(client._pending)}

    with connected() as client:
        payload = {"text": "fragmented-中文" * 100}
        started = time.perf_counter()
        try:
            actual = client.request("fragment", payload, timeout_seconds=1)
            data["fragmented_frame"] = {"passed": actual == payload}
        except Exception as error:
            data["fragmented_frame"] = {"passed": False, "error": str(error)}
        data["fragmented_frame"].update(elapsed_ms=(time.perf_counter() - started) * 1000,
                                         server_still_alive=client.process.poll() is None)
    return data


def agent_contracts():
    from cortexterm.agent_loop import run_agent_turn
    from cortexterm.context_manager import ContextManager
    from cortexterm.tooling import ToolDefinition, ToolRegistry, ToolResult
    from cortexterm.types import AgentStep, StepDiagnostics

    class Scripted:
        def __init__(self, steps):
            self.steps, self.calls, self.seen, self.summaries = steps, 0, [], 0
        def next(self, messages):
            self.seen.append(list(messages))
            value = self.steps[min(self.calls, len(self.steps) - 1)]
            self.calls += 1
            if isinstance(value, Exception):
                raise value
            return value
        def summarize(self, prompt, *, max_tokens):
            self.summaries += 1
            raise TimeoutError("injected summary timeout")

    final = AgentStep(type="assistant", content="fixture-complete", kind="final")
    empty = AgentStep(type="assistant", content="")
    progress = AgentStep(type="assistant", content="working", kind="progress")
    def thinking(reason):
        return AgentStep(type="assistant", diagnostics=StepDiagnostics(stopReason=reason, ignoredBlockTypes=["thinking"]))
    def call(name):
        return AgentStep(type="tool_calls", calls=[{"id": "c1", "toolName": name, "input": {}}])
    def failed_tool(value, context):
        raise RuntimeError("injected tool exception")
    registry = ToolRegistry([ToolDefinition(name="fail", description="fault fixture", input_schema={}, validator=lambda x:x, run=failed_tool)])
    cases = [
        ("two_empty_responses_then_final", [empty, empty, final], 3, "fixture-complete", 20),
        ("persistent_empty_stops", [empty], 3, "turn was stopped", 20),
        ("three_pause_turn_then_final", [thinking("pause_turn")] * 3 + [final], 4, "fixture-complete", 20),
        ("three_max_tokens_then_final", [thinking("max_tokens")] * 3 + [final], 4, "fixture-complete", 20),
        ("persistent_thinking_stops", [thinking("max_tokens")], 6, "turn was stopped", 20),
        ("progress_does_not_finish_turn", [progress, progress, final], 3, "fixture-complete", 20),
        ("step_budget_stops_loop", [progress], 5, "maximum tool step limit", 5),
        ("network_error_is_reported", [ConnectionError("fixture")], 1, "Network error", 20),
        ("api_timeout_is_reported", [TimeoutError("fixture")], 1, "Model API timeout", 20),
        ("tool_exception_returned_to_model", [call("fail"), final], 2, "fixture-complete", 20),
        ("unknown_tool_returned_to_model", [call("unknown"), final], 2, "fixture-complete", 20),
    ]
    results = []
    for name, steps, expected_calls, ending, budget in cases:
        model = Scripted(steps)
        messages = run_agent_turn(model=model, tools=registry, messages=[{"role": "user", "content": "fixture"}], cwd=str(ROOT), max_steps=budget)
        passed = model.calls == expected_calls and ending in messages[-1]["content"]
        if "returned_to_model" in name:
            passed &= any(m.get("isError") for m in model.seen[-1] if m["role"] == "tool_result")
        results.append({"case": name, "passed": passed, "model_calls": model.calls})
    original = [{"role": "system", "content": "fixture-system"}] + [
        {"role": "user" if i % 2 == 0 else "assistant", "content": f"{i}:" + "history " * 500} for i in range(20)]
    model = Scripted([progress, final])
    manager = ContextManager(context_window=2000, reserve_tokens=500, keep_recent_tokens=300)
    events = []
    messages = run_agent_turn(model=model, tools=registry, messages=original, cwd=str(ROOT), context_manager=manager,
                              on_context_event=lambda event, detail: events.append(event))
    results.append({"case": "failed_compaction_keeps_history_and_does_not_retry_this_turn",
                    "passed": model.summaries == 1 and model.seen[0] == original and messages[:len(original)] == original and "compact_failed" in events,
                    "summary_calls": model.summaries})
    return {"scope": "scripted model; control-flow contracts only, not real-model task success", "cases": results}


def render_scaling():
    import cortexterm.tui.transcript as transcript
    from cortexterm.tui.types import TranscriptEntry
    results = []
    for count in [100, 500, 501, 502, 2000]:
        entries = []
        for i in range(count):
            kind = ["user", "assistant", "tool"][i % 3]
            body = (f"Message {i}: 中文检索与代码测试. " + "example " * 18 + "\n- first\n- second")
            entries.append(TranscriptEntry(id=i, kind=kind, body=body, toolName="read_file" if kind == "tool" else None, status="success" if kind == "tool" else None))
        def clear():
            transcript._entry_cache.clear()
            transcript._screen_line_cache.clear()
            transcript._line_count_cache.clear()
        def render():
            return transcript.render_transcript(entries, scroll_offset=0, window_size=30, width=100)
        cold = []
        for _ in range(3):
            clear()
            started = time.perf_counter()
            expected = render()
            cold.append((time.perf_counter() - started) * 1000)
        warm = []
        for _ in range(10):
            started = time.perf_counter()
            actual = render()
            warm.append((time.perf_counter() - started) * 1000)
            assert actual == expected
        with patch.object(transcript, "_render_transcript_entry", wraps=transcript._render_transcript_entry) as spy:
            render()
            rerendered = spy.call_count
        results.append({"entries": count, "cold": distribution(cold), "warm_unchanged": distribution(warm),
                        "entry_renders_per_unchanged_redraw": rerendered, "output_lines": len(expected.splitlines())})
    return {"scope": "synthetic mixed CJK/English transcript; render function only, not terminal IO/frame rate",
            "width_columns": 100, "viewport_lines": 30, "results": results}


def session_inventory(home):
    rows = []
    for path in sorted((home / ".cortexterm" / "sessions").glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        messages = data.get("messages", [])
        rows.append({"file": path.name, "bytes": path.stat().st_size, "messages": len(messages),
                     "compaction_summaries": sum(bool(m.get("isCompactionSummary")) for m in messages)})
    return {"scope": "metadata only; no message text exported", "sessions": rows}


def confirm_findings():
    """Reproduce failures and isolate cache churn without changing source files."""
    from cortexterm.mcp import StdioMcpClient
    import cortexterm.tui.transcript as transcript
    from cortexterm.tui.types import TranscriptEntry
    result = {"fragment_repeat": []}
    for protocol in ["newline-json", "content-length"]:
        for attempt in range(3):
            client = StdioMcpClient("verify-fixture", {"command": sys.executable,
                "args": [str(Path(__file__).resolve()), "--server", protocol], "protocol": protocol}, str(ROOT))
            try:
                client.start()
                payload = {"text": "split-中文" * 100}
                row = {"protocol": protocol, "attempt": attempt + 1}
                try:
                    row["matched"] = client.request("fragment", payload, timeout_seconds=1) == payload
                except Exception as error:
                    row.update(matched=False, error=str(error))
                row["server_alive"] = client.process.poll() is None
                result["fragment_repeat"].append(row)
            finally:
                client.close()
    entries = [TranscriptEntry(id=i, kind=["user", "assistant", "tool"][i % 3],
        body=(f"Message {i}: 中文检索与代码测试. " + "example " * 18 + "\n- first\n- second"),
        toolName="read_file" if i % 3 == 2 else None, status="success" if i % 3 == 2 else None) for i in range(2000)]
    diagnostic = {"scope": "Runtime-only counterfactual; product code unchanged; not a validated product fix", "entries": 2000, "runs": []}
    outputs = []
    for limit in [500, 5000, 500]:
        with patch.object(transcript, "_CACHE_MAX_SIZE", limit):
            transcript._entry_cache.clear()
            transcript._screen_line_cache.clear()
            transcript._line_count_cache.clear()
            outputs.append(transcript.render_transcript(entries, 0, 30, 100))
            times = []
            for _ in range(5):
                started = time.perf_counter()
                actual = transcript.render_transcript(entries, 0, 30, 100)
                times.append((time.perf_counter() - started) * 1000)
                assert actual == outputs[-1]
            with patch.object(transcript, "_render_transcript_entry", wraps=transcript._render_transcript_entry) as spy:
                transcript.render_transcript(entries, 0, 30, 100)
                rerendered = spy.call_count
            diagnostic["runs"].append({"cache_limit": limit, "p50_ms": statistics.median(times), "samples_ms": times, "entry_renders": rerendered})
    diagnostic["output_identical"] = len(set(outputs)) == 1
    result["cache_diagnostic"] = diagnostic
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--server", choices=["newline-json", "content-length"])
    parser.add_argument("--confirm", action="store_true", help="Only rerun targeted failure and cache diagnostics")
    parser.add_argument("--output", type=Path, default=ROOT / "artifacts" / "resume_evidence_20261016")
    args = parser.parse_args()
    if args.server:
        fixture_server(args.server)
        return
    sys.stdout.reconfigure(encoding="utf-8")
    args.output.mkdir(parents=True, exist_ok=True)
    real_home = Path.home()
    if args.confirm:
        with patch("pathlib.Path.home", return_value=args.output / "isolated-home"):
            logging.disable(logging.CRITICAL)
            confirmation = confirm_findings()
        target = args.output / "confirmation.json"
        target.write_text(json.dumps(confirmation, ensure_ascii=False, indent=2), encoding="utf-8")
        print(str(target))
        return
    result = {"created_at": datetime.now(timezone.utc).isoformat(), "python": sys.version, "platform": platform.platform(),
              "processor": platform.processor(), "logical_cpus": os.cpu_count(),
              "git_head": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
              "source_sha256": {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted((ROOT / "cortexterm").rglob("*.py"))},
              "sessions": session_inventory(real_home)}
    def save():
        (args.output / "measurements.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    with patch("pathlib.Path.home", return_value=args.output / "isolated-home"):
        logging.disable(logging.CRITICAL)
        result["mcp"] = []
        for protocol in ["newline-json", "content-length"]:
            result["mcp"].append(measure_mcp(protocol))
            save()
            print(f"MCP {protocol}: measured", flush=True)
        result["agent"] = agent_contracts()
        save()
        print("Agent fault contracts: measured", flush=True)
        result["tui"] = render_scaling()
        save()
        print("TUI scaling: measured", flush=True)
    print(str(args.output / "measurements.json"))


if __name__ == "__main__":
    main()
