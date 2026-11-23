# CortexTerm Desktop

桌面版复用 Python Agent 核心，提供项目与会话侧栏、Markdown 对话、可折叠工具结果、交互审批和 Git 差异预览。

## 启动

准备好 Python 3.11+ 和 Node.js 22.12+ 后，在 CortexTerm 仓库中安装依赖并配置模型。

```powershell
python -m pip install -e .
npm ci --prefix desktop
cortexterm --install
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
- 会话 A 正在运行或等审批时，可以切到会话 B 继续工作。侧栏显示运行状态和待审批会话，每个会话有独立草稿、模型上下文、停止与审批控制。同一目录的并行会话使用同一份项目文件。
- 运行中按 Enter 可补充要求。目前正在执行的请求和工具批次会先完成，补充在下次模型请求前加入上下文。如果本轮已经给出最终回复，补充自动成为下一轮。等候中的补充可以收回编辑。停止会保留尚未发送的补充，关闭应用时会询问是否停止所有运行中的会话。
- 一轮完成、会话切换、退出时保存；运行中在模型步骤之间每 30 秒保存完整检查点。保留工具调用/结果配对，恢复不重跑工具。
- 输入框的「引用文件」可多选项目文件并插入相对路径。Git 面板展示当前工作区差异，可点行号引用文件、行号及代码到输入框，删除行会标注修改前的位置。大文件预览最多 180000 字符。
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
