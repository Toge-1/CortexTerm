const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
module.exports = async ({ win, rpc, finishClose, root }) => {
  const out = path.join(root, '.smoke'); fs.mkdirSync(out, { recursive: true });
  const js = source => win.webContents.executeJavaScript(source, true);
  const errors = [];
  win.webContents.on('console-message', event => { if (String(event.message).includes('Error')) errors.push(event.message); });
  async function until(predicate, label, ms = 15000) {
    const end = Date.now() + ms;
    while (Date.now() < end) { if (await predicate()) return; await new Promise(r => setTimeout(r, 80)); }
    throw new Error('Timed out: ' + label);
  }
  async function capture(name) {
    await js('new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))');
    await new Promise(r => setTimeout(r, 200));
    fs.writeFileSync(path.join(out, name + '.png'), (await win.webContents.capturePage()).toPNG());
  }
  await until(() => js(`document.getElementById('model-name').textContent.includes('替身')`), 'initial state');
  await capture('01-welcome');
  await js(`document.getElementById('prompt').value='修复 checkout.py 的包邮边界：满 99 元（包含 99）应免运费。修改后运行原有测试，不要改测试文件。';document.getElementById('prompt').dispatchEvent(new Event('input'));document.getElementById('composer').requestSubmit();`);
  await until(async () => (await rpc('snapshot')).approval?.kind === 'edit', 'file approval');
  assert.match(fs.readFileSync(path.join(out, 'workspace', 'checkout.py'), 'utf8'), /subtotal > 99/);
  await until(() => js(`!!document.getElementById('approve-action')`), 'approval UI');
  const runningId = (await rpc('snapshot')).sessionId;
  await js(`document.getElementById('prompt').value='说明测试结果';document.getElementById('prompt').dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true}));`);
  await until(() => js(`document.getElementById('followup-text').textContent === '说明测试结果'`), 'pending followup');
  await js(`document.getElementById('prompt').value='运行中保留的草稿';document.getElementById('new-session').click();`);
  await until(async () => (await rpc('snapshot')).sessionId !== runningId, 'switch away during approval');
  await until(() => js(`document.getElementById('prompt').value === '' && !document.getElementById('approve-action')?.offsetWidth`), 'independent draft and approval');
  await js(`document.getElementById('prompt').value='另一条会话';document.getElementById('composer').requestSubmit();`);
  await until(() => js(`document.querySelector('.timeline').textContent.includes('独立会话已完成')`), 'second chat runs independently');
  assert((await rpc('snapshot')).activity.some(t => t.id === runningId && t.approval));
  await js(`document.querySelector('[data-session="${runningId}"]').click()`);
  await until(() => js(`document.getElementById('prompt').value === '运行中保留的草稿' && document.getElementById('approval').offsetWidth > 0`), 'return to waiting chat');
  await capture('02-approval');
  await js(`document.getElementById('approval-choice').value='allow_turn';document.getElementById('approval-choice').dispatchEvent(new Event('change'));document.getElementById('approve-action').click();`);
  await until(async () => (await rpc('snapshot')).approval?.kind === 'command', 'command approval');
  await until(() => js(`document.querySelector('.approval-header strong')?.textContent==='确认执行命令'`), 'command UI');
  await js(`document.getElementById('approve-action').click();`);
  await until(async () => !(await rpc('snapshot')).busy, 'turn completed');
  const result = await rpc('snapshot');
  assert(result.entries.some(e => e.toolName === 'run_command' && e.status === 'success' && e.body.includes('Ran 2 tests')));
  assert.equal(result.entries.filter(e => e.kind === 'user').length, 2);
  assert(result.entries.some(e => e.kind === 'assistant' && e.body.includes('已收到补充要求')));
  assert.match(fs.readFileSync(path.join(out, 'workspace', 'checkout.py'), 'utf8'), /subtotal >= 99/);
  await js(`document.getElementById('changes-button').click();document.querySelectorAll('.tool-card').forEach(d=>{if(d.textContent.includes('run_command'))d.open=true;});`);
  await until(() => js(`!!document.querySelector('[data-diff="checkout.py"]')`), 'Git change');
  await js(`document.querySelector('[data-diff="checkout.py"]').click();`);
  await until(() => js(`document.getElementById('diff-content').textContent.includes('subtotal >= 99')`), 'diff preview');
  await capture('03-completed');
  await js(`document.querySelector('.diff-add [data-line]').click()`);
  assert.match(await js(`document.getElementById('prompt').value`), /checkout\.py:2 .*subtotal >= 99/);
  const id = result.sessionId;
  await js(`document.getElementById('new-session').click();`);
  await until(async () => (await rpc('snapshot')).sessionId !== id, 'new session');
  await js(`document.querySelector('[data-session="${id}"]').click();`);
  await until(async () => (await rpc('snapshot')).sessionId === id, 'restored session');
  assert((await rpc('snapshot')).entries.some(e => e.kind === 'assistant' && e.body.includes('2 项测试')));
  // Drive the real picker button and bridge, substituting only the native OS dialog response.
  const { dialog } = require('electron');
  const originalPicker = dialog.showOpenDialog;
  const originalWorkspace = result.workspace;
  const otherWorkspace = path.join(out, 'second-workspace');
  fs.mkdirSync(otherWorkspace, { recursive: true });
  try {
    dialog.showOpenDialog = async () => ({ canceled: false, filePaths: [path.join(originalWorkspace, 'checkout.py')] });
    await js("document.getElementById('attach-files').click()");
    await until(() => js("document.getElementById('prompt').value.includes('checkout.py')"), 'composer project file reference');
    for (const folder of [null, originalWorkspace, otherWorkspace]) {
      let pickerOptions;
      dialog.showOpenDialog = async (_owner, options) => {
        pickerOptions = options;
        return { canceled: !folder, filePaths: folder ? [folder] : [] };
      };
      await js("document.getElementById('choose-project').click()");
      await until(() => pickerOptions, 'folder picker opened');
      assert.deepEqual(pickerOptions.properties, ['openDirectory']);
      assert.equal(pickerOptions.defaultPath, originalWorkspace);
      if (folder === otherWorkspace) {
        await until(async () => (await js("document.getElementById('workspace-name').title")) === folder, 'switched directory');
        const switched = await rpc('snapshot');
        assert.equal(switched.workspace, folder);
        assert.notEqual(switched.sessionId, id);
        assert.equal(switched.entries.length, 0);
      } else {
        assert.equal((await rpc('snapshot')).sessionId, id);
      }
    }
  } finally {
    dialog.showOpenDialog = originalPicker;
  }
  const projectButton = (folder, scope = '#projects') =>
    `[...document.querySelectorAll('${scope} [data-select-project]')].find(b => b.dataset.selectProject === ${JSON.stringify(folder)})`;
  async function checkWorkspace(folder) {
    const expectedHeading = `我们应该在 ${path.basename(folder)} 上做什么？`;
    await until(() => js(`document.getElementById('welcome-title').textContent === ${JSON.stringify(expectedHeading)} &&
      document.getElementById('welcome-path').textContent === ${JSON.stringify(folder)} &&
      document.querySelector('.project-link[aria-current="location"]')?.dataset.selectProject === ${JSON.stringify(folder)} &&
      !document.getElementById('welcome').hidden`), 'visible project home: ' + folder);
    assert.equal((await rpc('snapshot')).workspace, folder);
  }
  await checkWorkspace(otherWorkspace);
  await js(`${projectButton(originalWorkspace)}.click()`);
  await checkWorkspace(originalWorkspace);
  await js("document.getElementById('welcome-project').click()");
  await js(`${projectButton(otherWorkspace, '#rail-menu')}.click()`);
  await checkWorkspace(otherWorkspace);
  fs.writeFileSync(path.join(otherWorkspace, 'workspace-probe.txt'), 'second-workspace-marker');
  await js("document.getElementById('prompt').value='核对当前工作目录';document.getElementById('composer').requestSubmit()");
  await until(async () => {
    const s = await rpc('snapshot');
    return !s.busy && s.entries.some(e => e.toolName === 'read_file' && e.body.includes('second-workspace-marker'));
  }, 'relative file read uses selected workspace');
  const rowMenu = `document.querySelector('[data-chat-menu="${id}"]')`;
  await js(`const folder = [...document.querySelectorAll('[data-folder]')].find(b=>b.dataset.folder===${JSON.stringify(originalWorkspace)}); folder.click()`);
  assert.equal(await js(`Boolean(${rowMenu})`), false);
  assert.equal((await rpc('snapshot')).workspace, otherWorkspace);
  await js("document.getElementById('search-button').click(); document.getElementById('session-search').value='包邮'; document.getElementById('session-search').dispatchEvent(new Event('input'))");
  await js(`document.querySelector('#search-results [data-session="${id}"]').click()`);
  await until(async () => (await rpc('snapshot')).sessionId === id, 'cross-project search opens chat');
  await js(`${rowMenu}.click(); document.querySelector('[data-pin="${id}"]').click()`);
  assert(await js(`Boolean(document.querySelector('#pinned-chats [data-session="${id}"]'))`));
  await js(`${rowMenu}.click(); document.querySelector('[data-rename="${id}"]').click(); document.getElementById('rename-value').value='审查包邮'; document.querySelector('#rename-chat form').requestSubmit()`);
  assert.equal(await js("document.getElementById('session-title').textContent"), '审查包邮');
  await js("document.getElementById('view-button').click(); document.querySelector('[data-view=recent]').click()");
  assert.equal(await js("document.getElementById('view-label').textContent"), '最近聊天');
  await js("document.getElementById('view-button').click(); document.querySelector('[data-view=projects]').click(); document.getElementById('sidebar-toggle').click()");
  assert(await js("document.querySelector('.sidebar').offsetWidth === 0"));
  await js("document.getElementById('sidebar-toggle').click()");
  await capture('04-sidebar');
  const deleteButton = `document.querySelector('[data-delete-session="${id}"]')`;
  await js(`${rowMenu}.click()`);
  await until(() => js(`Boolean(${deleteButton})`), 'visible delete action');
  await js(`${deleteButton}.click(); document.getElementById('cancel-delete').click()`);
  assert.equal((await rpc('snapshot')).sessionId, id);
  await js(`${rowMenu}.click(); ${deleteButton}.click(); document.getElementById('confirm-delete').click()`);
  await until(async () => (await rpc('snapshot')).sessionId !== id, 'deleted current session');
  await until(() => js(`!document.getElementById('delete-session-dialog').open && !${rowMenu}`), 'sidebar refreshed after deletion');
  assert(!(await rpc('snapshot')).sessions.some(s => s.session_id === id));
  require('electron').app.emit('second-instance', {}, [], root, { workspace: otherWorkspace });
  await checkWorkspace(otherWorkspace);
  assert.equal(errors.length, 0, errors.join('\n'));
  console.log(JSON.stringify({ ok: true, checks: ['boot', 'real file approval before write', 'background approval and parallel chat', 'per-chat drafts', 'in-turn followup',
    'command approval', 'real unittest success', 'Git diff with line reference', 'session save and restore',
    'folder-name and heading project selection', 'backend cwd verified by relative file read',
    'workspace picker', 'cancel and confirm session deletion', 'renderer without errors'], screenshots: out }));
  await finishClose();
};
