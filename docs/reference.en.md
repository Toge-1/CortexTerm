# Installation options, tools and configuration

[Back to CortexTerm](../README.en.md) · [中文](reference.md)

## Installation options

For local semantic memory retrieval, run once from the checkout:

```bash
python -m pip install -e ".[semantic]"
python -m cortexterm.memory_v2 setup-semantic
```

This adds CPU embeddings from `intfloat/multilingual-e5-small`, fused with BM25 using RRF. SQLite stores vectors; no vector database server is required. Searches run offline after setup, with an explicit BM25 fallback if the encoder is unavailable. The base package has no third-party runtime dependencies; this optional feature uses sentence-transformers / PyTorch. See [retrieval details](memory-semantic-retrieval.md).

If the shell cannot find the launcher, open the desktop app with the same Python installation.

```bash
python -m cortexterm.desktop.launcher
```

### Optional command-line interface

`cortexterm` opens the interactive terminal. Expand the instructions for your system if you need to configure its launcher.

<details>
<summary><strong>Windows</strong></summary>

1. Press `Win+R` and enter `sysdm.cpl`.
2. Open Advanced → Environment Variables.
3. Edit `Path` under User Variables.
4. Add `%USERPROFILE%\.cortexterm\bin`.
5. Restart the terminal and run `cortexterm.bat`.

</details>

<details>
<summary><strong>macOS (zsh)</strong></summary>

```bash
echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.zshrc
source ~/.zshrc
cortexterm
```

</details>

<details>
<summary><strong>Linux (bash)</strong></summary>

```bash
echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.bashrc
source ~/.bashrc
cortexterm
```

</details>

## Built-in Tools

The default registry covers the tools below. Configured MCP servers can register additional tools. Use `/tools` in the terminal to list the tools available in your session.

| Category | Tool | Purpose |
|----------|------|---------|
| Interaction and memory | `ask_user` | Ask the user a question during execution |
| Interaction and memory | Background extraction | Extract scoped experiences after a turn, deduplicate and supersede older records |
| Interaction and memory | `memory_search` / `memory_read` | Retrieve experiences and history, or read source evidence by ID |
| Interaction and memory | `memory_status` | Check memory saves for the last three completed turns in the current session on request |
| Conversation archive | `history_search` | Search compacted original messages in the current session and return IDs/snippets |
| Conversation archive | `history_read` | Read archived text in bounded chunks with links to associated tool calls/results |
| Files | `list_files` | List directory contents |
| Files | `grep_files` | Search files with regular expressions |
| Files | `read_file` | Read files by line range |
| Files | `write_file` | Create or overwrite files |
| Files | `modify_file` | Modify file contents |
| Files | `edit_file` | Perform structured text edits |
| Files | `patch_file` | Apply patches |
| Commands | `run_command` | Execute shell commands |
| Commands | `run_with_debug` | Execute commands and assist with error analysis |
| Web and API | `web_fetch` | Fetch web content |
| Web and API | `web_search` | Call a search provider |
| Web and API | `api_tester` | Test HTTP APIs |
| Tasks | `todo_write` | Manage task lists |
| Git | `git` | Perform Git workflow operations |
| Notebook | `notebook_edit` | Edit Jupyter notebooks |
| Code intelligence | `find_symbols` | Find symbols using the AST |
| Code intelligence | `find_references` | Find symbol references |
| Code intelligence | `get_ast_info` | Inspect AST structure |
| Code intelligence | `multi_edit` | Apply multiple edits |
| Code intelligence | `code_review` | Analyze code quality issues |
| Visualization | `file_tree` | Render directory trees |
| Visualization | `diff_viewer` | Display code differences |
| Testing | `test_runner` | Discover and run tests |
| Development | `db_explorer` | Query SQLite databases |
| Development | `docker_helper` | Run Docker and Compose operations |
| Governance | `governance_audit` | Audit tool and configuration governance |
| Skills | `load_skill` | Load domain-specific skill instructions |

---

## Configuration

User-level settings are stored in `~/.cortexterm/settings.json`:

```json
{
  "model": "claude-sonnet-4-20250514",
  "env": {
    "ANTHROPIC_BASE_URL": "https://api.anthropic.com",
    "ANTHROPIC_AUTH_TOKEN": "your-token-here"
  }
}
```

Common environment variables:

| Variable | Purpose | Default |
|----------|---------|---------|
| `ANTHROPIC_API_KEY` | Anthropic API key | none |
| `ANTHROPIC_AUTH_TOKEN` | Alternative authentication token | none |
| `ANTHROPIC_BASE_URL` | API base URL | `https://api.anthropic.com` |
| `ANTHROPIC_MODEL` | Anthropic model name | none |
| `CORTEXTERM_MODEL` | Override the configured model | none |
| `CORTEXTERM_MAX_OUTPUT_TOKENS` | Maximum model output tokens | provider default |
| `CORTEXTERM_MAX_RETRIES` | Retry count for retryable API errors | `4` |
| `CORTEXTERM_REQUEST_TIMEOUT_SECONDS` | Per-request timeout in seconds | `60` |
| `CORTEXTERM_MODEL_MODE` | Set to `mock` to run without an API | none |
| `CORTEXTERM_RUN_LIVE_API_TESTS` | Set to `1` to enable live API tests | none |

---

## Usage

In the desktop window, choose a project and start a chat. Use the file picker to reference code and the changes panel to inspect the working tree.

### Terminal Slash Commands

| Command | Purpose |
|---------|---------|
| `/help` | Show help |
| `/tools` | List tools |
| `/cost` | Show the current session cost |
| `/config` | Show configuration diagnostics |
| `/context` | Show context-window usage |
| `/memory` | Show memory-system status |
| `/exit` | Exit CortexTerm |

### Terminal Keyboard Shortcuts

| Key | Action |
|-----|--------|
| `Enter` | Submit input |
| `Up` / `Down` | Navigate input history |
| `PageUp` / `PageDown` | Scroll the transcript |
| `Ctrl+C` | Cancel the current operation |
| `Ctrl+U` | Clear the input line |

---

## Development and Testing

```bash
git clone https://github.com/Toge-1/CortexTerm.git
cd CortexTerm

# Install the project and test dependencies in editable mode
python -m pip install -e ".[dev]"

# Run local tests
python -m pytest

# Start without an API key
CORTEXTERM_MODEL_MODE=mock cortexterm

# Optional: explicitly enable live API tests (makes external requests)
CORTEXTERM_RUN_LIVE_API_TESTS=1 python -m pytest tests/test_integration.py -k LiveAPI
```

In PowerShell, set a temporary environment variable like this:

```powershell
$env:CORTEXTERM_MODEL_MODE = "mock"
cortexterm
```
