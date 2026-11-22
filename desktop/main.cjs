const { app, BrowserWindow, ipcMain, dialog, shell, protocol, net, Menu } = require('electron');
const { spawn } = require('node:child_process');
const { pathToFileURL } = require('node:url');
const path = require('node:path');
const fs = require('node:fs');
const readline = require('node:readline');

protocol.registerSchemesAsPrivileged([{ scheme: 'cortex', privileges: { standard: true, secure: true, supportFetchAPI: true } }]);
const root = path.resolve(__dirname, '..');
const smoke = process.argv.includes('--smoke');
let win, backend, latest, closing = false, reallyClose = false, serial = 0;
let launchWorkspace = null, workspacePickerReady = false;
function forwardLaunchWorkspace() {
  if (!workspacePickerReady || !launchWorkspace || !win || win.isDestroyed()) return;
  win.webContents.send('desktop:event', { event: 'open_project', data: launchWorkspace });
  launchWorkspace = null;
}
const pending = new Map();
const methods = new Set(['snapshot', 'open_workspace', 'delete_session', 'send', 'approve', 'cancel', 'withdraw_followups', 'refresh_config', 'changes', 'diff']);

function rpc(method, params = {}) {
  return new Promise((resolve, reject) => {
    if (!backend || backend.exitCode !== null || backend.killed) return reject(new Error('执行核心未启动，请重新打开应用。'));
    const id = ++serial;
    const timer = setTimeout(() => { pending.delete(id); reject(new Error('操作等待超时，请检查执行核心。')); }, 120000);
    pending.set(id, { resolve, reject, timer });
    backend.stdin.write(JSON.stringify({ id, method, params }) + '\n');
  });
}

function readProjects() {
  try { return JSON.parse(fs.readFileSync(path.join(app.getPath('userData'), 'projects.json'), 'utf8')); }
  catch { return []; }
}
function rememberProject(workspace) {
  if (!workspace || smoke) return;
  const projects = [workspace, ...readProjects().filter(p => p !== workspace)].slice(0, 16);
  fs.mkdirSync(app.getPath('userData'), { recursive: true });
  fs.writeFileSync(path.join(app.getPath('userData'), 'projects.json'), JSON.stringify(projects));
}
function deliver(message) {
  if (message.id && pending.has(message.id)) {
    const p = pending.get(message.id); pending.delete(message.id); clearTimeout(p.timer);
    message.error ? p.reject(new Error(message.error)) : p.resolve(message.result);
  } else if (message.event) {
    if (message.event === 'state') {
      const previous = latest?.workspace;
      latest = message.data;
      if (latest.workspace !== previous) rememberProject(latest.workspace);
      if (closing && !latest.anyBusy) finishClose();
    }
    if (win && !win.isDestroyed()) win.webContents.send('desktop:event', message);
  }
}
function startBackend() {
  const python = process.env.CORTEXTERM_PYTHON || (process.platform === 'win32' ? 'python' : 'python3');
  const workspace = process.env.CORTEXTERM_WORKSPACE || readProjects()[0] || root;
  const args = smoke ? ['-u', path.join(__dirname, 'smoke_backend.py')] : ['-u', '-m', 'cortexterm.desktop', '--workspace', workspace];
  backend = spawn(python, args, { cwd: root, windowsHide: true, stdio: ['pipe', 'pipe', 'pipe'],
    env: { ...process.env, PYTHONUTF8: '1', PYTHONPATH: [root, process.env.PYTHONPATH].filter(Boolean).join(path.delimiter) } });
  readline.createInterface({ input: backend.stdout, crlfDelay: Infinity }).on('line', line => {
    try { deliver(JSON.parse(line)); } catch { /* Non-protocol diagnostics are never executed. */ }
  });
  backend.stderr.on('data', data => { if (smoke) process.stderr.write(data); });
  backend.on('error', error => deliver({ event: 'fatal', data: `无法启动 Python：${error.message}` }));
  backend.on('exit', () => {
    for (const p of pending.values()) { clearTimeout(p.timer); p.reject(new Error('执行核心已退出。')); }
    pending.clear();
    if (!reallyClose) deliver({ event: 'fatal', data: '执行核心已退出。请重新打开应用；已保存的会话仍可恢复。' });
  });
  backend.stdin.on('error', () => {});
}

async function finishClose() {
  if (reallyClose) return;
  reallyClose = true;
  try { await rpc('shutdown'); } catch { backend?.kill(); }
  if (win && !win.isDestroyed()) win.destroy();
  app.quit();
}

function validateSender(event) {
  if (event.sender !== win.webContents || !event.senderFrame?.url.startsWith('cortex://app/')) throw new Error('Unsupported sender');
}

app.setName('CortexTerm');
app.setAppUserModelId('com.cortexterm.desktop');
if (smoke) app.setPath('userData', path.join(__dirname, '.smoke', 'electron-profile'));
if (!smoke && !app.requestSingleInstanceLock({ workspace: process.env.CORTEXTERM_WORKSPACE || null })) app.quit();
else app.whenReady().then(async () => {
  const assets = { '/index.html': 'index.html', '/app.css': 'app.css', '/renderer.js': 'renderer.js',
    '/sidebar.js': 'sidebar.js',
    '/marked.js': 'node_modules/marked/lib/marked.umd.js', '/purify.js': 'node_modules/dompurify/dist/purify.min.js' };
  protocol.handle('cortex', request => {
    const url = new URL(request.url);
    if (url.host !== 'app' || !assets[url.pathname]) return new Response('Not found', { status: 404 });
    return net.fetch(pathToFileURL(path.join(__dirname, assets[url.pathname])).toString());
  });
  Menu.setApplicationMenu(null);
  win = new BrowserWindow({ width: 1440, height: 940, minWidth: 960, minHeight: 650,
    title: 'CortexTerm', icon: path.join(__dirname, 'icon.ico'), backgroundColor: '#fbfaf8', frame: false, show: !smoke,
    webPreferences: { preload: path.join(__dirname, 'preload.cjs'), contextIsolation: true, nodeIntegration: false,
      sandbox: true, backgroundThrottling: !smoke } });
  win.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
  win.webContents.on('will-navigate', event => event.preventDefault());
  win.webContents.session.setPermissionRequestHandler((_wc, _permission, callback) => callback(false));
  ipcMain.handle('desktop:rpc', async (event, method, params) => {
    validateSender(event);
    if (!methods.has(method)) throw new Error('不支持的操作。');
    return rpc(method, params);
  });
  ipcMain.handle('desktop:native', async (event, action, value) => {
    validateSender(event);
    if (action === 'workspace-picker-ready') {
      workspacePickerReady = true;
      forwardLaunchWorkspace();
      return;
    }
    if (action === 'projects') return readProjects();
    if (action === 'choose-files') {
      const workspace = latest?.workspace;
      if (!workspace || value !== latest.sessionId) throw new Error('请先选择会话。');
      const picked = await dialog.showOpenDialog(win, {
        title: '引用项目文件', defaultPath: workspace, properties: ['openFile', 'multiSelections'],
      });
      if (picked.canceled) return [];
      const paths = picked.filePaths.map(file => path.relative(workspace, file));
      if (paths.some(file => file === '..' || file.startsWith('..' + path.sep) || path.isAbsolute(file))) {
        throw new Error('请选择当前工作目录内的文件。');
      }
      return paths.map(file => file.split(path.sep).join('/'));
    }
    if (action === 'choose-project') {
      const result = await dialog.showOpenDialog(win, {
        title: '选择工作目录', buttonLabel: '选择此目录',
        defaultPath: latest?.workspace, properties: ['openDirectory'],
      });
      return result.canceled ? null : result.filePaths[0];
    }
    if (action === 'settings-file') {
      const target = path.join(app.getPath('home'), '.cortexterm', 'settings.json');
      fs.mkdirSync(path.dirname(target), { recursive: true });
      if (!fs.existsSync(target)) fs.writeFileSync(target, '{}\n');
      return shell.openPath(target);
    }
    if (action === 'open-project') return latest?.workspace ? shell.openPath(latest.workspace) : null;
    if (action === 'external-link') {
      const url = new URL(value);
      if (!['http:', 'https:'].includes(url.protocol)) throw new Error('不支持这个链接。');
      return shell.openExternal(url.toString());
    }
    if (action === 'minimize') return win.minimize();
    if (action === 'maximize') return win.isMaximized() ? win.unmaximize() : win.maximize();
    if (action === 'close') return win.close();
    throw new Error('不支持的操作。');
  });
  win.on('close', async event => {
    if (reallyClose) return;
    event.preventDefault();
    if (latest?.anyBusy) {
      const result = await dialog.showMessageBox(win, { type: 'question', title: '任务仍在运行',
        message: '停止所有运行中的会话后关闭？', detail: '将保存各会话。正在执行的请求或工具返回后，窗口会自动关闭。',
        buttons: ['返回任务', '停止后关闭'], defaultId: 0, cancelId: 0 });
      if (result.response === 1) { closing = true; await rpc('cancel_all'); if (!latest.anyBusy) await finishClose(); }
    } else await finishClose();
  });
  startBackend();
  await win.loadURL('cortex://app/index.html');
  if (smoke) {
    try { await require('./smoke.cjs')({ win, rpc, finishClose, root: __dirname }); }
    catch (error) { console.error(error); process.exitCode = 1; await finishClose(); }
  }
});
app.on('second-instance', (_event, _args, _cwd, extra) => {
  if (win) { if (win.isMinimized()) win.restore(); win.focus(); }
  if (typeof extra?.workspace === 'string' && path.isAbsolute(extra.workspace)) {
    launchWorkspace = extra.workspace;
    forwardLaunchWorkspace();
  }
});
app.on('window-all-closed', () => app.quit());
app.on('will-quit', () => backend?.kill());
