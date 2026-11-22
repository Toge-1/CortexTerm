# Fixed Top-10 prefixes: retrieval and answer evaluation

378 answerable questions from the previous held-out split; 22 abstentions excluded.
Same Top-10 ranking is truncated to 2, 5, 10. No new retrieval, reranking, or full-message expansion.
DeepSeek Flash answers and grades (official LongMemEval prompts, not official GPT-4o judging).

| Method | K | Message recall | All evidence messages | Answer accuracy | Scored | Mean input tokens | Mean output tokens |
|---|---:|---:|---:|---:|---:|---:|---:|
| bm25 | 2 | 48.91% | 32.54% | 46.30% | 378/378 | 529.1 | 33.9 |
| bm25 | 5 | 66.52% | 55.29% | 63.76% | 378/378 | 1139.6 | 37.3 |
| bm25 | 10 | 76.31% | 68.25% | 70.37% | 378/378 | 2204.6 | 40.8 |
| e5 | 2 | 46.61% | 29.63% | 42.86% | 378/378 | 574.9 | 36.7 |
| e5 | 5 | 65.05% | 52.38% | 62.17% | 378/378 | 1253.4 | 41.4 |
| e5 | 10 | 76.70% | 65.87% | 71.96% | 378/378 | 2433.8 | 45.4 |
| bm25_e5_rrf | 2 | 53.99% | 37.04% | 48.94% | 378/378 | 535.2 | 36.0 |
| bm25_e5_rrf | 5 | 75.00% | 63.49% | 71.43% | 378/378 | 1200.8 | 41.9 |
| bm25_e5_rrf | 10 | 83.28% | 74.87% | 76.46% | 378/378 | 2397.1 | 47.6 |

## Paired answer-accuracy differences

```json
{
  "bm25:5-2": {
    "n": 378,
    "delta": 0.1746031746031746,
    "bootstrap95": [
      0.12962962962962962,
      0.21957671957671956
    ],
    "better": 73,
    "worse": 7,
    "tied": 298
  },
  "bm25:10-5": {
    "n": 378,
    "delta": 0.06613756613756613,
    "bootstrap95": [
      0.03439153439153439,
      0.10052910052910052
    ],
    "better": 33,
    "worse": 8,
    "tied": 337
  },
  "e5:5-2": {
    "n": 378,
    "delta": 0.1931216931216931,
    "bootstrap95": [
      0.15079365079365079,
      0.23544973544973544
    ],
    "better": 79,
    "worse": 6,
    "tied": 293
  },
  "e5:10-5": {
    "n": 378,
    "delta": 0.09788359788359788,
    "bootstrap95": [
      0.06084656084656084,
      0.13227513227513227
    ],
    "better": 44,
    "worse": 7,
    "tied": 327
  },
  "bm25_e5_rrf:5-2": {
    "n": 378,
    "delta": 0.22486772486772486,
    "bootstrap95": [
      0.17989417989417988,
      0.2698412698412698
    ],
    "better": 88,
    "worse": 3,
    "tied": 287
  },
  "bm25_e5_rrf:10-5": {
    "n": 378,
    "delta": 0.05026455026455026,
    "bootstrap95": [
      0.018518518518518517,
      0.08465608465608465
    ],
    "better": 31,
    "worse": 12,
    "tied": 335
  },
  "fusion-bm25@2": {
    "n": 378,
    "delta": 0.026455026455026454,
    "bootstrap95": [
      -0.015873015873015872,
      0.06613756613756613
    ],
    "better": 37,
    "worse": 27,
    "tied": 314
  },
  "fusion-bm25@5": {
    "n": 378,
    "delta": 0.07671957671957672,
    "bootstrap95": [
      0.03968253968253968,
      0.11375661375661375
    ],
    "better": 41,
    "worse": 12,
    "tied": 325
  },
  "fusion-bm25@10": {
    "n": 378,
    "delta": 0.06084656084656084,
    "bootstrap95": [
      0.023809523809523808,
      0.09788359788359788
    ],
    "better": 39,
    "worse": 16,
    "tied": 323
  }
}
```

## API usage and cost

```json
{
  "calls": 5516,
  "retries": 1,
  "prompt_tokens": 4937152,
  "cache_hit_tokens": 1577344,
  "completion_tokens": 130413,
  "cost_cny_offpeak": 3.91300688,
  "cost_cny_peak": 7.82601376,
  "unconfirmed_cost_upper_cny": 0
}
```

Costs are calculated from provider-reported tokens and published rates. Off-peak and peak estimates are both shown.
Identical answer prompts share one call. Identical question/reference/answer judge prompts share one call.
Same-model judging can be biased; these are estimated answer correctness scores, not human labels.
This split was already inspected for retrieval; choosing K on it is retrospective tuning, not a fresh confirmation set.
Message recall counts any fragment of a gold message. Answering receives only the retrieved fragment, not its full source.
No production default was changed. Recall cannot fall with nested K; answer accuracy may rise or fall.