# Frozen recall protocol — 2026-11-01

## GPU execution amendment (before this run)

The user requested GPU acceleration after the initial CPU run started. The CPU
pilot was stopped with its results/cache preserved in `../recall-20261101/`.
This run recomputes ALL semantic vectors and all test results; no CPU pilot
scores or vectors are included. Same dataset hash, development/test IDs, model
revision, chunking, thresholds and scoring. No parameter tuning from pilot results.
E5 runs on an RTX 3050 Laptop GPU, float32, TF32 disabled, batch size 8, via an
isolated Python 3.9 CUDA 11.8 / torch 2.7.1 environment. App/ranking remains on
Python 3.14 CPU. Exact dependency versions are in manifest execution metadata.
The production encoder source is imported directly by the GPU worker; the only
encoder overrides move the model to CUDA and set batch size. A 24-document
comparison against saved CPU vectors had maximum component error 1.05e-7 and
minimum cosine 0.9999999999997935 (`gpu-parity.json`). This is a numerical parity
check, not an effectiveness result. GPU timing must not be presented as CPU timing.
The CPU reference below describes the original plan; this amendment supersedes
its device/thread statement. Results in this directory are the GPU formal run.

Question: does the currently implemented E5 + BM25 RRF improve annotated evidence
retrieval over BM25 alone, on the same full LongMemEval_S histories?

- Source: official xiaowu0162/longmemeval-cleaned, revision
  `98d7416c24c778c2fee6e6f3006e7a073259d48f`, full S cleaned JSON. Record SHA256.
- Quarantine all 80 question IDs previously distributed by this repository.
  Deterministically extend development to at least 100, keeping `_abs` families
  together. Remaining questions are test. No development or test-driven tuning.
- Three paired arms: production BM25; local multilingual-e5-small cosine;
  production BM25 + cosine RRF. Current semantic threshold 0.8, RRF constant 60,
  each fusion channel top max(20, 3*k), independently evaluated at k=5 and k=10.
- Same raw history content only. Production character chunker (1800/1600), role
  prefixes, tokenizer, overlap merging. Same candidate order and top-k budget.
  No generated experiences, extracted keywords, gold answer text, question-based
  corpus pruning, oracle sessions, or labels in any searchable document.
- All official haystack sessions remain eligible. No model query rewriting or
  inferred time filters. Each question's corpus is isolated; vector reuse across
  identical text is computational caching, never cross-corpus retrieval.
- Score official message `has_answer` labels and `answer_session_ids` separately.
  Primary: macro message-level evidence Recall@5. Also any-hit, all-annotated-
  evidence coverage, reciprocal first-hit rank, and corresponding @10 measures.
  A chunk of a labelled message counts as message retrieval; annotation lacks
  precise answer spans, so this does NOT prove the answer is visible in a chunk.
- Abstention questions have no positive-recall target: exclude from recall and
  record their IDs/counts. Missing/inconsistent labels have explicit exclusions.
  They are not silently counted as failures or successes.
- Paired differences per question; 2000 paired bootstrap resamples (seed
  20261101), descriptive 95% intervals. Shared background sessions can induce
  correlation; intervals are not a claim of independence/generalization.
- Record all wins and losses, category scores, vector indexing time, new vectors,
  query encoding, BM25 and cosine time. Cache is benchmark-only SQLite float64
  BLOBs keyed by model + content; normal product SQLite JSON latency is not being
  measured. CPU, 4 torch threads. Ranking parity checked against product _rank.
- No paid model, extraction, generation, answer judge, Docker or product changes.
  Paid API requests and input/output usage are zero. Local E5 still tokenizes
  texts and consumes CPU/RAM/disk. Resume uses frozen settings and source hashes.
- This is English conversational evidence retrieval, not coding task success,
  not the entire memory pipeline, and not an old-three-layer-memory comparison.

Commands (from repository root):

```powershell
python -m benchmarks.recall_ab prepare
python -m benchmarks.recall_ab run
python -m benchmarks.recall_ab report
```
