# Fixed Top-K retrieval and answering protocol

Frozen before the paid answer run on 2026-11-01. No production configuration is changed.

## Question set and retrieval

- Reuse the preceding LongMemEval_S split: 378 answerable questions from 400 held-out rows. The other 22 are abstention questions without gold retrieval targets and are not part of this comparison.
- Methods: BM25, multilingual E5, BM25 + E5 with RRF.
- For each method and question, reuse its saved, overlap-collapsed Top-10 ranking. RRF used a 30-candidate pool per channel at K=10. Select strict prefixes of length 2, 5 and 10; never retrieve or rerank independently for smaller K.
- If fewer than K hits exist, use all available hits; never pad or import another question's history.
- 1800-character message fragments, stride 1600. Do not expand hits to full messages. Existing overlap collapse retains its highest-ranked representative; matched chunk IDs do not add extra text to the answering prompt.
- Include the retrieved fragment's historical session timestamp, role, message position and character interval. Identifiers containing dataset hints such as `answer_` are not exposed to the answering model. The current question date is provided equally in all arms.
- The answer prompt never receives gold answers, `has_answer`, answer-session IDs, question category, retrieval method name, or hidden neighboring fragments.

## Metrics

- Message Recall@K: fraction of gold source-message IDs covered by the returned fragment IDs, averaged per question. Any fragment of a gold message counts as that message; this is not exact answer-span recall.
- All-evidence hit rate: fraction of questions for which all gold message IDs appear in retrieved hits.
- Answer correctness: one independent answer per question/method/K, graded with the official LongMemEval `get_anscheck_prompt` function, including its category-specific temporal, update and preference rules. The official evaluator source and its hash are frozen in this folder.
- The judge sees question, standard answer/rubric and candidate answer only. It does not see K, method, retrieval ranks, or competing answers. Strict yes/no validation avoids accepting malformed outputs as scores.
- Both answerer and judge use DeepSeek `deepseek-flash` (documented as V4.1-Flash-1017), non-thinking mode and temperature 0. These are DeepSeek-judged results, not official GPT-4o results or human-verified correctness.
- Maximum answer output 1024 tokens, judge 16 tokens. Truncations and API failures are reported separately. A missing API response is not silently relabeled as a model mistake.
- Report actual provider input, cache-hit input and output tokens, API latency, costs and paired answer-accuracy differences for K=5 vs 2, K=10 vs 5, and fusion vs BM25 at each K.
- Paired bootstrap uses question-level differences, 2000 resamples and seed 20261101. Confidence intervals are exploratory; no multiplicity-adjusted significance claim is made.

## Efficiency and cost

- 3402 logical answers (378 x 3 methods x 3 K values), 3135 distinct answer prompts. Exact prompt duplicates share a frozen response; distinct prompts are never merged by semantic similarity.
- Identical question/reference/answer judge prompts reuse one judgement. Expected judge calls are at most 3135 before retries.
- 32 concurrent network workers, thread-local persistent HTTP clients, bounded retries only for transient errors or invalid output. All replies and usage are checkpointed immediately in JSONL; reruns reuse completed calls.
- A 9-answer pilot is part of, not in addition to, the full run. Pilot replies are retained.
- Uses the process's existing DEEPSEEK_API_KEY only for authentication to api.deepseek.com. No key or authorization header is logged. Only public benchmark fragments are sent.
- Planning estimate: 6,379,286 answer-input + 1,192,815 judge-input + 322,905 output tokens. Input estimated from characters / 3, not a DeepSeek tokenizer. Expected off-peak price without caching: CNY 8.864. Estimated off-peak cost if every answer reaches its output cap: CNY 20.614.
- Published CNY rates per million tokens: off-peak 0.02 cached input / 1 uncached input / 4 output; peak 0.04 / 2 / 8. It is Sunday, so off-peak applies if execution finishes today. Both estimates are reported rather than claiming access to the account invoice.
- Conservative peak-priced spend ceiling CNY 30, including reservations for in-flight requests; unsuccessful responses with unknown billed usage retain a conservative reservation estimate.

## Interpretation and limits

- With strict nested prefixes, retrieval recall cannot decrease as K increases. Answer correctness can change in either direction, so default-K decisions compare correctness and token cost together.
- The previous run retrieved K=5 and K=10 with different RRF candidate pools (20 vs 30). In 90 questions the fusion Top-5 ordering differs from the Top-10 prefix. Its former 74.7134% Recall@5 is not silently substituted into this experiment; the frozen-prefix value is 75.0%.
- This split was already inspected during retrieval evaluation. Using it now to choose K is retrospective configuration analysis, not untouched confirmation of an optimal default. Small differences need uncertainty reporting and a fresh set for confirmation.
- Raw-history retrieval is being evaluated. This does not evaluate memory extraction, semantic deduplication, scope selection, or an entire coding-agent repair loop.
- Same-model judging may introduce systematic bias. The report identifies the judge, preserves all candidate answers and reference answers for audit, and makes no claim of official leaderboard comparability.

Sources: https://api-docs.deepseek.com/zh-cn/quick_start/pricing/ ; https://api-docs.deepseek.com/guides/thinking_mode/ ; https://github.com/xiaowu0162/LongMemEval/blob/main/src/evaluation/evaluate_qa.py

Publication note (2026-11-02): the original narrative counted 121 changed hit objects, including score/metadata changes. The frozen manifest records 90 questions with changed Top-5 IDs/order. This copy corrects the narrative; measured scores and the frozen manifest are unchanged.
