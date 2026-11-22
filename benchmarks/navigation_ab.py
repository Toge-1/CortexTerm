"""Small real-model, paired read-tool experiment; not SWE-bench.

Four actual repository diagnosis tasks, two tools, <=6 model rounds per arm.
Uses existing runtime credentials in memory only; persists no request headers.
"""
from __future__ import annotations
import importlib.util
import argparse
from dataclasses import replace
import json
import os
from pathlib import Path
import shutil
import sys
import time
from concurrent.futures import ThreadPoolExecutor

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
OUT = ROOT / "artifacts/optimization_20261017"

TASKS = [
    {"id": "autosave_failure", "file": "cortexterm/session.py", "symbol": "save_if_needed",
     "question": "AutosaveManager is dirty and the interval has elapsed, but save_session returns False. In save_if_needed, does it clear dirty or advance last-save time? Return exactly {\"clears_dirty\":boolean,\"advances_time\":boolean}.",
     "expected": {"clears_dirty": False, "advances_time": False}},
    {"id": "broken_latest", "file": "cortexterm/session.py", "symbol": "get_latest_session",
     "question": "The newest matching workspace session is corrupt and load_session returns None. Does get_latest_session try an older matching session? Return exactly {\"tries_older\":boolean}.",
     "expected": {"tries_older": False}},
    {"id": "compaction_boundary", "file": "cortexterm/context_manager.py", "symbol": "_compact_messages_pi",
     "question": "In _compact_messages_pi, is the archived full conversation stored under compactedMessages? In anthropic_adapter.py _to_anthropic_messages, is that archived list sent to the model when processing an isCompactionSummary message? Return exactly {\"stores_archive\":boolean,\"sends_archive\":boolean}.",
     "expected": {"stores_archive": True, "sends_archive": False}},
    {"id": "edit_once_scope", "file": "cortexterm/permissions.py", "symbol": "ensure_edit",
     "question": "In ensure_edit, after a user chooses allow_once for a file, does editing the same file again in the same session require another prompt? Does this choice persist to disk via _persist? Return exactly {\"prompts_again\":boolean,\"persists_to_disk\":boolean}.",
     "expected": {"prompts_again": False, "persists_to_disk": False}},
]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--clarified-only", action="store_true", help="Ablation: old character reader with explicit coordinate documentation")
    options = parser.parse_args()
    from cortexterm.config import load_runtime_config
    from cortexterm.anthropic_adapter import AnthropicModelAdapter
    from cortexterm.tooling import ToolRegistry, ToolContext
    from cortexterm.tools.grep_files import grep_files_tool
    from cortexterm.tools.read_file import read_file_tool
    runtime = load_runtime_config(ROOT)
    runtime = {**runtime, "maxOutputTokens": 4096}
    os.environ["CORTEXTERM_MAX_RETRIES"] = "0"
    os.environ["CORTEXTERM_REQUEST_TIMEOUT_SECONDS"] = "45"
    snapshot = OUT / "navigation-source"
    for name in {t["file"] for t in TASKS} | {"cortexterm/anthropic_adapter.py"}:
        target = snapshot / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            shutil.copyfile(ROOT / name, target)
    spec = importlib.util.spec_from_file_location("baseline_read", OUT / "baseline/cortexterm/tools/read_file.py")
    old = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(old)
    clarified = replace(old.read_file_tool, description="Read a UTF-8 file using offset/limit for 0-based CHARACTER paging, NOT line numbers. Default limit is 8000 characters, maximum 20000. Search results are line numbers; they cannot be passed directly as offset. Use character pages to locate the content.")
    (OUT / "navigation-tasks.json").write_text(json.dumps(TASKS, ensure_ascii=False, indent=2), encoding="utf-8")

    class Metered(AnthropicModelAdapter):
        def __init__(self, tools):
            super().__init__(runtime, tools)
            self.usage = []
        def _request(self, body):
            start = time.perf_counter()
            data = super()._request(body)
            self.usage.append({"seconds": time.perf_counter()-start, "usage": data.get("usage", {}), "stop_reason": data.get("stop_reason")})
            return data

    def run(task, arm):
        reader = {"before": old.read_file_tool, "after": read_file_tool, "clarified": clarified}[arm]
        registry = ToolRegistry([grep_files_tool, reader])
        adapter = Metered(registry)
        messages = [{"role": "system", "content": "Inspect the supplied repository using the available read-only tools. Answer the code behavior question accurately and concisely. Use code evidence, not guesses. Return only the requested JSON when finished. You have at most 6 model turns; use the tools efficiently."},
                    {"role": "user", "content": f"Investigate {task['file']}, function {task['symbol']}. {task['question']}"}]
        result = {"task": task["id"], "arm": arm, "model": runtime["model"], "tools": [], "usage": adapter.usage, "answer": "", "correct": False}
        start = time.perf_counter()
        try:
            for turn in range(6):
                step = adapter.next(messages)
                if step.type != "tool_calls":
                    if step.content.strip():
                        result["answer"] = step.content
                        raw = step.content.strip()
                        if raw.startswith("```"):
                            raw = raw.split("\n", 1)[1].rsplit("```", 1)[0].strip()
                        try:
                            result["correct"] = json.loads(raw) == task["expected"]
                        except ValueError:
                            pass
                        break
                    result["error"] = "empty model response"
                    break
                if len(result["tools"]) + len(step.calls) > 24:
                    result["error"] = "tool budget exhausted"
                    break
                if step.content:
                    messages.append({"role": "assistant_progress", "content": step.content})
                for i, call in enumerate(step.calls):
                    msg = {"role": "assistant_tool_call", "toolUseId": call["id"], "toolName": call["toolName"], "input": call["input"]}
                    if i == 0:
                        msg["thinkingBlocks"] = step.thinkingBlocks
                    messages.append(msg)
                for call in step.calls:
                    response = registry.execute(call["toolName"], call["input"], ToolContext(cwd=str(snapshot)))
                    result["tools"].append({"name": call["toolName"], "input": call["input"], "ok": response.ok, "output_chars": len(response.output), "output": response.output})
                    messages.append({"role": "tool_result", "toolUseId": call["id"], "content": response.output, "isError": not response.ok})
            else:
                result["error"] = "model round budget exhausted"
        except Exception as e:
            # No headers, config or credentials are serialized.
            error = str(e)
            for key in ("apiKey", "authToken"):
                if runtime.get(key):
                    error = error.replace(runtime[key], "[redacted]")
            result["error"] = error
        result["wall_seconds"] = time.perf_counter() - start
        path = OUT / f"navigation-{task['id']}-{arm}.json"
        path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({k: result[k] for k in ("task", "arm", "correct", "wall_seconds")} | {"calls": len(result["tools"]), "error": result.get("error")}), flush=True)
        return result

    # AB / BA order alternates; two independent tasks in flight, each arm sequential.
    def pair(index):
        task = TASKS[index]
        order = ["clarified"] if options.clarified_only else (["before", "after"] if index % 2 == 0 else ["after", "before"])
        return [run(task, arm) for arm in order]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [r for pair_result in pool.map(pair, range(len(TASKS))) for r in pair_result]
    filename = "navigation-clarified.json" if options.clarified_only else "navigation-live.json"
    (OUT / filename).write_text(json.dumps({"method": "four fixed repository diagnosis tasks, 2 read-only tools, 6 model rounds maximum; paired AB/BA; no retries, no shell, no edits; not a coding-repair benchmark", "results": results}, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
