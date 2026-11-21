# CortexTerm Desktop

桌面版复用 Python Agent 核心，提供项目与会话侧栏、Markdown 对话、可折叠工具结果、交互审批和 Git 差异预览。

## 启动

在 CortexTerm 仓库中安装一次：

```powershell
python -m pip install -e .
npm install --prefix desktop
```

之后可以从任意项目目录启动：

```powershell
cortexterm-desktop
# 也可以从原入口打开
cortexterm --desktop
# 或指定项目
cortexterm-desktop --workspace D:\my-project
```

现有 `cortexterm` 仍启动终端版。桌面版目前从源码运行，依赖本机 Python 和已安装的 Electron；尚未制作独立安装包。

## 功能与边界

- 打开项目、新建会话、搜索及恢复同项目会话。共用 `~/.cortexterm/sessions` 和现有会话独占锁，不能同时编辑同一个会话。
- 复用模型配置、上下文压缩、全部内置工具、Skills、MCP 和 SQLite 记忆服务。没有另起一个 Agent 实现。
- 命令审批显示命令、目录和原因；文件审批显示完整 diff、授权范围，以及拒绝反馈。
- 桌面文案按现有权限实现展示：`allow_once` / `deny_once` 实际是会话级，因此明确标注“本会话”。
- 后台运行期间可以保留输入草稿。停止是协作式停止：待当前 HTTP 请求或正在执行的工具返回后，不再执行后续步骤。不会自动撤销已经完成的写入。
- 一轮完成、会话切换、退出时保存；运行中在模型步骤之间每 30 秒保存完整检查点。保留工具调用/结果配对，恢复不重跑工具。
- Git 面板只读展示当前工作区差异；大文件预览最多 180000 字符。不是完整 IDE，没有嵌入式代码编辑器或交互终端。
- 设置显示实际模型连接、Skills/MCP 状态，可打开原有配置文件、重新加载。密钥不传入页面。

## 结构

```text
Electron renderer（页面，无 Node 权限）
  → contextBridge 暴露的有限方法
  → Electron main（目录选择、窗口、IPC）
  → Python 子进程的 stdin/stdout JSON-lines
  → DesktopController
  → run_agent_turn / ToolRegistry / PermissionManager / MemoryService
```

Python 的协议输出独占 stdout，其他输出转 stderr；没有开放本地 HTTP 端口。后台回调推送界面状态，不轮询模型结果。审批用 `threading.Event` 挂起 Agent 线程，stdin 处理线程继续接收用户决定。页面开启隔离和沙箱，Markdown 经 DOMPurify 清理；本地资源采用固定允许列表。

## 验证

```powershell
python -m pytest -q tests/test_desktop.py tests/test_agent_loop.py tests/test_session_lock.py
npm run smoke --prefix desktop
```

桌面联调使用隔离目录与替身模型，实际执行文件工具和 unittest，并操作真实 Electron 页面。验证写入前审批、忙时草稿、命令审批、Git diff、保存/恢复；不调用模型 API，不写入用户会话或权限配置。截图在 `desktop/.smoke/`。

Electron 隔离与 IPC 参考：[安全指南](https://www.electronjs.org/docs/latest/tutorial/security)、[IPC 文档](https://www.electronjs.org/docs/latest/tutorial/ipc)。
