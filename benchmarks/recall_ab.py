"""Offline, paired LongMemEval retrieval evaluation. Never calls a chat API.

Only the benchmark imports gold labels. Documents contain historical content
alone. Uses the product chunker, tokenizer, BM25, overlap collapse, E5 encoder,
and RRF. The compact vector cache belongs only to this benchmark.
"""
from __future__ import annotations

import argparse
from array import array
from collections import Counter, defaultdict
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import random
import sqlite3
import statistics
import subprocess
import time
from types import SimpleNamespace

os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"

from cortexterm.config import CORTEXTERM_DIR
from cortexterm.memory_v2.embeddings import LocalEmbedder, unit_vector
from cortexterm.memory_v2.retrieval import (
    bm25, reciprocal_rank_fusion, search_text, tokenize, token_spans,
)
from cortexterm.memory_v2.service import MemoryService, redact_value

ROOT = Path(__file__).resolve().parents[1]
ARMS = ("bm25", "e5", "bm25_e5_rrf")
KS = (5, 10)
SEED = 20261101
THRESHOLD = 0.8


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def sha_file(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def split_ids(data):
    """Quarantine all 80 previously distributed questions, regardless of score."""
    prior = set()
    with (ROOT / "evals/cases/public_sample_500.jsonl").open(encoding="utf-8") as f:
        for line in f:
            row = json.loads(line)
            if row["source"]["dataset"] == "xiaowu0162/longmemeval-cleaned":
                prior.add(row["id"].split(":", 1)[1])
    identities = {r["question_id"] for r in data}
    if len(identities) != len(data):
        raise ValueError("Duplicate question IDs")
    # Keep answerable/abstention variants of a question in the same partition.
    families = defaultdict(list)
    for identity in sorted(identities):
        families[identity.removesuffix("_abs")].append(identity)
    known_families = {i.removesuffix("_abs") for i in prior}
    dev = {i for family in known_families for i in families.get(family, [])}
    remaining = sorted(set(families) - known_families,
                       key=lambda s: hashlib.sha256(f"{SEED}:{s}".encode()).hexdigest())
    for family in remaining:
        if len(dev) >= 100:
            break
        dev.update(families[family])
    return {"dev": sorted(dev), "test": sorted(identities - dev),
            "previously_distributed": sorted(prior),
            "prior_not_in_release": sorted(prior - identities)}


def candidates_for(case):
    """Call the real chunker with stripped events; no question/gold fields."""
    context = SimpleNamespace(project="benchmark", workspace="benchmark")
    rows = []
    duplicate_ids = {sid for sid, n in Counter(case["haystack_session_ids"]).items() if n > 1}
    for position, (sid, session) in enumerate(zip(case["haystack_session_ids"], case["haystack_sessions"], strict=True)):
        for index, message in enumerate(session):
            occurrence = f":occurrence:{position:06d}" if sid in duplicate_ids else ""
            identity = f"{sid}{occurrence}:message:{index:06d}"
            event = redact_value({"id": identity, "role": message["role"],
                                  "content": message["content"]})
            chunks = MemoryService._turn_chunks(context, {
                "id": identity, "recorded_at": 0, "events": [event],
            })
            for chunk in chunks:
                chunk["session_id"] = sid
            rows.extend(chunks)
    rows.sort(key=lambda r: r["id"])
    if len({r["id"] for r in rows}) != len(rows):
        raise ValueError(f"Duplicate candidate IDs in {case['question_id']}")
    return rows


def gold_for(case):
    sessions = set(case.get("answer_session_ids") or [])
    messages = set()
    duplicate_ids = {sid for sid, n in Counter(case["haystack_session_ids"]).items() if n > 1}
    for position, (sid, session) in enumerate(zip(case["haystack_session_ids"], case["haystack_sessions"], strict=True)):
        for index, message in enumerate(session):
            if message.get("has_answer") is True:
                occurrence = f":occurrence:{position:06d}" if sid in duplicate_ids else ""
                messages.add(f"{sid}{occurrence}:message:{index:06d}")
    return sessions, messages


def metrics(hits, gold_sessions, gold_messages):
    def one(field, gold):
        if not gold:
            return None
        found = {h[field] for h in hits} & gold
        first = next((i for i, h in enumerate(hits, 1) if h[field] in gold), None)
        return {"recall": len(found) / len(gold), "any_hit": int(bool(found)),
                "all_hit": int(found == gold), "mrr": 1 / first if first else 0}
    return {"session": one("session_id", gold_sessions), "message": one("event_id", gold_messages)}


def collapse(ranking, candidates, match_sets, limit):
    hits = [{**candidates[i], "score": score, "_matches": set(match_sets[i])}
            for i, score in ranking]
    return MemoryService._collapse_overlaps(hits)[:limit]


def match_locations(query, candidates):
    terms = set(tokenize(query))
    return [{(r["chunk_start"] + a - r["content_prefix_length"],
              r["chunk_start"] + b - r["content_prefix_length"])
             for term, a, b in token_spans(r["statement"])
             if term in terms and a >= r["content_prefix_length"]} for r in candidates]


class VectorCache:
    """Content-addressed CPU vectors, float64 BLOBs rather than runtime JSON.

    This avoids duplicating identical filler histories across test questions.
    It changes storage/benchmark throughput, not the ranking inputs or weights.
    """
    def __init__(self, path, encoder):
        self.encoder = encoder
        self.db = sqlite3.connect(path)
        self.db.execute("CREATE TABLE IF NOT EXISTS vectors (key TEXT PRIMARY KEY, vector BLOB)")

    def key(self, text):
        return hashlib.sha256((self.encoder.model_key + "\0" + text).encode()).hexdigest()

    def fetch(self, documents):
        keys = [self.key(d) for d in documents]
        cached = {}
        unique = list(dict.fromkeys(keys))
        for offset in range(0, len(unique), 500):
            part = unique[offset:offset + 500]
            cached.update(self.db.execute(
                "SELECT key,vector FROM vectors WHERE key IN (" + ",".join("?" for _ in part) + ")", part))
        missing = {k: text for k, text in zip(keys, documents) if k not in cached}
        pairs = list(missing.items())
        for offset in range(0, len(pairs), 32):
            batch = pairs[offset:offset + 32]
            vectors = self.encoder.embed_documents([text for _, text in batch])
            if len(vectors) != len(batch):
                raise ValueError("Encoder batch length mismatch")
            for (key, _), vector in zip(batch, vectors):
                raw = array("d", unit_vector(vector)).tobytes()
                self.db.execute("INSERT OR REPLACE INTO vectors VALUES (?,?)", (key, raw))
                cached[key] = raw
            self.db.commit()
            if (offset // 32) % 10 == 0:
                print(f"  encoded {min(offset + 32, len(pairs))}/{len(pairs)} new passages", flush=True)
        vectors = []
        for key in keys:
            values = array("d")
            values.frombytes(cached[key])
            vectors.append(unit_vector(values.tolist()))
        return vectors, len(missing)


class ProcessEmbedder:
    """Keep application Python unchanged; run only E5 in the existing CUDA env."""
    def __init__(self, python, log_path):
        self.log = Path(log_path).open("a", encoding="utf-8")
        self.process = subprocess.Popen(
            [str(python), "-u", str(ROOT / "benchmarks/gpu_embedding_worker.py"),
             "--cache-dir", str(CORTEXTERM_DIR / "models")],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.log,
            text=True, encoding="utf-8", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        line = self.process.stdout.readline()
        if not line:
            raise RuntimeError(f"GPU worker failed to start; see {log_path}")
        self.metadata = json.loads(line)
        self.model_key = self.metadata["model"]

    def request(self, **request):
        self.process.stdin.write(json.dumps(request, ensure_ascii=True) + "\n")
        self.process.stdin.flush()
        line = self.process.stdout.readline()
        if not line:
            raise RuntimeError("GPU worker exited unexpectedly; see gpu-worker.log")
        response = json.loads(line)
        if "error" in response:
            raise RuntimeError(response["error"])
        return response["result"]

    def embed_documents(self, texts):
        return self.request(op="documents", texts=texts)

    def embed_query(self, query):
        return self.request(op="query", text=query)

    def close(self):
        if self.process.poll() is None:
            self.process.stdin.write('{"op":"close"}\n')
            self.process.stdin.flush()
            self.process.wait(timeout=30)
        self.log.close()


def summarize(rows):
    answerable = [r for r in rows if r["included_in_recall"]]
    result = {"questions": len(rows), "scored_questions": len(answerable),
              "excluded": dict(Counter(r.get("exclusion") for r in rows if not r["included_in_recall"])),
              "arms": {}, "paired": {}}
    for arm in ARMS:
        result["arms"][arm] = {}
        for k in KS:
            for level in ("message", "session"):
                scores = [r["arms"][arm][str(k)]["metrics"][level] for r in answerable]
                scores = [s for s in scores if s is not None]
                if scores:
                    result["arms"][arm][f"{level}@{k}"] = {
                        "n": len(scores), **{m: statistics.mean(s[m] for s in scores)
                                              for m in ("recall", "any_hit", "all_hit", "mrr")}}
    # Paired bootstrap at question level; descriptive for this fixed dataset.
    for challenger in ("e5", "bm25_e5_rrf"):
        paired = [(r["arms"]["bm25"]["5"]["metrics"]["message"],
                   r["arms"][challenger]["5"]["metrics"]["message"])
                  for r in answerable]
        paired = [(a, b) for a, b in paired if a is not None and b is not None]
        if not paired:
            continue
        differences = [b["recall"] - a["recall"] for a, b in paired]
        rng = random.Random(SEED)
        boot = sorted(statistics.mean(rng.choices(differences, k=len(differences))) for _ in range(2000))
        result["paired"][challenger + "_minus_bm25"] = {
            "message_recall_at_5_delta": statistics.mean(differences),
            "bootstrap_95pct_interval": [boot[49], boot[1949]],
            "recall_better": sum(d > 0 for d in differences),
            "recall_worse": sum(d < 0 for d in differences),
            "recall_tied": sum(d == 0 for d in differences),
            "only_challenger_hits": sum(not a["any_hit"] and b["any_hit"] for a, b in paired),
            "only_bm25_hits": sum(a["any_hit"] and not b["any_hit"] for a, b in paired),
        }
    return result


def report(out):
    path = out / "results.jsonl"
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []
    by_type = defaultdict(list)
    for row in rows:
        by_type[row["question_type"]].append(row)
    result = summarize(rows)
    result["by_question_type"] = {k: summarize(v) for k, v in sorted(by_type.items())}
    result["paid_api_calls"] = 0
    result["paid_input_tokens"] = result["paid_output_tokens"] = 0
    result["timings_seconds"] = {
        key: {"total": sum(v), "median": statistics.median(v),
              "p95": sorted(v)[min(len(v)-1, int(len(v)*.95))]}
        for key in ("vector_lookup_and_index", "query_encoding", "bm25", "cosine_and_sort")
        if (v := [r["timings"][key] for r in rows if "timings" in r])}
    result["new_passage_vectors"] = sum(r.get("new_vectors", 0) for r in rows)
    write(out / "summary.json", result)
    lines = ["# Recall comparison: LongMemEval_S cleaned", "",
             f"Completed: {len(rows)}; scored: {result['scored_questions']}; paid API calls: 0.", "",
             "| Method | Message recall@5 | Any evidence@5 | All annotated evidence@5 | Message recall@10 |",
             "|---|---:|---:|---:|---:|"]
    for arm in ARMS:
        s = result["arms"][arm]
        if "message@5" in s:
            five, ten = s["message@5"], s["message@10"]
            lines.append(f"| {arm} | {five['recall']:.2%} | {five['any_hit']:.2%} | {five['all_hit']:.2%} | {ten['recall']:.2%} |")
    lines += ["", "Paired differences in message recall@5 (percentage points):", ""]
    for name, s in result["paired"].items():
        lo, hi = s["bootstrap_95pct_interval"]
        lines.append(f"- {name}: {s['message_recall_at_5_delta']*100:+.2f}; approximate 95% interval [{lo*100:+.2f}, {hi*100:+.2f}]; better/worse/tied = {s['recall_better']}/{s['recall_worse']}/{s['recall_tied']}.")
    lines += ["", "Limits: retrieval only, no experience extraction or answer generation. Labels identify whole messages/sessions, not exact answer spans. A fragment of a labelled message counts as message recall; it may not include the answer span. All-evidence coverage is coverage of annotated messages, not answer accuracy. Abstention questions are not mixed into recall. This is an English conversational benchmark, not a coding-repair benchmark. Intervals resample questions and do not fully model shared background histories. Timings are component timings with reused computation and a benchmark-specific content-addressed cache, not independent end-to-end application latency."]
    (out / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    # Paired failures/wins are auditable, not hand-selected for publication.
    differences = []
    for row in rows:
        if not row["included_in_recall"]:
            continue
        a = row["arms"]["bm25"]["5"]["metrics"]["message"]
        b = row["arms"]["bm25_e5_rrf"]["5"]["metrics"]["message"]
        if a is not None and b is not None and a["recall"] != b["recall"]:
            differences.append({"question_id": row["question_id"], "question": row["question"],
                                "bm25_recall": a["recall"], "hybrid_recall": b["recall"],
                                "delta": b["recall"] - a["recall"]})
    write(out / "paired-differences.json", sorted(differences, key=lambda r: (r["delta"], r["question_id"])))
    return result


def check_scoring():
    gold = {"a", "b"}
    hit = metrics([{"event_id": "a", "session_id": "s"}], {"s"}, gold)
    assert hit["message"] == {"recall": .5, "any_hit": 1, "all_hit": 0, "mrr": 1}
    assert metrics([], {"s"}, gold)["message"]["recall"] == 0
    assert metrics([], set(), set())["message"] is None
    # Gold annotations and answers may change, but candidate texts must not.
    case = {"question_id": "check", "haystack_session_ids": ["s"],
            "haystack_sessions": [[{"role": "user", "content": "same", "has_answer": True}]]}
    before = [search_text(r) for r in candidates_for(case)]
    case["answer"] = "DO NOT LEAK"; case["question"] = "DO NOT LEAK"
    case["haystack_sessions"][0][0]["has_answer"] = False
    assert before == [search_text(r) for r in candidates_for(case)]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=("prepare", "run", "report"))
    p.add_argument("--data", type=Path, default=Path("artifacts/recall-20261101/longmemeval_s_cleaned.json"))
    p.add_argument("--output", type=Path, default=Path("artifacts/recall-20261101"))
    p.add_argument("--threads", type=int, default=4)
    p.add_argument("--embedding-python", type=Path, help="Optional Python executable of the isolated CUDA worker")
    p.add_argument("--limit", type=int, help="Diagnostic subset only; full test set by default")
    args = p.parse_args()
    out = args.output.resolve(); out.mkdir(parents=True, exist_ok=True)
    if args.action == "report":
        print(json.dumps(report(out)["paired"], indent=2)); return
    check_scoring()
    data = read(args.data)
    partition = split_ids(data)
    encoder = (ProcessEmbedder(args.embedding_python, out / "gpu-worker.log") if args.embedding_python
               else LocalEmbedder(CORTEXTERM_DIR / "models"))
    settings = {"seed": SEED, "threshold": THRESHOLD, "rrf_k": 60, "ks": KS,
                "chunk_chars": 1800, "stride_chars": 1600, "test_ids": partition["test"],
                "dataset_sha256": sha_file(args.data), "model": encoder.model_key,
                "execution": getattr(encoder, "metadata", {"device": "cpu"}),
                "source_hashes": {name: sha_file(ROOT / name) for name in (
                    "benchmarks/recall_ab.py", "cortexterm/memory_v2/retrieval.py",
                    "cortexterm/memory_v2/service.py", "cortexterm/memory_v2/embeddings.py",
                    "benchmarks/gpu_embedding_worker.py")}}
    manifest_path = out / "manifest.json"
    if manifest_path.exists():
        if read(manifest_path)["settings"] != json.loads(json.dumps(settings)):
            raise ValueError("Frozen manifest mismatch; use a new output directory")
    else:
        write(manifest_path, {"settings": settings, "partition": partition,
              "created_at": datetime.now(timezone.utc).isoformat(),
              "git_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
              "protocol": "protocol.md", "paid_api_calls": 0})
    selected = [r for r in data if r["question_id"] in set(partition["test"])]
    selected.sort(key=lambda r: hashlib.sha256(f"order:{SEED}:{r['question_id']}".encode()).hexdigest())
    print(json.dumps({"data_questions": len(data), "dev": len(partition["dev"]),
                      "test": len(selected), "test_types": dict(Counter(r["question_type"] for r in selected)),
                      "test_abstentions": sum(r["question_id"].endswith("_abs") for r in selected)}, indent=2), flush=True)
    if args.action == "prepare":
        if isinstance(encoder, ProcessEmbedder):
            encoder.close()
        return
    import torch
    torch.set_num_threads(args.threads)
    cache = VectorCache(out / "vectors.sqlite", encoder)
    completed = set()
    parity_done = False
    results_path = out / "results.jsonl"
    if results_path.exists():
        previous = [json.loads(line) for line in results_path.read_text(encoding="utf-8").splitlines()]
        completed = {row["question_id"] for row in previous}
        parity_done = any(row.get("product_rank_parity_checked") for row in previous)
    for number, case in enumerate(selected[:args.limit] if args.limit else selected, 1):
        qid = case["question_id"]
        if qid in completed:
            continue
        gold_sessions, gold_messages = gold_for(case)
        valid_ids = set(case["haystack_session_ids"])
        exclusion = ("abstention" if qid.endswith("_abs") else
                     "invalid_gold_session_id" if gold_sessions - valid_ids else
                     "missing_evidence_labels" if not gold_sessions and not gold_messages else None)
        row = {"question_id": qid, "question": case["question"], "question_type": case["question_type"],
               "included_in_recall": exclusion is None, "exclusion": exclusion,
               "gold_sessions": sorted(gold_sessions), "gold_messages": sorted(gold_messages)}
        if exclusion is None:
            candidates = candidates_for(case)
            documents = [search_text(r) for r in candidates]
            print(f"[{number}/{len(selected)}] {qid}: {len(candidates)} candidates", flush=True)
            started = time.perf_counter(); vectors, new_count = cache.fetch(documents)
            timings = {"vector_lookup_and_index": time.perf_counter() - started}
            started = time.perf_counter(); query = unit_vector(encoder.embed_query(case["question"]))
            timings["query_encoding"] = time.perf_counter() - started
            started = time.perf_counter(); lexical = bm25(case["question"], documents)
            timings["bm25"] = time.perf_counter() - started
            started = time.perf_counter()
            semantic = [(i, sum(a*b for a, b in zip(query, v, strict=True))) for i, v in enumerate(vectors)]
            semantic = sorted((v for v in semantic if v[1] >= THRESHOLD), key=lambda v: (-v[1], v[0]))
            timings["cosine_and_sort"] = time.perf_counter() - started
            match_sets = match_locations(case["question"], candidates)
            row.update(candidate_count=len(candidates), new_vectors=new_count, timings=timings,
                       semantic_eligible=len(semantic), arms={arm: {} for arm in ARMS})
            for k in KS:
                pool = max(20, 3*k)
                ranked = {"bm25": lexical, "e5": semantic,
                          "bm25_e5_rrf": reciprocal_rank_fusion(lexical[:pool], semantic[:pool])}
                for arm, ranking in ranked.items():
                    hits = collapse(ranking, candidates, match_sets, k)
                    row["arms"][arm][str(k)] = {"metrics": metrics(hits, gold_sessions, gold_messages),
                        "hits": [{key: h[key] for key in ("id", "event_id", "session_id", "score", "chunk_start", "chunk_end", "matched_chunk_ids")}
                                 for h in hits]}
            # Verify parity once against the product _rank using the same cached vectors.
            if not parity_done:
                proxy = SimpleNamespace(embedder=SimpleNamespace(embed_query=lambda _: query),
                    semantic_min_similarity=THRESHOLD, _semantic_warning=False,
                    _vectors=lambda _: (vectors, 0, encoder.model_key))
                for k in KS:
                    product, trace = MemoryService._rank(proxy, case["question"], candidates, limit=k)
                    assert trace["semantic"]["status"] == "ready"
                    expected = reciprocal_rank_fusion(lexical[:max(20, 3*k)], semantic[:max(20, 3*k)])
                    assert [i for i, _ in product] == [i for i, _ in expected]
                row["product_rank_parity_checked"] = True
                parity_done = True
        with results_path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
            stream.flush()
        if number % 10 == 0:
            report(out)
        print(f"  saved {qid}; new_vectors={row.get('new_vectors', 0)}", flush=True)
    result = report(out)
    print(json.dumps({"questions": result["questions"], "scored": result["scored_questions"],
                      "paired": result["paired"]}, indent=2), flush=True)
    cache.db.close()
    if isinstance(encoder, ProcessEmbedder):
        encoder.close()


if __name__ == "__main__":
    main()
