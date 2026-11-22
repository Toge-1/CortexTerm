# Frozen recall protocol — 2026-11-01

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
