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
  await js(`document.getElementById('prompt').value='运行中保留的草稿';document.getElementById('prompt').dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true}));`);
  assert.equal(await js(`document.getElementById('prompt').value`), '运行中保留的草稿');
  await capture('02-approval');
  await js(`document.getElementById('approval-choice').value='allow_turn';document.getElementById('approval-choice').dispatchEvent(new Event('change'));document.getElementById('approve-action').click();`);
  await until(async () => (await rpc('snapshot')).approval?.kind === 'command', 'command approval');
  await until(() => js(`document.querySelector('.approval-header strong')?.textContent==='确认执行命令'`), 'command UI');
  await js(`document.getElementById('approve-action').click();`);
  await until(async () => !(await rpc('snapshot')).busy, 'turn completed');
  const result = await rpc('snapshot');
  assert(result.entries.some(e => e.toolName === 'run_command' && e.status === 'success' && e.body.includes('Ran 2 tests')));
  assert.equal(result.entries.filter(e => e.kind === 'user').length, 1);
  assert.match(fs.readFileSync(path.join(out, 'workspace', 'checkout.py'), 'utf8'), /subtotal >= 99/);
  await js(`document.getElementById('changes-button').click();document.querySelectorAll('.tool-card').forEach(d=>{if(d.textContent.includes('run_command'))d.open=true;});`);
  await until(() => js(`!!document.querySelector('[data-diff="checkout.py"]')`), 'Git change');
  await js(`document.querySelector('[data-diff="checkout.py"]').click();`);
  await until(() => js(`document.getElementById('diff-content').textContent.includes('subtotal >= 99')`), 'diff preview');
  await capture('03-completed');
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
        await until(async () => (await js("document.getElementById('current-workspace').textContent")) === folder, 'switched directory');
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
  await rpc('open_workspace', { workspace: originalWorkspace, session_id: id });
  const deleteButton = `document.querySelector('[data-delete-session="${id}"]')`;
  await until(() => js(`Boolean(${deleteButton})`), 'visible delete action');
  await js(`${deleteButton}.click(); document.getElementById('cancel-delete').click()`);
  assert.equal((await rpc('snapshot')).sessionId, id);
  await js(`${deleteButton}.click(); document.getElementById('confirm-delete').click()`);
  await until(async () => (await rpc('snapshot')).sessionId !== id, 'deleted current session');
  await until(() => js(`!document.getElementById('delete-session-dialog').open && !${deleteButton}`), 'sidebar refreshed after deletion');
  assert(!(await rpc('snapshot')).sessions.some(s => s.session_id === id));
  assert.equal(errors.length, 0, errors.join('\n'));
  console.log(JSON.stringify({ ok: true, checks: ['boot', 'real file approval before write', 'busy draft preserved',
    'command approval', 'real unittest success', 'Git diff', 'session save and restore',
    'workspace picker', 'cancel and confirm session deletion', 'renderer without errors'], screenshots: out }));
  await finishClose();
};
