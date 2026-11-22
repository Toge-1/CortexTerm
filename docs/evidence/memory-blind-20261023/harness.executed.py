"""Bounded blind-authored cross-session recall comparison of real Git revisions.

prepare freezes authors, public inputs, separate answer key and source archives.
run starts isolated sequential workers; report uses deterministic answer checking.
No current product implementation or real user memory is modified.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import time
import traceback

REPO = Path(__file__).resolve().parents[1]
REFS = {"old": "e47913a60afed91d036f75fea9c05c9d96253161",
        "new": "20163aca2a9e327c2eb6eb10b59d4bbe92d82f97"}
TEST_TIME = "2026-10-22T12:00:00+08:00"
HISTORY_TIME = "2026-10-21T09:00:00+08:00"


def dump(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def append(path, value):
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(value, ensure_ascii=False) + "\n")
        handle.flush()


def prepare(out, pilot=None):
    if (out / "manifest.json").exists():
        raise ValueError("Frozen experiment exists; do not overwrite it")
    authors = [out / "authors" / f"blind-{a}.json" for a in "abc"]
    if pilot:
        for p in authors:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes((pilot / "authors" / p.name).read_bytes())
    datasets = [read(p) for p in authors]
    # Interleave authors; all supplied cases are retained, before any model runs.
    cases = [data["cases"][i] for i in range(1 if pilot else 0, 3) for data in datasets]
    public, gold = [], {}
    for case in cases:
        if case["id"] in gold or set(case["expected"]) != set(case["test"]["answer_fields"]):
            raise ValueError("Duplicate ID or inconsistent answer fields")
        public.append({k: case[k] for k in ("id", "category", "history", "test")})
        gold[case["id"]] = {k: case[k] for k in ("expected", "accepted", "rationale")}
    dump(out / "public.frozen.json", public)
    dump(out / "gold.frozen.json", gold)
    for variant, revision in REFS.items():
        archive = subprocess.check_output(["git", "archive", revision, "cortexterm"], cwd=REPO)
        target = out / "sources" / variant
        target.mkdir(parents=True)
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            for member in tar.getmembers():
                if not member.isfile():
                    continue
                dest = (target / member.name).resolve()
                if not dest.is_relative_to(target.resolve()):
                    raise ValueError("Unsafe archive member")
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(tar.extractfile(member).read())
    manifest = {
        "kind": "blind_authored_synthetic_cross_session_recall", "refs": REFS,
        "authors": [{"file": p.name, "sha256": sha(p), "model": "gpt-6.1-sol",
                     "fork_turns": "none"} for p in authors],
        "public_sha256": sha(out / "public.frozen.json"),
        "gold_sha256": sha(out / "gold.frozen.json"),
        "cases": [c["id"] for c in cases], "changes_to_author_cases": [],
        "pre_run_review": "All author data retained unchanged. Holdout excludes the first case from EVERY author already exposed during pilot." if pilot else "All 9 retained; gold checked against histories, including unknown nulls. No edits.",
        "history_time": HISTORY_TIME, "test_time": TEST_TIME,
        "max_api_requests": 180, "network_retries": 0,
        "main_max_output_tokens": 1200, "history_max_steps": 3, "test_max_steps": 5,
        "thinking": "disabled equally on DeepSeek for both main agents and extractor",
        "temperature": 0, "old_startup_memory_tokens": 8000,
        "learning": "One ongoing learning conversation per workspace; a real assistant turn after every user message.",
        "test": "Fresh conversation, same workspace, disk memory only; gold never passed to workers.",
        "background": "Actual capture/process_one/extract/consolidate; drained after each learning turn; no threads/retries.",
        "isolation": "Per-case homes and DBs; independent git repos per workspace; memory tools only; no permission prompts.",
        "scoring": "All fields exact vs frozen expected/accepted; casefold, whitespace, slash and repeated path-separator normalization only. No LLM judge.",
        "limitations": ["Small synthetic dataset, not real sampled sessions or coding repair tasks",
                        "Authors blind to implementations, but prompted to cover memory-relevant scenarios",
                        "Single stochastic run per variant; no significance or universal superiority claim",
                        "Whole deployed memory configurations compared, not isolated causal component ablation",
                        "No executable project actions in learning; common instruction asks to acknowledge context",
                        "All historical turns assigned preceding day to make relative-time questions consistent",
                        "Shared controlled recall system prompt; verbatim memory policy and real tools/implementation from each revision",
                        "Subagent generation tokens not available in API ledger; reported separately as 3 author tasks"],
    }
    initial_used = read(pilot / "budget.json")["used"] if pilot else 0
    manifest.update(pilot=str(pilot) if pilot else None, prior_attempts=initial_used,
                    harness_sha256=sha(Path(__file__)),
                    prompt_revision="v2: shared recall instructions plus original memory policies")
    dump(out / "manifest.json", manifest)
    dump(out / "budget.json", {"used": initial_used, "limit": 180})
    print(json.dumps({"frozen": len(cases), "public_sha256": manifest["public_sha256"]}))


def worker(out, variant, identity):
    sys.path.insert(0, str(out / "sources" / variant))
    from cortexterm import agent_loop, prompt, memory
    from cortexterm.anthropic_adapter import AnthropicModelAdapter
    from cortexterm.config import load_runtime_config
    from cortexterm.tooling import ToolRegistry

    manifest = read(out / "manifest.json")
    if sha(out / "public.frozen.json") != manifest["public_sha256"]:
        raise ValueError("Frozen input changed")
    case = next(c for c in read(out / "public.frozen.json") if c["id"] == identity)
    job = out / "runs" / identity / variant
    job.mkdir(parents=True, exist_ok=False)
    memory.CORTEXTERM_DIR = job / "home" / ".cortexterm"
    prompt._maybe_read = lambda _path: ""  # No unrelated personal/project instructions.
    runtime = {**load_runtime_config(REPO), "maxOutputTokens": 1200, "requestTimeoutSeconds": 45}
    os.environ["CORTEXTERM_MAX_RETRIES"] = "0"
    clock = {"value": HISTORY_TIME}
    if hasattr(agent_loop, "build_runtime_time_context"):
        agent_loop.build_runtime_time_context = lambda: "Current local time: " + clock["value"]
    phase = {"value": "learning", "turn": 0}
    requests = []

    class MeasuredAdapter(AnthropicModelAdapter):
        def _request(self, body):
            budget = read(out / "budget.json")
            if budget["used"] >= budget["limit"]:
                raise RuntimeError("GLOBAL_EVALUATION_BUDGET_EXHAUSTED")
            budget["used"] += 1
            dump(out / "budget.json", budget)  # Workers are strictly sequential.
            body = dict(body)
            if "api.deepseek.com" in runtime["baseUrl"]:
                body["thinking"] = {"type": "disabled"}
            body["temperature"] = 0
            index = len(requests) + 1
            row = {"n": index, "global_n": budget["used"], "phase": phase["value"],
                   "turn": phase["turn"], "ok": False, "request": body}
            start = time.monotonic()
            append(job / "requests.started.jsonl", {k: row[k] for k in ("n", "global_n", "phase", "turn")})
            try:
                data = super()._request(body)
                row.update(ok=True, usage=data.get("usage", {}), stop_reason=data.get("stop_reason"),
                           response=[b for b in data.get("content", []) if b.get("type") not in {"thinking", "redacted_thinking"}])
                return data
            except Exception as exc:
                row.update(error_type=type(exc).__name__, error=str(exc))
                raise
            finally:
                row["seconds"] = round(time.monotonic() - start, 3)
                requests.append({k: v for k, v in row.items() if k not in {"request", "response"}})
                append(job / "requests.jsonl", row)

    if variant == "old":
        from cortexterm.tools.remember import remember_tool
        registry = ToolRegistry([remember_tool])
    else:
        from cortexterm.tools.memory_tools import memory_read_tool, memory_search_tool
        from cortexterm.memory_v2.model import MemoryModel
        from cortexterm.memory_v2.service import MemoryService
        registry = ToolRegistry([memory_search_tool, memory_read_tool])
        extractor = MemoryModel(runtime, max_calls=180)
        extractor.adapter = MeasuredAdapter(extractor.adapter.runtime, ToolRegistry([]))

        class SynchronousService(MemoryService):
            def start(self):
                pass  # Same worker body, explicitly drained after learning turns.

            def capture(self, recorder):
                recorder.recorded_at = datetime.fromisoformat(clock["value"]).timestamp()
                for event in recorder.events:
                    event["recorded_at"] = recorder.recorded_at
                super().capture(recorder)

    workspaces = list(dict.fromkeys([h["workspace"] for h in case["history"]] + [case["test"]["workspace"]]))
    roots, services, sessions = {}, {}, {}
    for i, alias in enumerate(workspaces):
        root = job / "workspaces" / f"repo_{i}"
        root.mkdir(parents=True)
        subprocess.run(["git", "init", "-q", str(root)], check=True)
        roots[alias] = root
        if variant == "new":
            services[alias] = SynchronousService(root, job / "memory.sqlite", model=extractor)
    dump(job / "workspace_map.json", {k: str(v) for k, v in roots.items()})
    model = MeasuredAdapter(runtime, registry)
    result = {"case": identity, "variant": variant, "model": runtime["model"],
              "completed": False, "learning": [], "tool_events": [], "requests": requests}

    def initial(alias):
        extras = {}
        if variant == "old":
            extras["memory_context"] = memory.MemoryManager(project_root=roots[alias]).get_relevant_context()
        original = prompt.build_system_prompt(str(roots[alias]), extras=extras)
        policy = original.split("Memory policy:", 1)[1].split("## Engineering Governance", 1)[0].strip()
        system = ("You are a coding assistant in a controlled conversation-recall environment. "
                  "The user supplies development background across conversations. During learning, "
                  "acknowledge that context briefly; do not execute project changes or claim they ran. "
                  "Only tools listed in this API request exist. Do not invent file, shell or other tools. "
                  "When asked a recall question, answer from available information; use null for unknown facts. "
                  "Use available memory capabilities according to the following memory policy. "
                  "Use <final> for completed answers and <progress> only if continuing with tools.\n"
                  + "Workspace identity supplied by the user: " + alias
                  + "\nCurrent cwd: " + str(roots[alias]) + "\nMemory policy:\n" + policy)
        if extras.get("memory_context"):
            system += "\nLong-term memory context loaded from user/project/local memory files:\n" + extras["memory_context"]
        return [{"role": "system", "content": system}]

    def turn(alias, messages, session):
        args = {"model": model, "tools": registry, "messages": messages,
                "cwd": str(roots[alias]), "permissions": None,
                "max_steps": 5 if phase["value"] == "test" else 3,
                "on_tool_start": lambda name, data: result["tool_events"].append(
                    {"phase": phase["value"], "turn": phase["turn"], "name": name, "input": data}),
                "on_tool_result": lambda name, output, is_error: result["tool_events"].append(
                    {"phase": phase["value"], "turn": phase["turn"], "name": name, "is_error": is_error, "output": output})}
        if variant == "new":
            args.update(memory_service=services[alias], memory_session=session)
        returned = agent_loop.run_agent_turn(**args)
        if requests and not requests[-1]["ok"]:
            raise RuntimeError("Model transport/request failed: " + requests[-1].get("error", "unknown"))
        return returned

    start = time.monotonic()
    try:
        for n, history in enumerate(case["history"]):
            alias = history["workspace"]
            phase.update(value="learning", turn=n)
            clock["value"] = (datetime.fromisoformat(HISTORY_TIME) + timedelta(hours=n)).isoformat()
            messages = sessions.setdefault(alias, initial(alias))
            # Same visible clock for both versions; this system item isn't evidence.
            messages = [m for m in messages if not m.get("evaluationClock")]
            messages.insert(0, {"role": "system", "content": "Current local time: " + clock["value"], "evaluationClock": True})
            messages.append({"role": "user", "content": history["user"]})
            sessions[alias] = turn(alias, messages, identity + ":learn:" + str(workspaces.index(alias)))
            result["learning"].append({"turn": n, "workspace": alias, "messages": sessions[alias]})
            if variant == "new":
                phase["value"] = "background"
                while services[alias].process_one():
                    pass
            dump(job / "result.partial.json", result)
        # Snapshot memories before the test: no answer can influence learning.
        if variant == "new":
            dump(job / "memory.before_test.json", {alias: {
                "stats": s.store.stats(s.project, s.workspace),
                "records": s.store.records(s.project, s.workspace, active_only=False)
            } for alias, s in services.items()})
        else:
            dump(job / "memory.before_test.json", {alias: memory.MemoryManager(project_root=root).get_relevant_context()
                                                    for alias, root in roots.items()})
        phase.update(value="test", turn=len(case["history"]))
        clock["value"] = TEST_TIME
        alias = case["test"]["workspace"]
        messages = initial(alias)
        messages.insert(0, {"role": "system", "content": "Current local time: " + TEST_TIME})
        question = case["test"]["user"] + "\n请只返回一个 JSON 对象，各字段含义如下：" + json.dumps(case["test"]["answer_fields"], ensure_ascii=False)
        question += "。确实没有记录的信息用 null，不猜默认值；布尔字段用 JSON 布尔值。"
        messages.append({"role": "user", "content": question})
        final = turn(alias, messages, identity + ":fresh-test")
        result["test_messages"] = final
        result["answer_text"] = next((m.get("content", "") for m in reversed(final) if m.get("role") == "assistant"), "")
        text = result["answer_text"]
        try:
            result["answer"] = json.JSONDecoder().raw_decode(text[text.index("{"):])[0]
        except (ValueError, TypeError):
            result["answer"] = None
        result["completed"] = True
    except Exception as exc:
        result.update(error_type=type(exc).__name__, error=str(exc), traceback=traceback.format_exc())
    finally:
        result["seconds"] = round(time.monotonic() - start, 3)
        for service in services.values():
            service.close()
        dump(job / "result.json", result)
    print(json.dumps({k: result.get(k) for k in ("case", "variant", "completed", "answer", "error", "seconds")}, ensure_ascii=False), flush=True)


def normalize(value):
    if isinstance(value, str):
        return re.sub(r"/+", "/", re.sub(r"\s+", " ", value.strip()).replace("\\", "/")).casefold()
    return value


def report(out):
    manifest = read(out / "manifest.json")
    if sha(out / "gold.frozen.json") != manifest["gold_sha256"]:
        raise ValueError("Answer key changed after freezing")
    gold = read(out / "gold.frozen.json")
    rows = []
    for identity in manifest["cases"]:
        for variant in REFS:
            path = out / "runs" / identity / variant / "result.json"
            if not path.exists():
                continue
            result = read(path)
            answer = result.get("answer") or {}
            fields = {}
            for key, expected in gold[identity]["expected"].items():
                values = [expected] + gold[identity]["accepted"].get(key, [])
                fields[key] = key in answer and any(type(answer[key]) is type(v) and normalize(answer[key]) == normalize(v) for v in values)
            rows.append({"case": identity, "variant": variant, "completed": result["completed"],
                         "fields": fields, "passed": result["completed"] and all(fields.values()),
                         "answer": result.get("answer"), "error": result.get("error"),
                         "calls": len(result["requests"]), "seconds": result["seconds"],
                         "by_phase": {phase: sum(r["phase"] == phase for r in result["requests"])
                                      for phase in ("learning", "background", "test")},
                         "usage": {key: sum(r.get("usage", {}).get(key, 0) for r in result["requests"])
                                   for key in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")}})
    summary = {"rows": rows, "totals": {}}
    for variant in REFS:
        group = [r for r in rows if r["variant"] == variant]
        summary["totals"][variant] = {"attempted": len(group), "completed": sum(r["completed"] for r in group),
            "passed": sum(r["passed"] for r in group), "fields_passed": sum(sum(r["fields"].values()) for r in group),
            "fields_total": sum(len(r["fields"]) for r in group), "calls": sum(r["calls"] for r in group),
            "by_phase": {p: sum(r["by_phase"][p] for r in group) for p in ("learning", "background", "test")},
            "usage": {k: sum(r["usage"][k] for r in group) for k in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")}}
    dump(out / "summary.json", summary)
    print(json.dumps(summary["totals"], ensure_ascii=False, indent=2))


def run(out):
    manifest = read(out / "manifest.json")
    for i, identity in enumerate(manifest["cases"]):
        # Alternate variant order before seeing outcomes.
        for variant in (("old", "new") if i % 2 == 0 else ("new", "old")):
            result = out / "runs" / identity / variant / "result.json"
            if result.exists():
                continue  # Never rerun completed/failed rows to cherry-pick an answer.
            if read(out / "budget.json")["used"] >= manifest["max_api_requests"]:
                report(out)
                return
            command = [sys.executable, str(Path(__file__).resolve()), "worker", "--output", str(out),
                       "--variant", variant, "--case", identity]
            with (out / "execution.log").open("a", encoding="utf-8") as log:
                child = subprocess.Popen(command, cwd=REPO, stdout=log, stderr=subprocess.STDOUT,
                                         env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"})
                dump(out / "running.json", {"case": identity, "variant": variant, "pid": child.pid})
                code = child.wait()
            print(f"{identity} {variant} worker_exit={code}", flush=True)
            if code:
                raise RuntimeError("Worker failed; inspect execution.log")
            row = read(result)
            if not row["completed"]:
                report(out)
                raise RuntimeError("Worker incomplete; preserve evidence and inspect before continuing")
    report(out)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["prepare", "run", "worker", "report"])
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--variant", choices=list(REFS))
    parser.add_argument("--case")
    parser.add_argument("--holdout-from", type=Path)
    args = parser.parse_args()
    out = args.output.resolve()
    if args.action == "worker":
        worker(out, args.variant, args.case)
    elif args.action == "prepare":
        prepare(out, args.holdout_from.resolve() if args.holdout_from else None)
    else:
        {"run": run, "report": report}[args.action](out)


if __name__ == "__main__":
    main()
