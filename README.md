# CortexTerm

CortexTerm 是一款在本地代码仓库里工作的桌面 AI 编程助手。你可以交给它一个待实现的功能、一条失败的测试，或一个关于现有代码的问题。它能直接读取源码、修改文件并运行测试。你在同一个窗口里审阅改动，决定是否允许写入或执行命令。

[快速开始](#快速开始) · [技术实现](#技术实现) · [评测结果](#评测结果) · [桌面演示](#桌面演示) · [English](README.en.md)

## 工作区功能

- **查代码、改代码、跑测试。** 浏览目录、跨文件搜索文本，用 Python 的抽象语法树（AST）定位函数和类，再按行读取源码、提交局部补丁。测试失这个an败时，Agent 能读到命令输出，继续排查。
- **审阅每项需要授权的操作。** 文件写入前可以看具体增删的行，运行受控命令前可以看命令和工作目录。你可以批准、拒绝并说明原因，也可以在 Git 差异面板选中某一行，让 Agent 针对这行继续改。
- **同时跟进多个任务。** 会话按项目目录组织。一个会话在运行或等审批时，你可以切到另一个会话，也可以给进行中的任务补充要求。退出后能恢复已保存的对话、工具调用和执行结果。
- **找回以前做过的工作。** 连续调试时，Agent 可以找回本次会话早先的报错原文。另开会话后，也能按问题检索过去的项目决定和经验，回到当时的消息核对依据。
- **接入自己的工作流程。** 把团队的操作步骤写成 Skill，Agent 需要时加载。已有的 MCP 服务可以把外部工具注册到同一套执行流程里。[工具与配置](docs/reference.md)

![CortexTerm 桌面工作区，左侧为项目和会话，中间为当前任务，右侧为 Git 差异](docs/media/desktop-workspace.webp)

## 技术实现

**桌面与执行。** Electron 管理项目、聊天和审批界面，通过标准输入输出上的逐行 JSON 与 Python 子进程通信。Python 通过 Anthropic Messages 兼容接口请求模型。模型提出工具调用后，注册表校验参数并执行，结果回到下一次模型请求。等待审批时只暂停相应会话的 Agent 线程，窗口仍能处理输入。[桌面架构](desktop/README.md) · [Agent 循环源码](cortexterm/agent_loop.py)

**长会话与恢复。** 每次请求模型前，程序先估算上下文大小。接近上限时，保留最近的消息，把较早的内容压成摘要，切分时保持工具调用和结果配对。原文随会话存盘，Agent 可以用 `history_search` 找到归档，再用 `history_read` 读回完整错误。桌面端在模型步骤之间定期保存检查点，重新打开会话即可从最近一次保存继续。[上下文压缩](docs/context-compaction.md) · [会话保护](docs/session-ownership.md)

**跨会话记忆。** 每轮结束后，原始消息写入 SQLite。后台从本轮对话提取可复用的经验，记录适用范围和来源。Agent 在需要时调用 `memory_search`。关键词检索用 BM25 匹配函数名、报错等原词，启用本地多语言 E5 后还能召回换了措辞的记录，两路排名通过 RRF 合并。经验和历史片段均可追溯到原始消息。[记忆设计](docs/memory-v2.md) · [语义检索](docs/memory-semantic-retrieval.md)

## 评测结果

| 评测 | 测了什么 | 结果 |
| --- | --- | --- |
| 仓库修复 · SWE-bench | 选取 50 道真实仓库任务。Agent 根据 issue 生成补丁，由官方 Docker 评测器检查指定的失败测试是否修好、原先通过的测试是否仍通过。 | **44/50 道解决（88%）** |
| 历史问答 · LongMemEval_S | 同一组 378 道可回答题，每题最多给模型 5 段历史原文。对比单用 BM25 和加入 E5 后的融合检索。 | 消息召回率 **66.52% → 75.00%**，回答正确率 **63.76% → 71.43%**，净多答对 **29 道**。 |
| 源码读取 | 在 12 个文件中读取 82 个已知起止行的函数，逐行核对内容，对比默认字符分页和按行读取。 | 调用从 **185 次降至 82 次**，返回字符数减少 **93.4%**。 |

[仓库补丁生成脚本](evals/run_swebench_harness.py) · [问答评分方法与 Top-K 对照](docs/recall-topk-evaluation-20261101.md) · [逐函数测量](artifacts/optimization_20261017/measurements.json)

回归测试还覆盖了写入前审批，以及连续压缩两次、重新打开会话后读回最早的归档原文。[审批用例](tests/test_desktop.py#L54) · [归档用例](tests/test_history_tools.py)

<details>
<summary>查看 378 道历史问答的逐题对比</summary>

<picture>
  <source media="(prefers-reduced-motion: reduce)" srcset="docs/media/retrieval-outcomes-zh.png">
  <img src="docs/media/retrieval-outcomes-zh.gif" width="820" alt="同一组 378 道历史问答，每格一道。BM25 与融合检索都答对 229 道，都答错 96 道。融合后 41 道由错转对，12 道由对转错。">
</picture>

两种检索方法各答对 241 道和 270 道。其中 41 道由错转对，12 道由对转错。两组均由 DeepSeek V4.1 Flash 作答和评分。[逐题记录](docs/evidence/recall-topk-20261101/metrics.jsonl)

</details>

## 桌面演示

<picture>
  <source media="(prefers-reduced-motion: reduce) and (max-width: 640px)" srcset="docs/media/search-review-zh-compact.png">
  <source media="(prefers-reduced-motion: reduce)" srcset="docs/media/search-review-zh-wide.png">
  <source media="(max-width: 640px)" srcset="docs/media/search-review-zh-compact.gif">
  <img src="docs/media/search-review-zh-wide.gif" width="1080" alt="在桌面窗口审阅补丁并批准。网页上随即可以按名称搜索待办。">
</picture>

<details>
<summary>播放完整录屏（1 分钟）</summary>

https://github.com/user-attachments/assets/b823922f-4fe6-4764-bb3f-acf219aaf07f

[下载 MP4](https://github.com/Toge-1/CortexTerm/raw/refs/heads/main/docs/media/cortexterm-desktop-demo.mp4) · [静态画面](docs/media/search-review-zh-wide.png)

</details>

## 快速开始

从源码启动桌面版，需要 Python 3.11+、Node.js 22.12+ 和模型服务的 API 凭据。

```bash
git clone https://github.com/Toge-1/CortexTerm.git
cd CortexTerm
python -m pip install -e .
npm ci --prefix desktop
cortexterm --install
cortexterm-desktop
```

配置向导会保存模型设置。打开窗口后，在侧栏选择项目目录，新建聊天即可。[可选语义检索、命令行入口与环境配置](docs/reference.md)

在支持原生进程隔离的 Windows 11 上，CortexTerm 通过微软 MXC 启动命令、测试和调试进程。首次运行会下载适合本机架构的执行器并校验 SHA-256。项目目录和进程私有临时目录可写。想把测试报告写到项目之外，直接说“把报告导出到 `D:\reports`”。Agent 可以在工具参数 `write_dirs` 中申请该目录，你在桌面或终端确认后，授权仅对这次命令及其子进程生效。一次失败的命令不会被自动重放。

这个策略限制本机进程的文件写入，保留开发工具的网络访问。Git 和 Docker 客户端也走相同入口，Docker 服务端和独立配置的 MCP 服务有各自的权限。Windows 无法启动 MXC 时工具会返回错误。[微软的 Windows 版本要求](https://github.com/microsoft/mxc/blob/v1.2.0/docs/backends/process-container/os-version-support.md)

[工具与配置](docs/reference.md) · [记忆与来源](docs/memory-v2.md) · [会话占用保护](docs/session-ownership.md) · [自动化测试](https://github.com/Toge-1/CortexTerm/actions/workflows/tests.yml) · [MIT 许可证](LICENSE)
