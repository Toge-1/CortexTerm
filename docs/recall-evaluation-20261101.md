# 召回对照评测（2026-11-01）

本轮只比较检索方法，不调用聊天 API，不做后台经验提取，也不让模型作答。
评测期间不修改产品算法或根据测试成绩调整参数。

用户随后要求 GPU 加速。CPU 试跑已停止并保留；正式运行使用 RTX 3050 Laptop，
在 `artifacts/recall-20261101-gpu/` 完整重跑相同测试集。CPU 试跑成绩不混入正式结果。
权重版本、分块、语义阈值与评分不变。24 条文档的 CPU/GPU 向量最大分量差为 1.05e-7。
GPU 使用既有 CUDA PyTorch，通过项目内独立依赖环境运行；产品默认 CPU 编码器未修改。

## 数据与分组

- 官方 LongMemEval_S cleaned，固定版本 `98d7416c24c778c2fee6e6f3006e7a073259d48f`。
- 原始文件 277,383,467 字节，SHA256 为 `d6f21ea9d60a0d56f34a05b609c79c88a451d2ae03597821ea3d5a9678c3a442`。
- 500 题中，100 题为开发集（包含仓库以前发放的全部 80 道题），400 题为测试集。
- 测试集的 22 道无答案题不计入正例召回；378 道有答案题都具有消息级证据标注，引用的会话 ID 均存在。
- 不使用仓库旧 `public_sample_500.jsonl` 中裁剪过的 memory_context：旧采样代码优先选取了标准答案所在会话，该上下文不适合用于检验从完整历史找证据的能力。旧文件在此仅用于排除已接触题目 ID。

| 组 | 资料 | 排序 |
|---|---|---|
| BM25 | 完整历史的相同原文分块 | 产品当前 BM25 |
| E5 | 同上 | 本地多语言 E5 余弦相似度，阈值 0.8 |
| BM25 + E5 + RRF | 同上 | 产品当前融合排序，RRF 常数 60 |

复用产品的 1800 字符分块、1600 字符步长、角色前缀、分词、重叠合并和 E5 编码代码。
分别以 limit=5、limit=10 执行排名；融合每路候选数仍为 max(20, 3*limit)。
每题只查询自己的历史，不跨题搜索；相同原文共享向量计算缓存，不共享可检索资料。
问题、答案、has_answer 标记和答案会话 ID 都不写入检索文档。标准标签仅供评分函数使用。

## 怎么读成绩

- Message recall@5：前五条结果覆盖的已标注证据消息比例，先逐题计算，再平均。
- Any evidence@5：前五条是否找到了至少一条已标注消息。
- All annotated evidence@5：前五条是否覆盖了该题全部已标注消息。
- MRR：第一条正确证据排名的倒数；没找到记 0。
- Session 指标以会话为单位，粒度比 Message 粗，不能混用。

官方标签标在整条消息上，没有标出答案字符范围。因此找到某条证据消息的一个分块，
计为消息召回，但不能保证这一分块恰好包含答案。找齐全部标注消息也不等于最终回答正确。
这轮是英文聊天历史检索，不代表中文代码经验检索、旧三层记忆对照或 SWE-bench 修复率。

每题保留三组结果及正反差异，按问题类型拆分；报告按题配对的 bootstrap 区间。
背景会话可能重叠，区间只用于描述这个固定数据集，不声称完全独立或普遍有效。

## 运行和产物

从 `D:\MiniCode\CortexTerm` 执行：

```powershell
C:\Python314\python.exe -m benchmarks.recall_ab run --data artifacts/recall-20261101/longmemeval_s_cleaned.json --output artifacts/recall-20261101-gpu --embedding-python D:\MiniCode\CortexTerm\evals\.cache\recall-gpu39\Scripts\python.exe
```

它会校验冻结配置，跳过已完成题，复用已计算向量。不要同时启动两份评测进程。
仅刷新已有结果的统计，不重新计算向量：

```powershell
C:\Python314\python.exe -m benchmarks.recall_ab report --output artifacts/recall-20261101-gpu
```

正式产物位于 `artifacts/recall-20261101-gpu/`，原始数据仍复用 CPU 目录的下载文件：

- `manifest.json`：代码哈希、模型版本、参数和题目分区。
- `protocol.md`：运行前固定的规则。
- `results.jsonl`：逐题结果；完整运行应为 400 条，其中召回评分为 378 条。
- `summary.json` / `report.md`：每十题和结束时更新的统计；未达 400 条时属于中间结果。
- `paired-differences.json`：融合相对 BM25 的全部提升和退步案例。
- `vectors.sqlite`：评测专用向量缓存，不是用户记忆库。
- `harness.executed.py`：本次执行脚本快照。
- `run.log`：本次完整执行日志。

首次索引和查询向量编码由 GPU 完成，BM25 与余弦排名仍由 CPU 完成。
统计分别记录索引、查询编码、BM25、余弦计算时间；不能把 GPU 时间当成 CPU 时间。
为了避免对重复历史反复编码，评测缓存采用内容哈希及 float64 BLOB；计时不是产品 SQLite
JSON 存储路径下的端到端延迟，不能拿它直接宣传产品查询速度。
本轮付费 API 请求、计费输入 token、计费输出 token 均为 0；本地 E5 仍使用计算和存储资源。
