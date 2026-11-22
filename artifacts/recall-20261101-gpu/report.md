# Recall comparison: LongMemEval_S cleaned

Completed: 400; scored: 378; paid API calls: 0.

| Method | Message recall@5 | Any evidence@5 | All annotated evidence@5 | Message recall@10 |
|---|---:|---:|---:|---:|
| bm25 | 66.52% | 78.84% | 55.29% | 76.31% |
| e5 | 65.05% | 79.10% | 52.38% | 76.70% |
| bm25_e5_rrf | 74.71% | 87.04% | 62.96% | 83.28% |

Paired differences in message recall@5 (percentage points):

- e5_minus_bm25: -1.47; approximate 95% interval [-5.52, +2.57]; better/worse/tied = 64/74/240.
- bm25_e5_rrf_minus_bm25: +8.20; approximate 95% interval [+5.52, +11.05]; better/worse/tied = 70/20/288.

Limits: retrieval only, no experience extraction or answer generation. Labels identify whole messages/sessions, not exact answer spans. A fragment of a labelled message counts as message recall; it may not include the answer span. All-evidence coverage is coverage of annotated messages, not answer accuracy. Abstention questions are not mixed into recall. This is an English conversational benchmark, not a coding-repair benchmark. Intervals resample questions and do not fully model shared background histories. Timings are component timings with reused computation and a benchmark-specific content-addressed cache, not independent end-to-end application latency.
