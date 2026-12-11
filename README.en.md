# CortexTerm

CortexTerm is a desktop AI coding assistant that works in your local repository. Give it a feature to implement, a failing test to investigate, or a question about existing code. It can read source files, make edits, and run tests. You review changes and decide which writes and commands to approve in the same window.

[Quick start](#quick-start) · [How it works](#how-it-works) · [Evaluations](#evaluations) · [Desktop demo](#desktop-demo) · [中文](README.md)

## In the workspace

- **Navigate, edit, and test.** Browse directories, search across files, locate functions and classes with Python’s abstract syntax tree (AST), read a range of lines, and apply a targeted patch. When a test fails, the agent can use the command output to investigate.
- **Review operations that need approval.** Inspect the lines a file change would add or remove, or see the exact command and working directory before a command runs. Approve, decline with feedback, or select a line in the Git diff and ask the agent to revise it.
- **Work across tasks.** Chats are grouped by project directory. Switch to another chat while a task runs or waits for approval, or add instructions to a task in progress. Reopening a saved chat restores its messages, tool calls, and results.
- **Recover earlier work.** During a debugging session the agent can retrieve the original error from an earlier run. In a new chat it can search for past project decisions and follow a result back to the messages that support it.
- **Bring your own workflows.** Package a team's procedure as a Skill that the agent loads on demand. Register tools from an MCP server to make them available through the same tool registry. [Tools and configuration](docs/reference.en.md)

![The CortexTerm desktop with projects and chats on the left, the active task in the middle, and its Git diff on the right](docs/media/desktop-workspace.webp)

## How it works

**Desktop and runtime.** Electron handles projects, chats, and approval controls. It talks to a Python child process over newline-delimited JSON on standard input and output. Python calls the configured model through an Anthropic Messages-compatible API. When the model requests a tool, a registry validates the arguments and executes the call. The result is included in the next model request. A pending approval pauses that chat's agent thread while the window continues to handle input. [Desktop architecture](desktop/README.md) · [Agent loop source](cortexterm/agent_loop.py)

**Long sessions and recovery.** Before each model request, CortexTerm estimates the context size. As it approaches the limit, it keeps recent messages and summarizes older ones, choosing a boundary that keeps tool calls paired with their results. The originals are saved with the session. The agent can use `history_search` and `history_read` to retrieve an exact error even after compaction. The desktop app checkpoints between model steps so a chat can resume from its last save. [Context compaction](docs/context-compaction.md) · [Session ownership](docs/session-ownership.md)

**Cross-session memory.** SQLite stores the original messages after each turn. A background worker extracts reusable lessons and records their scope and sources. When the agent needs a lookup, it calls `memory_search`. BM25 matches exact terms such as symbols and errors. An optional local multilingual E5 encoder also retrieves records phrased differently. Reciprocal rank fusion combines the rankings. Both lessons and history fragments link back to their source messages. [Memory design](docs/memory-v2.md) · [Semantic retrieval](docs/memory-semantic-retrieval.md)

## Evaluations

| Evaluation | What was tested | Result |
| --- | --- | --- |
| Repository repair · SWE-bench | 50 selected repository issues. The agent generates a patch from each issue, and the official Docker evaluator checks that the designated failing tests are fixed and the designated passing tests still pass. | **44/50 resolved (88%)** |
| History QA · LongMemEval_S | The same 378 answerable questions, with up to five excerpts from raw chat history per answer. BM25 alone versus BM25 fused with E5. | Evidence-message recall **66.52% → 75.00%**. Answer accuracy **63.76% → 71.43%**, a net gain of **29 correct answers**. |
| Source reading | 82 functions with known line ranges in 12 files. We compared default character paging with reading by line range and checked the retrieved functions line by line. | **185 → 82** tool calls and **93.4% fewer characters** returned. |

[Patch generation code](evals/run_swebench_harness.py) · [QA scoring and Top-K comparison](docs/recall-topk-evaluation-20261101.md) · [Per-function measurements](artifacts/optimization_20261017/measurements.json)

Regression tests also cover approval before a write and retrieving the original archived text after two compactions and a session reload. [Approval test](tests/test_desktop.py#L54) · [Archive tests](tests/test_history_tools.py)

<details>
<summary>See how the answers changed across the 378 questions</summary>

<picture>
  <source media="(prefers-reduced-motion: reduce)" srcset="docs/media/retrieval-outcomes-en.png">
  <img src="docs/media/retrieval-outcomes-en.gif" width="820" alt="One square for each of 378 questions. Both methods answered 229 correctly and missed 96. Adding E5 turned 41 misses into correct answers and 12 correct answers into misses.">
</picture>

BM25 answered 241 questions correctly and hybrid retrieval answered 270. Of those, 41 answers changed from wrong to right and 12 from right to wrong. DeepSeek V4.1 Flash handled answering and grading in both groups. [Per-question results](docs/evidence/recall-topk-20261101/metrics.jsonl)

</details>

## Desktop demo

<picture>
  <source media="(prefers-reduced-motion: reduce) and (max-width: 640px)" srcset="docs/media/search-review-en-compact.png">
  <source media="(prefers-reduced-motion: reduce)" srcset="docs/media/search-review-en-wide.png">
  <source media="(max-width: 640px)" srcset="docs/media/search-review-en-compact.gif">
  <img src="docs/media/search-review-en-wide.gif" width="1080" alt="The user approves a patch in CortexTerm and filters the to-do list by name in the updated page.">
</picture>

<details>
<summary>Play the full one-minute recording</summary>

https://github.com/user-attachments/assets/b823922f-4fe6-4764-bb3f-acf219aaf07f

[Download MP4](https://github.com/Toge-1/CortexTerm/raw/refs/heads/main/docs/media/cortexterm-desktop-demo.mp4) · [View the still](docs/media/search-review-en-wide.png)

</details>

## Quick start

Running the desktop app from source requires Python 3.11+, Node.js 22.12+ and credentials for your model provider.

```bash
git clone https://github.com/Toge-1/CortexTerm.git
cd CortexTerm
python -m pip install -e .
npm ci --prefix desktop
cortexterm --install
cortexterm-desktop
```

The setup wizard saves your model settings. Choose a project folder in the sidebar and start a chat. [Optional semantic search, CLI setup and configuration](docs/reference.en.md)

On Windows 11 systems with native process isolation, CortexTerm launches commands, tests and debuggers through Microsoft MXC. On first use it downloads the executable for your architecture and verifies its SHA-256. The project and the process's private temporary directory are writable. To export a report elsewhere, tell the agent the destination, for example `D:\reports`. The tool can request it through `write_dirs`. Approval in the desktop or terminal grants that directory to this invocation and its children. Failed work is never automatically replayed.

The policy restricts local filesystem writes and permits development network traffic. Git and Docker clients use the same launcher. The Docker daemon and separately configured MCP servers have their own permissions. An unavailable Windows sandbox returns a tool error. [Windows version requirements](https://github.com/microsoft/mxc/blob/v1.2.0/docs/backends/process-container/os-version-support.md)

[Tools and configuration](docs/reference.en.md) · [Memory and evidence](docs/memory-v2.md) · [Session ownership](docs/session-ownership.md) · [CI](https://github.com/Toge-1/CortexTerm/actions/workflows/tests.yml) · [MIT license](LICENSE)
