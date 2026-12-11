# 安装选项、工具与配置

[返回 CortexTerm 首页](../README.md) · [English](reference.en.md)

## 安装选项

启用本地语义检索，在仓库目录执行一次：

```bash
python -m pip install -e ".[semantic]"
python -m cortexterm.memory_v2 setup-semantic
```

它使用 `intfloat/multilingual-e5-small` 在 CPU 上生成向量，与 BM25 双路召回后按 RRF 排序。数据和向量仍存 SQLite，不需另开数据库服务。模型下载后查询离线运行，不消耗聊天 API token。**基础包零第三方运行依赖。语义检索额外依赖 sentence-transformers / PyTorch。** 未安装模型时明确回退 BM25。缓存、耗时及检索边界见 [语义检索说明](memory-semantic-retrieval.md)。

如果系统找不到启动命令，可以用安装时的 Python 打开桌面版。

```bash
python -m cortexterm.desktop.launcher
```

### 可选的命令行入口

`cortexterm` 打开交互式终端。需要手动配置该入口时，展开对应系统的说明。

<details>
<summary><strong>Windows</strong></summary>

1. 按 `Win+R`，输入 `sysdm.cpl`。
2. 打开“高级”→“环境变量”。
3. 编辑用户变量中的 `Path`。
4. 添加 `%USERPROFILE%\.cortexterm\bin`。
5. 重启终端，执行 `cortexterm.bat`。

</details>

<details>
<summary><strong>macOS（zsh）</strong></summary>

```bash
echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.zshrc
source ~/.zshrc
cortexterm
```

</details>

<details>
<summary><strong>Linux（bash）</strong></summary>

```bash
echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.bashrc
source ~/.bashrc
cortexterm
```

</details>

## 内置工具

默认工具覆盖以下类别。配置的 MCP Server 还可以注册外部工具。当前清单可通过终端中的 `/tools` 查看。

| 类别 | 工具 | 功能 |
|------|------|------|
| 用户交互与记忆 | `ask_user` | 在执行过程中向用户提问 |
| 用户交互与记忆 | 后台自动记忆 | 每轮结束后提取经验、选择范围、去重及更新。不再提供 `remember` 工具 |
| 用户交互与记忆 | `memory_search` | 在 Memory V2 中按任务、时间与作用域搜索历史经验 |
| 用户交互与记忆 | `memory_read` | 按 ID 读取记忆、原始事件与过时记录，支持分页 |
| 历史归档 | `history_search` | 搜索当前会话被压缩的原始消息，返回编号和片段 |
| 历史归档 | `history_read` | 按编号分段读取归档原文和工具调用关联 |
| 文件操作 | `list_files` | 列出目录内容 |
| 文件操作 | `grep_files` | 跨文件正则搜索 |
| 文件操作 | `read_file` | 按行读取文件 |
| 文件操作 | `write_file` | 创建或覆盖文件 |
| 文件操作 | `modify_file` | 修改文件内容 |
| 文件操作 | `edit_file` | 执行结构化文本编辑 |
| 文件操作 | `patch_file` | 应用补丁 |
| 命令执行 | `run_command` | 执行 Shell 命令 |
| 命令执行 | `run_with_debug` | 执行命令并辅助分析错误 |
| Web 与 API | `web_fetch` | 获取网页内容 |
| Web 与 API | `web_search` | 调用搜索接口 |
| Web 与 API | `api_tester` | 测试 HTTP API |
| 任务管理 | `todo_write` | 管理任务列表 |
| Git | `git` | 执行 Git 工作流操作 |
| Notebook | `notebook_edit` | 编辑 Jupyter Notebook |
| 代码分析 | `find_symbols` | 基于 AST 查找符号 |
| 代码分析 | `find_references` | 查找符号引用 |
| 代码分析 | `get_ast_info` | 获取 AST 结构信息 |
| 代码分析 | `multi_edit` | 批量执行多处编辑 |
| 代码分析 | `code_review` | 分析代码质量问题 |
| 可视化 | `file_tree` | 生成目录树 |
| 可视化 | `diff_viewer` | 展示代码差异 |
| 测试 | `test_runner` | 发现并运行测试 |
| 开发辅助 | `db_explorer` | 查询 SQLite 数据库 |
| 开发辅助 | `docker_helper` | 执行 Docker 与 Compose 操作 |
| 治理 | `governance_audit` | 检查工具和配置治理问题 |
| Skills | `load_skill` | 加载领域技能说明 |

---

## 配置

用户级配置保存在 `~/.cortexterm/settings.json`：

```json
{
  "model": "claude-sonnet-4-20250514",
  "compaction": {
    "enabled": true,
    "strategy": "pi",
    "reserveTokens": 16384,
    "keepRecentTokens": 20000
  },
  "env": {
    "ANTHROPIC_BASE_URL": "https://api.anthropic.com",
    "ANTHROPIC_AUTH_TOKEN": "your-token-here"
  }
}
```

常用环境变量：

| 变量 | 作用 | 默认值 |
|------|------|--------|
| `ANTHROPIC_API_KEY` | Anthropic API Key | 无 |
| `ANTHROPIC_AUTH_TOKEN` | 备用认证令牌 | 无 |
| `ANTHROPIC_BASE_URL` | API 地址 | `https://api.anthropic.com` |
| `ANTHROPIC_MODEL` | Anthropic 模型名 | 无 |
| `CORTEXTERM_MODEL` | 覆盖配置文件中的模型 | 无 |
| `CORTEXTERM_MAX_OUTPUT_TOKENS` | 最大输出 token 数 | 服务商默认值 |
| `CORTEXTERM_MAX_RETRIES` | 可重试 API 错误的重试次数 | `4` |
| `CORTEXTERM_REQUEST_TIMEOUT_SECONDS` | 单次请求超时秒数 | `60` |
| `CORTEXTERM_MODEL_MODE` | 设为 `mock` 可无 API 运行 | 无 |
| `CORTEXTERM_RUN_LIVE_API_TESTS` | 设为 `1` 才运行真实 API 测试 | 无 |

---

## 使用

在桌面窗口选择项目，点击 **新聊天** 输入任务。需要代码上下文时点击 **引用文件**，要检查工作区差异时点击右上角的 **变更**。

### 终端模式的斜杠命令

| 命令 | 功能 |
|------|------|
| `/help` | 显示帮助 |
| `/tools` | 列出工具 |
| `/cost` | 显示当前会话费用 |
| `/config` | 显示配置诊断信息 |
| `/context` | 显示上下文窗口使用情况 |
| `/memory` | 显示记忆系统状态 |
| `/exit` | 退出 CortexTerm |

### 终端模式的快捷键

| 按键 | 功能 |
|------|------|
| `Enter` | 提交输入 |
| `Up` / `Down` | 切换输入历史 |
| `PageUp` / `PageDown` | 滚动对话记录 |
| `Ctrl+C` | 取消当前操作 |
| `Ctrl+U` | 清空输入行 |

---

## 开发与测试

```bash
git clone https://github.com/Toge-1/CortexTerm.git
cd CortexTerm

# 安装项目和测试依赖，源码修改立即生效
python -m pip install -e ".[dev]"

# 运行本地测试
python -m pytest

# 无需 API 密钥启动
CORTEXTERM_MODEL_MODE=mock cortexterm

# 可选：显式启用真实 API 测试（会发起外部请求）
CORTEXTERM_RUN_LIVE_API_TESTS=1 python -m pytest tests/test_integration.py -k LiveAPI
```

PowerShell 设置临时环境变量时使用：

```powershell
$env:CORTEXTERM_MODEL_MODE = "mock"
cortexterm
```
