"""Paired before/after experiments using saved unmodified source.

python benchmarks/optimization_evidence.py
Baseline: artifacts/optimization_20261017/baseline; no network or user state.
"""
from __future__ import annotations
import ast
from contextlib import ExitStack, redirect_stdout
from datetime import datetime, timezone
import hashlib
import importlib.util
import io
import json
import platform
from pathlib import Path
import statistics
import sys
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
OUT = ROOT / "artifacts/optimization_20261017"


def baseline(relative, module_name):
    spec = importlib.util.spec_from_file_location(module_name, OUT / "baseline" / relative)
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def stats(values):
    return {"p50_ms": statistics.median(values), "max_ms": max(values), "samples_ms": values}


def ui_experiment():
    from cortexterm.tui import transcript as new, render_session as screen
    from cortexterm.tui.types import TranscriptEntry
    from cortexterm.tui.state import ScreenState, TtyAppArgs
    from cortexterm.tooling import ToolRegistry
    old = baseline("cortexterm/tui/transcript.py", "cortexterm.tui._before_transcript")
    args = TtyAppArgs(runtime=None, tools=ToolRegistry([]), model=None, messages=[], cwd=str(ROOT), permissions=None)
    rows, equal = [], []
    for count in [500, 2000, 10000]:
        entries = [TranscriptEntry(id=i, kind=["user", "assistant", "tool"][i % 3],
            body=f"Message {i}: 中文代码测试. " + "example " * 18 + "\n- first\n- second",
            toolName="read_file" if i % 3 == 2 else None, status="success" if i % 3 == 2 else None) for i in range(count)]
        state = ScreenState(transcript=entries, show_welcome=False)
        outputs = {}
        for arm, module in [("before", old), ("after", new)]:
            for cache in [module._entry_cache, module._screen_line_cache, module._line_count_cache]:
                cache.clear()
            if hasattr(module, "_TranscriptLayout"):
                module._layout_cache = module._TranscriptLayout()
            with ExitStack() as stack:
                stack.enter_context(patch.object(screen, "render_transcript", module.render_transcript))
                stack.enter_context(patch.object(screen, "get_transcript_visible_entry_ranges", module.get_transcript_visible_entry_ranges))
                stack.enter_context(patch.object(screen, "get_transcript_body_lines", return_value=30))
                stack.enter_context(patch.object(screen, "get_transcript_panel_width", return_value=100))
                def frame():
                    sink = io.StringIO()
                    with redirect_stdout(sink):
                        screen.render_screen(args, state)
                    return sink.getvalue()
                start = time.perf_counter()
                frame()
                cold = (time.perf_counter()-start)*1000
                times = []
                for _ in range(8):
                    start = time.perf_counter()
                    outputs[arm] = frame()
                    times.append((time.perf_counter()-start)*1000)
                with patch.object(module, "_render_transcript_entry", wraps=module._render_transcript_entry) as spy:
                    frame()
                    renders = spy.call_count
                start = time.perf_counter()
                state.transcript_scroll_offset = 12
                outputs[arm+"-scroll"] = frame()
                scroll_ms = (time.perf_counter()-start)*1000
                state.transcript_scroll_offset = 0
                rows.append({"entries": count, "arm": arm, "cold_frame_ms": cold, "warm_frame": stats(times),
                             "scroll_frame_ms": scroll_ms, "entry_renders_per_warm_frame": renders,
                             "render_cache_entries": len(module._screen_line_cache)})
        equal.append({"entries": count, "frame_identical": outputs["before"] == outputs["after"],
                      "scrolled_frame_identical": outputs["before-scroll"] == outputs["after-scroll"]})
    assert all(x["frame_identical"] and x["scrolled_frame_identical"] for x in equal)
    return {"scope": "actual render_screen, normal mode, fresh list snapshot and mouse hit testing; synthetic mixed CJK/English history; stdout in memory, excludes terminal paint; fixed 100-column/30-row transcript viewport", "results": rows, "equivalence": equal}


def navigation_experiment():
    from cortexterm.tools.read_file import read_file_tool as new
    from cortexterm.tooling import ToolContext
    old = baseline("cortexterm/tools/read_file.py", "_before_read").read_file_tool
    context = ToolContext(cwd=str(ROOT))
    samples = []
    # All top-level functions and methods in unchanged production Python files
    # >= 12k chars, 5..80 lines long, starting beyond the first 8k-char page.
    # This deliberately measures late-file navigation, not all code tasks.
    for path in sorted((ROOT / "cortexterm").glob("*.py")):
        if path.name == "mcp.py":
            continue
        content = path.read_text(encoding="utf-8")
        if len(content) < 12000:
            continue
        lines = content.splitlines(keepends=True)
        for node in ast.walk(ast.parse(content)):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) or not 5 <= node.end_lineno-node.lineno+1 <= 80:
                continue
            left = sum(map(len, lines[:node.lineno-1]))
            right = sum(map(len, lines[:node.end_lineno]))
            if left < 8000:
                continue
            name = path.relative_to(ROOT).as_posix()
            outputs, offset, calls = [], 0, 0
            while offset < right:
                result = old.run(old.validator({"path": name, "offset": offset, "limit": 8000}), context)
                assert result.ok
                outputs.append(result.output)
                calls += 1
                offset += 8000
            max_page_outputs = []
            for page_start in range(0, right, 20000):
                response = old.run(old.validator({"path": name, "offset": page_start, "limit": 20000}), context)
                assert response.ok
                max_page_outputs.append(response.output)
            after = new.run(new.validator({"path": name, "start_line": node.lineno, "end_line": node.end_lineno}), context)
            assert after.ok and "TRUNCATED: no" in after.output
            for line_num in range(node.lineno, node.end_lineno+1):
                assert f"{line_num}: {lines[line_num-1].rstrip(chr(10)).rstrip(chr(13))}" in after.output
            samples.append({"file": name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "function": node.name,
                "start_line": node.lineno, "end_line": node.end_lineno, "before_calls": calls, "after_calls": 1,
                "before_output_chars": sum(map(len, outputs)), "after_output_chars": len(after.output),
                "max_page_calls": len(max_page_outputs), "max_page_output_chars": sum(map(len, max_page_outputs))})
    return {"scope": "deterministic tool workflow: known line range, old sequential 8000-character pages vs new exact lines; all matching late-file functions, no LLM; excludes shell alternatives; chars are not token counts", "samples": samples}


def mcp_experiment():
    from cortexterm import mcp as new
    old = baseline("cortexterm/mcp.py", "_before_mcp")
    rows = []
    for arm, module in [("before", old), ("after", new)]:
        for protocol in ["newline-json", "content-length"]:
            for trial in range(3):
                client = module.StdioMcpClient("fragment", {"command": sys.executable, "args": [str(ROOT/"benchmarks/resume_evidence.py"), "--server", protocol], "protocol": protocol}, str(ROOT))
                row = {"arm": arm, "protocol": protocol, "trial": trial}
                try:
                    client.start()
                    payload = {"text": "fragment-中文" * 100}
                    try:
                        row["matched"] = client.request("fragment", payload, timeout_seconds=1) == payload
                        row["usable_after"] = client.request("echo", {"ok": 1}) == {"ok": 1}
                    except Exception as error:
                        row.update(matched=False, error=str(error))
                    row["server_alive"] = client.process.poll() is None
                finally:
                    client.close()
                rows.append(row)
    return {"scope": "real subprocess, first 5 body bytes then 30ms pause, UTF-8 payload; local injected faults", "results": rows}


def main():
    with patch("pathlib.Path.home", return_value=OUT/"isolated-home"):
        results = {"timestamp": datetime.now(timezone.utc).isoformat(), "python": sys.version, "platform": platform.platform(),
                   "ui": ui_experiment(), "navigation": navigation_experiment(), "mcp": mcp_experiment()}
    (OUT/"measurements.json").write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"ui": results["ui"]["results"], "navigation_cases": len(results["navigation"]["samples"]), "mcp": results["mcp"]["results"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
