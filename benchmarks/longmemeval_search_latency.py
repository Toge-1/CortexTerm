"""Paired offline replay of the product memory_search path; run from the repo root."""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import sqlite3
import statistics
import struct
import subprocess
import sys
import tempfile
import time
import zipfile

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "artifacts/recall-20261101-gpu"
DATA = ROOT / "artifacts/recall-20261101/longmemeval_s_cleaned.json"


class FrozenE5:
    def __init__(self, model_key, question, vector):
        self.model_key, self.question, self.vector = model_key, question, vector

    def embed_query(self, text):
        assert text == self.question
        return self.vector

    def embed_documents(self, texts):
        raise AssertionError("A passage vector is missing from the frozen fixture")


def run_case(case, history_db):
    from cortexterm.memory_v2.retrieval import search_text
    from cortexterm.memory_v2.service import MemoryService

    encoder = FrozenE5(case["model"], case["question"], case["query_vector"])
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        path = root / "memory.sqlite"
        def open_service():
            return MemoryService(root, path, embedder=encoder, semantic_min_similarity=0.8)

        service = open_service()
        turns, documents = [], []
        for event, session in case["history"]:
            turn = {"id": event["id"], "events": [event], "recorded_at": 0}
            turns.append((turn["id"], service.project, service.workspace, session, json.dumps([event])))
            for chunk in service._turn_chunks(turn):
                text = search_text(chunk).encode()
                key = hashlib.sha256(encoder.model_key.encode() + b"\0" + text).hexdigest()
                documents.append((chunk["id"], hashlib.sha256(text).hexdigest(), key))
        with service.store.connect() as db:
            db.executemany("INSERT INTO turns(id,project,workspace,session,events,request,recorded_at)"
                           " VALUES(?,?,?,?,?,'',0)", turns)
        keys = list(dict.fromkeys(key for _, _, key in documents))
        vectors = {}
        for start in range(0, len(keys), 400):
            part = keys[start:start + 400]
            marks = ",".join("?" for _ in part)
            for key, raw in history_db.execute(f"SELECT key,vector FROM vectors WHERE key IN ({marks})", part):
                vectors[key] = struct.unpack(f"<{len(raw) // 8}d", raw)
        service.store.cache_vectors(encoder.model_key, [(i, h, vectors[k]) for i, h, k in documents])
        with service.store.connect() as db:
            payload = db.execute("SELECT sum(length(vector)) FROM vectors").fetchone()[0]

        def timed(current):
            start = time.perf_counter_ns()
            result = current.search(case["question"], limit=5)
            elapsed_ms = (time.perf_counter_ns() - start) / 1e6
            trace = result["trace"]
            if (trace["strategy"] != "bm25+semantic+rrf" or trace["semantic"]["new_vectors"]
                    or trace["candidate_count"] != len(documents)):
                raise ValueError(f"Incomplete hybrid retrieval: {trace.get('semantic')}")
            hits = [[r["id"], r["event_id"], r["matched_chunk_ids"]] for r in result["results"]]
            return elapsed_ms, hits

        cold, hits = timed(service)
        # Warm the documents only. This service has never seen the measured question.
        warm_service = open_service()
        warm_service.index_vectors()
        warm, warm_hits = timed(warm_service)
        if hits != warm_hits:
            raise ValueError("Warming the index changed retrieved evidence")
        return {"cold_ms": cold, "warm_ms": warm, "hits": hits,
                "candidate_count": len(documents), "vector_bytes": payload}


def worker(source, archive):
    sys.path.insert(0, str(source.resolve()))
    from cortexterm.memory_v2 import service
    assert Path(service.__file__).resolve().is_relative_to(source.resolve())
    with sqlite3.connect((archive / "vectors.sqlite").resolve().as_uri() + "?mode=ro", uri=True) as db:
        for line in sys.stdin:
            print(json.dumps(run_case(json.loads(line), db)), flush=True)


def history_for(case):
    from cortexterm.memory_v2.service import redact_value
    sessions = case["haystack_session_ids"]
    counts = Counter(sessions)
    history = []
    for pos, (sid, messages) in enumerate(zip(sessions, case["haystack_sessions"], strict=True)):
        occurrence = f":occurrence:{pos:06d}" if counts[sid] > 1 else ""
        for num, message in enumerate(messages):
            event = redact_value({"id": f"{sid}{occurrence}:message:{num:06d}",
                                  "role": message["role"], "content": message["content"]})
            history.append((event, sid))
    return history


def summarize(rows, gold_messages):
    report = {}
    for arm in ("before", "after"):
        metrics = {}
        for state in ("cold", "warm"):
            values = sorted(r[arm][state + "_ms"] for r in rows)
            metrics[state + "_p50_ms"] = statistics.median(values)
            metrics[state + "_p95_ms"] = values[math.ceil(.95 * len(values)) - 1]
        session_scores = [r[arm]["recall"] for r in rows if r[arm]["recall"] is not None]
        metrics["session_recall_at_5"] = statistics.mean(session_scores) if session_scores else None
        message_scores = []
        for row in rows:
            gold = gold_messages[row["question_id"]]
            if gold:
                retrieved = {event for _, event, _ in row[arm]["hits"]}
                message_scores.append(len(retrieved & gold) / len(gold))
        metrics["message_recall_at_5"] = statistics.mean(message_scores) if message_scores else None
        metrics["vector_payload_bytes_over_replays"] = sum(r[arm]["vector_bytes"] for r in rows)
        report[arm] = metrics
    return {**report, "questions": len(rows),
            "median_candidate_chunks": statistics.median(r["before"]["candidate_count"] for r in rows),
            "ordered_hits_and_overlap_groups_identical": sum(r["before"]["hits"] == r["after"]["hits"] for r in rows)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--reference", default="f1f35d0")
    parser.add_argument("--data", type=Path, default=DATA)
    parser.add_argument("--archive", type=Path, default=ARCHIVE)
    parser.add_argument("--out", type=Path, default=ROOT / "artifacts/retrieval-latency-20261207")
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    if args.worker:
        worker(args.worker, args.archive)
        return
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be positive")
    if (args.out / "paired.jsonl").exists():
        parser.error("Choose a fresh --out directory to preserve the existing paired run")
    sys.path.insert(0, str(ROOT))
    from recall_ab import gold_for, read, sha_file
    from cortexterm.config import CORTEXTERM_DIR
    from cortexterm.memory_v2.embeddings import LocalEmbedder
    import torch

    torch.set_num_threads(2)
    manifest = read(args.archive / "manifest.json")["settings"]
    if sha_file(args.data) != manifest["dataset_sha256"]:
        raise ValueError("Dataset differs from the frozen recall evaluation")
    test = set(manifest["test_ids"])
    cases = []
    for case in read(args.data):
        gold, messages = gold_for(case)
        if (case["question_id"] in test and not case["question_id"].endswith("_abs") and
                not (gold - set(case["haystack_session_ids"])) and (gold or messages)):
            cases.append(case)
    cases.sort(key=lambda c: hashlib.sha256(c["question_id"].encode()).digest())
    if args.limit is not None:
        cases = cases[:args.limit]
    if not cases:
        raise ValueError("No scored questions selected")
    encoder = LocalEmbedder(CORTEXTERM_DIR / "models")
    if encoder.model_key != manifest["model"]:
        raise ValueError("Query and document E5 revisions differ")
    ref = subprocess.check_output(["git", "rev-parse", args.reference], cwd=ROOT, text=True).strip()
    args.out.mkdir(parents=True, exist_ok=True)
    rows = []
    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(tmp) / "baseline.zip"
        subprocess.run(["git", "archive", "--format=zip", "-o", str(archive), ref, "cortexterm"], cwd=ROOT, check=True)
        with zipfile.ZipFile(archive) as z:
            z.extractall(tmp)
        processes = {}
        try:
            for arm, source in (("before", Path(tmp)), ("after", ROOT)):
                processes[arm] = subprocess.Popen(
                    [sys.executable, "-B", "-X", "utf8", __file__, "--worker", str(source), "--archive", str(args.archive)],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8",
                    env={**os.environ, "PYTHONHASHSEED": "0"})
            with (args.out / "paired.jsonl").open("x", encoding="utf-8") as stream:
                for index, case in enumerate(cases):
                    history = history_for(case)
                    session_of = {e["id"]: sid for e, sid in history}
                    gold, _ = gold_for(case)
                    payload = json.dumps({"model": encoder.model_key, "question": case["question"],
                                          "query_vector": encoder.embed_query(case["question"]), "history": history})
                    row = {"question_id": case["question_id"]}
                    for arm in (("before", "after") if index % 2 == 0 else ("after", "before")):
                        process = processes[arm]
                        process.stdin.write(payload + "\n")
                        process.stdin.flush()
                        reply = process.stdout.readline()
                        if not reply:
                            raise RuntimeError(f"{arm} worker exited at {row['question_id']}")
                        result = json.loads(reply)
                        retrieved = {session_of[event] for _, event, _ in result["hits"]}
                        row[arm] = {**result, "recall": len(gold & retrieved) / len(gold) if gold else None}
                    if row["before"]["candidate_count"] != row["after"]["candidate_count"]:
                        raise ValueError("Candidate universes differ")
                    rows.append(row)
                    stream.write(json.dumps(row) + "\n")
                    stream.flush()
                    if len(rows) % 20 == 0 or len(rows) == 1:
                        print(f"{len(rows)}/{len(cases)} paired", flush=True)
        finally:
            for proc in processes.values():
                proc.stdin.close()
                proc.wait()
    gold_messages = {c["question_id"]: gold_for(c)[1] for c in cases}
    summary = {**summarize(rows, gold_messages), "baseline_commit": ref, "dataset_sha256": manifest["dataset_sha256"],
               "model": manifest["model"], "k": 5, "threshold": .8, "chat_api_calls": 0,
               "platform": platform.platform(), "python": platform.python_version(),
               "source_sha256": {f: sha_file(ROOT / "cortexterm/memory_v2" / f)
                                 for f in ("service.py", "retrieval.py", "store.py", "embeddings.py")}}
    (args.out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
