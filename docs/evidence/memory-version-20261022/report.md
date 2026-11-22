# Memory version comparison (offline)

Before: `42657d1892844d35efbf7044a9ba2c7f05fd5c40`; current: `20163aca2a9e327c2eb6eb10b59d4bbe92d82f97`.

No model/API calls. Same historical raw messages and saved extraction outputs in both versions.
25 queries cover only 5 underlying topics. This is not an Agent repair-success benchmark.

| Version | Hit@1 | Hit@3 | Hit@5 | MRR@5 | Relevant rank 6-30 | Missing top 30 |
|---|---:|---:|---:|---:|---:|---:|
| before | 20/25 | 20/25 | 20/25 | 0.800 | 0 | 5 |
| current | 20/25 | 22/25 | 22/25 | 0.840 | 0 | 3 |

Hit@k means at least one returned source matches the labelled original event; it does not prove all answer details are present.

## Separate contract probes

Hand-written regression scenarios, not additional independent retrieval questions. Scripted pipeline cases supply fixed candidates and decisions; they do not measure extraction-model quality.

| Scenario | Before | Current | Category |
|---|---|---|---|
| top5_distinct_source_coverage | FAIL | PASS | retrieval_contract |
| matched_text_visible_in_tool_output | FAIL | PASS | retrieval_contract |
| read_returns_requested_chunk | FAIL | PASS | retrieval_contract |
| keep_distinct_hits_in_same_message | PASS | PASS | retrieval_contract |
| scope_isolation | PASS | PASS | retrieval_contract |
| date_filter_does_not_add_off_topic_history | FAIL | PASS | retrieval_contract |
| browse_all_history_with_pagination | FAIL | PASS | new_capability |
| candidate_driven_old_memory_lookup | FAIL | PASS | scripted_pipeline |
| scope_filter_before_topk | FAIL | PASS | scripted_pipeline |

## Per-query outcomes

| Query ID | Before rank | Current rank |
|---|---:|---:|
| leased_workspace:original_task | None | 1 |
| leased_workspace:keywords | 1 | 1 |
| leased_workspace:paraphrase | None | 2 |
| leased_workspace:chinese | None | None |
| leased_workspace:mixed | 1 | 1 |
| clock_units:original_task | 1 | 1 |
| clock_units:keywords | 1 | 1 |
| clock_units:paraphrase | 1 | 1 |
| clock_units:chinese | 1 | 1 |
| clock_units:mixed | 1 | 1 |
| approval_wakeup:original_task | 1 | 1 |
| approval_wakeup:keywords | 1 | 1 |
| approval_wakeup:paraphrase | 1 | 1 |
| approval_wakeup:chinese | None | None |
| approval_wakeup:mixed | 1 | 1 |
| paired_boundary:original_task | 1 | 1 |
| paired_boundary:keywords | 1 | 1 |
| paired_boundary:paraphrase | 1 | 1 |
| paired_boundary:chinese | None | None |
| paired_boundary:mixed | 1 | 1 |
| stale_retry_policy:original_task | 1 | 1 |
| stale_retry_policy:keywords | 1 | 1 |
| stale_retry_policy:paraphrase | 1 | 2 |
| stale_retry_policy:chinese | 1 | 1 |
| stale_retry_policy:mixed | 1 | 1 |

## Reproducibility and limits

- inputs.frozen.json and its SHA256 were written before either revision was executed.
- Each subprocess imports its own git-archived cortexterm package and uses a separate SQLite database.
- The current query accepts explicit time bounds; the old query uses its supported ISO-date text. Date intent is supplied by this evaluator, not inferred by an LLM.
- Retrieval tool outputs use each revision's real formatter; internal limit=30 is diagnostic only (public tool max=10).
- No result-driven query tuning or reruns with changed fixtures; positive and negative findings retained.
- Legacy JSON full-context injection, current extraction quality, latency at scale and coding success are not evaluated.
- Details and returned text: before/results.json and current/results.json. No production memory database was touched.
