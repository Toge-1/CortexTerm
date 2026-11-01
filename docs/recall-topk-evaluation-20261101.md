# Top-K 检索召回与回答正确率评测

日期：2026-11-01。378 道可回答题，三种检索方法，每题固定 Top-10 后截取 2/5/10 条。

| 方法 | Top-K | 消息级召回率 | 回答正确率 | 答对题数 | 平均回答输入 / 输出 token |
|---|---:|---:|---:|---:|---:|
| BM25 | 2 | 48.91% | 46.30% | 175/378 | 529.1 / 33.9 |
| BM25 | 5 | 66.52% | 63.76% | 241/378 | 1139.6 / 37.3 |
| BM25 | 10 | 76.31% | 70.37% | 266/378 | 2204.6 / 40.8 |
| E5 | 2 | 46.61% | 42.86% | 162/378 | 574.9 / 36.7 |
| E5 | 5 | 65.05% | 62.17% | 235/378 | 1253.4 / 41.4 |
| E5 | 10 | 76.70% | 71.96% | 272/378 | 2433.8 / 45.4 |
| BM25 + E5 / RRF | 2 | 53.99% | 48.94% | 185/378 | 535.2 / 36.0 |
| BM25 + E5 / RRF | 5 | 75.00% | 71.43% | 270/378 | 1200.8 / 41.9 |
| BM25 + E5 / RRF | 10 | 83.28% | 76.46% | 289/378 | 2397.1 / 47.6 |

![比较图](evidence/recall-topk-20261101/topk-comparison.png)

## 如何解释默认 K

召回率随着嵌套前缀扩大只能保持或增加；回答正确率还受到证据完整性、干扰内容与回答模型能力影响。应同时比较准确率与 token，不预设 K=5 必须最好。

- 融合检索 K=5 对比 K=2：回答正确率差 +22.49 个百分点；88 题由错变对，3 题由对变错，287 题不变。逐题配对 bootstrap 95% 区间 [+17.99, +26.98] 个百分点。
- 融合检索 K=10 对比 K=5：回答正确率差 +5.03 个百分点；31 题由错变对，12 题由对变错，335 题不变。逐题配对 bootstrap 95% 区间 [+1.85, +8.47] 个百分点。

## 真实 API 用量与并行效率

| 阶段 | API 次数 | 输入 token | 其中缓存命中 | 输出 token | 按空闲价格估算 |
|---|---:|---:|---:|---:|---:|
| 回答 | 3,135 | 4,463,909 | 1,549,568 | 128,033 | ¥3.4575 |
| 评分 | 2,381 | 473,243 | 27,776 | 2,380 | ¥0.4555 |

累计费用估算 ¥3.9130（服务端 usage × 官方周末价格，非账户账单读取）。
实测最多 32 个同时在途请求；全量续跑耗时 180.0 秒，另有先前 9 请求小批验证。API 请求 5516 次，其中成功 5515 次，重试 1 次。
3,402 个逻辑回答条件合并为 3,135 个不同输入请求；评分对完全相同的问题、标准答案与回答复用结果。复用不会把不同证据上下文的请求合并。

## 口径与边界

- 回答和裁判均为 DeepSeek V4.1 Flash，关闭思考，temperature=0。裁判使用 LongMemEval 官方各题型评分提示词，不见检索方法和 K；这不是 GPT-4o 官方成绩，也不是人工正确率。
- 消息级召回只要求片段来自正确消息；回答模型只能看到片段原文，不能看到整条来源消息、标准答案或 gold 标签。
- 没有缺失评分、空回答或被 max_tokens 截断的回答。
- 400 个既有留出题中排除 22 道不可回答题，本轮不评估拒答能力。
- 本轮融合 Top-5 为 75.0%；之前是 74.7134%。旧评测的 K=5 候选池为 20，本轮固定使用 K=10 候选池 30，再截取前五，不能混用两个口径。
- 既有留出集已用于前次检索分析；据此选择 K 属于回顾性调参，应在新数据上验证。配对区间未校正多重比较。
- 只评估原文记忆检索与基于片段回答；不代表后台经验提取、作用域选择或 Coding Agent 修复率的提升。

## 本地运行产物

以下完整产物保留在本地 `artifacts/recall-topk-qa-20261101/`，未全部纳入 Git。

- `manifest.json`：冻结参数、数据与评分源码哈希、跑前成本估算。
- `prepared.json`：每道题的固定片段、逻辑条件、实际回答请求。
- `answers.jsonl` / `judgements.jsonl` / `api-calls.jsonl`：原始回复、裁判输出、真实 usage 与耗时。
- `results.jsonl`：3,402 个逐题条件的检索依据、答案、评分。
- `analysis.json`：分题型结果、各阶段用量与实测并发。
- `audit-examples.json`：按固定哈希抽取的不同 K 胜负样例，供人工审阅。
- `protocol.md`：完整实验协议与局限。

价格来源：https://api-docs.deepseek.com/zh-cn/quick_start/pricing/ ；官方评分源码：https://github.com/xiaowu0162/LongMemEval/blob/main/src/evaluation/evaluate_qa.py
## 仓库中的证据和评测程序

[证据目录](evidence/recall-topk-20261101/)包含冻结配置、汇总、分组统计、逐题指标和图表；
[metrics.jsonl](evidence/recall-topk-20261101/metrics.jsonl)保存全部 3,402 个条件的召回与判分，可复算表中的均值。
完整原始数据、向量缓存和请求上下文体积较大，留在本地；其哈希在证据目录中记录。
这里的逐题指标可核对统计，但不包含裁判全部输入，不能替代人工重判。

- `benchmarks/recall_ab.py`：三组离线检索对照；数据分区和运行步骤见[召回评测协议](recall-evaluation-20261101.md)。
- `benchmarks/gpu_embedding_worker.py`：独立 Python 环境中的 CUDA 编码进程。
- `benchmarks/recall_topk_qa.py`：固定 Top-10、截取 2/5/10、并行回答与评分、断点续跑及费用统计。
- `benchmarks/recall_topk_analysis.py`：从已完成的结果生成分析与图表，不调用模型。
- `benchmarks/recall_dashboard.py` / `recall_topk_dashboard.py`：本地进度与结果页面。

评测额外依赖 `httpx`、`matplotlib`；本地编码使用项目的 `semantic` 可选依赖。
离线召回脚本要求已缓存 E5 权重，并使用仓库中的 `evals/cases/public_sample_500.jsonl` 排除先前接触题目。
回答评测的 `prepare` 需要已完成的检索 `results.jsonl`、原始数据，
以及放在输出目录内的官方 `official_evaluate_qa.py`；校验版本时以 manifest 中的 SHA256 为准。
`prepare` 不调用 API，`run` 会使用环境变量 `DEEPSEEK_API_KEY` 产生费用；重新运行应先核对当时的模型、价格和预算。

```powershell
python -m benchmarks.recall_topk_qa prepare --data artifacts/recall-20261101/longmemeval_s_cleaned.json --retrieval artifacts/recall-20261101-gpu --out artifacts/recall-topk-qa-20261101
python -m benchmarks.recall_topk_qa run --workers 32 --budget-cny 30
python -m benchmarks.recall_topk_qa report
python -m benchmarks.recall_topk_dashboard --port 8766
```

运行后的脚本仅修正了 JSONL 按物理行读取，避免原文中的 Unicode 行分隔符被当成记录边界；
未重新调用模型，也未改写历史答案和判分。执行时脚本快照的哈希一并保留。
