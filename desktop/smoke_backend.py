"""Isolated desktop integration test. Real tools; deterministic model; no API or user profile."""
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent / '.smoke'
WORKSPACE = ROOT / 'workspace'
WORKSPACE.mkdir(parents=True, exist_ok=True)
(WORKSPACE / 'checkout.py').write_text('def shipping_fee(subtotal):\n    return 0 if subtotal > 99 else 10\n', encoding='utf8')
(WORKSPACE / 'test_checkout.py').write_text('''import unittest
from checkout import shipping_fee
class CheckoutTests(unittest.TestCase):
    def test_exact_threshold(self):
        self.assertEqual(shipping_fee(99), 0)
    def test_below_threshold(self):
        self.assertEqual(shipping_fee(80), 10)
''', encoding='utf8')
subprocess.run(['git', 'init', '-q', str(WORKSPACE)], check=True)
subprocess.run(['git', '-C', str(WORKSPACE), 'add', 'checkout.py', 'test_checkout.py'], check=True)
subprocess.run(['git', '-C', str(WORKSPACE), '-c', 'user.name=Desktop test', '-c', 'user.email=test@localhost',
                'commit', '-qm', 'Isolated desktop test fixture'], capture_output=True)

import cortexterm.config as config
config.CORTEXTERM_DIR = ROOT / 'profile'
config.CORTEXTERM_PERMISSIONS_PATH = ROOT / 'profile' / 'permissions.json'
import cortexterm.permissions as permissions
permissions._read_permission_store = lambda: {}
import cortexterm.desktop.controller as module
from cortexterm.tooling import ToolRegistry
from cortexterm.tools.read_file import read_file_tool
from cortexterm.tools.edit_file import edit_file_tool
from cortexterm.tools.run_command import run_command_tool
from cortexterm.types import AgentStep

class FixtureModel:
    def next(self, messages):
        if any(m.get('content') == '核对当前工作目录' for m in messages):
            if any(m.get('toolUseId') == 'cwd-probe' and m['role'] == 'tool_result' for m in messages):
                return AgentStep(type='assistant', content='已读取当前目录的标记文件。')
            return AgentStep(type='tool_calls', calls=[{'id': 'cwd-probe', 'toolName': 'read_file',
                                                       'input': {'path': 'workspace-probe.txt'}}])
        if any(m.get('content') == '另一条会话' for m in messages):
            return AgentStep(type='assistant', content='独立会话已完成。')
        last = next(i for i, m in enumerate(messages) if m['role'] == 'user')
        count = sum(m['role'] == 'tool_result' for m in messages[last:])
        calls = [
            ('read_file', {'path': 'checkout.py'}),
            ('edit_file', {'path': 'checkout.py', 'old': 'subtotal > 99', 'new': 'subtotal >= 99'}),
            ('run_command', {'command': 'python -m unittest -v'}),
        ]
        if count < len(calls):
            name, args = calls[count]
            return AgentStep(type='tool_calls', content='包邮判断遗漏了恰好 99 元的边界。我会修正判断，再运行现有测试。' if count == 1 else '',
                             calls=[{'id': f'test-{count}', 'toolName': name, 'input': args}])
        extra = ' 已收到补充要求。' if any(m.get('content') == '说明测试结果' for m in messages) else ''
        return AgentStep(type='assistant', content='已修复包邮的边界条件。\n\n- 将 `subtotal > 99` 改为 `subtotal >= 99`。\n- 原有 **2 项测试全部通过**。\n- 测试文件没有修改。\n\n这是桌面联调测试，使用替身模型和真实工具执行，没有调用模型 API。' + extra)

def factory(cwd):
    return {'runtime': {'model': '联调测试 · 替身模型', 'baseUrl': ''}, 'model': FixtureModel(), 'memory': None,
            'tools': ToolRegistry([read_file_tool, edit_file_tool, run_command_tool]), 'context': None, 'error': ''}
OriginalController = module.DesktopController
module.DesktopController = lambda emit: OriginalController(emit, factory=factory)
sys.argv = [sys.argv[0], '--workspace', str(WORKSPACE)]
from cortexterm.desktop.__main__ import main
main()
