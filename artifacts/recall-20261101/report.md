# Recall comparison: LongMemEval_S cleaned

Completed: 10; scored: 9; paid API calls: 0.

| Method | Message recall@5 | Any evidence@5 | All annotated evidence@5 | Message recall@10 |
|---|---:|---:|---:|---:|
| bm25 | 66.67% | 66.67% | 66.67% | 66.67% |
| e5 | 66.67% | 66.67% | 66.67% | 77.78% |
| bm25_e5_rrf | 77.78% | 77.78% | 77.78% | 77.78% |

Paired differences in message recall@5 (percentage points):

- e5_minus_bm25: +0.00; approximate 95% interval [-33.33, +33.33]; better/worse/tied = 1/1/7.
- bm25_e5_rrf_minus_bm25: +11.11; approximate 95% interval [+0.00, +33.33]; better/worse/tied = 1/0/8.

Limits: retrieval only, no experience extraction or answer generation. Labels identify whole messages/sessions, not exact answer spans. A fragment of a labelled message counts as message recall; it may not include the answer span. All-evidence coverage is coverage of annotated messages, not answer accuracy. Abstention questions are not mixed into recall. This is an English conversational benchmark, not a coding-repair benchmark. Intervals resample questions and do not fully model shared background histories. Timings are component timings with reused computation and a benchmark-specific content-addressed cache, not independent end-to-end application latency.
