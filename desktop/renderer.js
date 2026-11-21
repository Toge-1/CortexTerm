/* Renderer has no filesystem, shell, process, or direct network privileges. */
const $ = id => document.getElementById(id);
const icons = {
  plus: '<path d="M12 5v14M5 12h14"/>',
  folder: '<path d="M3 7h7l2 2h9v10H3z"/><path d="M3 7V5h7l2 2h8v2"/>',
  folderPlus: '<path d="M3 7V5h7l2 2h9v12H3zM12 10v6M9 13h6"/>',
  search: '<circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 4 4"/>',
  settings: '<path d="m9 3-1 3-3 1 1 3-2 2 2 2-1 3 3 1 1 3 3-1 3 1 1-3 3-1-1-3 2-2-2-2 1-3-3-1-1-3-3 1z"/><circle cx="12" cy="12" r="3"/>',
  shield: '<path d="m12 3 8 3v6c0 5-8 9-8 9s-8-4-8-9V6zM8 12l3 3 5-6"/>',
  panel: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M15 4v16"/>',
  terminal: '<rect x="3" y="4" width="18" height="16" rx="3"/><path d="m7 9 3 3-3 3M13 15h4"/>',
  compass: '<circle cx="12" cy="12" r="9"/><path d="m16 8-2 6-6 2 2-6z"/>',
  check: '<circle cx="12" cy="12" r="9"/><path d="m7 12 3 3 7-7"/>',
  diff: '<path d="M8 3v12M5 6l3-3 3 3M16 21V9M13 18l3 3 3-3M5 19h6M13 5h6"/>',
  spark: '<path d="m12 3 2.5 6.5L21 12l-6.5 2.5L12 21l-2.5-6.5L3 12l6.5-2.5z"/>',
  arrowUp: '<path d="M12 19V5m-6 6 6-6 6 6"/>',
  refresh: '<path d="M20 10a8 8 0 1 0-2 8M20 4v6h-6"/>',
  close: '<path d="m6 6 12 12M18 6 6 18"/>',
  chevron: '<path d="m9 6 6 6-6 6"/>',
};
function icon(name) { return `<svg viewBox="0 0 24 24" aria-hidden="true">${icons[name] || icons.terminal}</svg>`; }
document.querySelectorAll('[data-icon]').forEach(el => { el.outerHTML = icon(el.dataset.icon); });
const escapeHTML = value => String(value ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
const basename = value => String(value || '').replaceAll('\\', '/').split('/').filter(Boolean).pop() || '项目';
const normalize = value => String(value || '').replaceAll('\\', '/').toLowerCase();
let state = null, projects = [], selectedDiff = '', selectedApproval = '', toastTimer, sending = false, lastBusy = false;
let sessionKey = '', sidebarKey = '', approvalKey = '';
const nodeCache = new Map();
function toast(text) { $('toast').textContent = String(text).replace(/^Error invoking remote method '[^']+': Error: /, ''); $('toast').hidden = false; clearTimeout(toastTimer); toastTimer = setTimeout(() => { $('toast').hidden = true; }, 5500); }
async function call(method, params = {}) { return window.cortex.call(method, params); }
function showError(error) { toast(error.message || error); }
function markdown(text) { return DOMPurify.sanitize(marked.parse(String(text)), { FORBID_TAGS: ['img', 'iframe', 'form', 'input', 'button', 'style'], FORBID_ATTR: ['style'] }); }
function diffHTML(text) {
  return String(text).split('\n').map(line => `<span class="diff-line ${line.startsWith('+') && !line.startsWith('+++') ? 'diff-add' : line.startsWith('-') && !line.startsWith('---') ? 'diff-remove' : line.startsWith('@@') ? 'diff-hunk' : ''}">${escapeHTML(line) || ' '}</span>`).join('');
}
function renderProjects() {
  const paths = projects.filter(p => normalize(p) !== normalize(state?.workspace));
  $('recent-label').hidden = paths.length === 0;
  $('projects').innerHTML = paths.map(p => `<button class="project ${normalize(p) === normalize(state?.workspace) ? 'active' : ''}" data-workspace="${escapeHTML(p)}" title="${escapeHTML(p)}">${icon('folder')}<span>${escapeHTML(basename(p))}</span></button>`).join('');
}
function renderSessions() {
  if (!state) return;
  const query = $('session-search').value.trim().toLowerCase();
  const sessions = state.sessions.filter(s => normalize(s.workspace) === normalize(state.workspace))
    .sort((a, b) => b.updated_at - a.updated_at);
  $('session-count').textContent = sessions.length || '';
  const filtered = sessions.filter(s => (s.first_message + s.last_message).toLowerCase().includes(query));
  $('sessions').innerHTML = filtered.map(s => {
    const id = escapeHTML(s.session_id);
    const title = escapeHTML(s.first_message || '未命名会话');
    const current = s.session_id === state.sessionId;
    const running = current && state.busy;
    const date = new Date(s.updated_at * 1000).toLocaleDateString('zh-CN', { month: 'short', day: 'numeric' });
    return `<div class="session-row ${current ? 'active' : ''}">
      <button class="session" data-session="${id}" title="${title}">
        <strong>${title}</strong><small>${date} · ${s.message_count} 条消息</small>
      </button>
      <button class="session-delete" data-delete-session="${id}" aria-label="删除会话：${title}"
        title="${running ? '任务完成或停止后可删除' : '删除会话'}" ${running ? 'disabled' : ''}>删除</button>
    </div>`;
  }).join('') || `<div class="sidebar-empty">${query ? '没有匹配的会话' : '你的任务与对话会保存在这里'}</div>`;
}

function confirmDeleteSession(id) {
  const session = state.sessions.find(item => item.session_id === id);
  if (!session) return;
  const dialog = $('delete-session-dialog');
  dialog.dataset.sessionId = id;
  $('delete-session-title').textContent = session.first_message || '未命名会话';
  $('delete-error').hidden = true;
  dialog.showModal();
  $('cancel-delete').focus();
}

$('cancel-delete').onclick = () => $('delete-session-dialog').close();
$('confirm-delete').onclick = async () => {
  const dialog = $('delete-session-dialog');
  const id = dialog.dataset.sessionId;
  $('confirm-delete').disabled = $('cancel-delete').disabled = true;
  try {
    await call('delete_session', { session_id: id });
    dialog.close();
    toast('会话已删除');
  } catch (error) {
    $('delete-error').textContent = error.message.replace(/^Error invoking remote method '[^']+': Error: /, '');
    $('delete-error').hidden = false;
  } finally {
    $('confirm-delete').disabled = $('cancel-delete').disabled = false;
  }
};
$('delete-session-dialog').oncancel = event => {
  if ($('confirm-delete').disabled) event.preventDefault();
};
function toolSummary(entry) {
  const input = entry.input || {};
  return input.command || input.path || input.query || input.pattern || '';
}
function renderTimeline() {
  const box = $('messages');
  const follow = box.scrollHeight - box.scrollTop - box.clientHeight < 90;
  const changedSession = sessionKey !== state.sessionId;
  if (changedSession) { $('timeline').replaceChildren(); nodeCache.clear(); sessionKey = state.sessionId; }
  $('welcome').hidden = !!state.entries.length;
  for (const entry of state.entries) {
    const signature = JSON.stringify(entry);
    let item = nodeCache.get(entry.id);
    if (item?.signature === signature) continue;
    const node = item?.node || document.createElement('article');
    const wasOpen = node.querySelector('details')?.open;
    node.className = 'message'; node.dataset.entry = entry.id;
    if (entry.kind === 'user') { node.className += ' message-user'; node.textContent = entry.body; }
    else if (entry.kind === 'assistant') node.innerHTML = `<div class="assistant-label">${icon('spark')} CortexTerm</div><div class="markdown">${markdown(entry.body)}</div>`;
    else if (entry.kind === 'tool') {
      const status = entry.status || 'running';
      node.innerHTML = `<details class="tool-card" ${wasOpen ? 'open' : ''}><summary>${icon(status === 'running' ? 'terminal' : status === 'error' ? 'close' : 'check')}<span class="tool-name">${escapeHTML(entry.toolName)}</span><span class="tool-detail">${escapeHTML(toolSummary(entry))}</span><span class="tool-state ${escapeHTML(status)}">${{ running: '执行中', success: '已完成', error: '未成功' }[status] || status}</span></summary>${entry.input ? `<pre class="tool-input">${escapeHTML(JSON.stringify(entry.input, null, 2).slice(0, 30000))}</pre>` : ''}<pre>${escapeHTML((entry.body || '等待工具返回结果…').slice(0, 120000))}${entry.body?.length > 120000 ? '\n…界面已截取，完整输出保存在会话中。' : ''}</pre></details>`;
    } else { node.className += ` progress-message ${entry.status === 'error' ? 'error' : ''}`; node.textContent = entry.body; }
    if (!item) $('timeline').append(node);
    nodeCache.set(entry.id, { node, signature });
  }
  if (follow || changedSession) requestAnimationFrame(() => { box.scrollTop = box.scrollHeight; });
}
function choiceLabel(choice, kind) {
  const target = kind === 'edit' ? '此文件' : kind === 'command' ? '此命令' : '此路径';
  // The existing core's allow_once / deny_once are session grants, so show the actual scope.
  const labels = { allow_once: `本会话允许${target}`, deny_once: `本会话拒绝${target}`, allow_turn: '本轮允许修改此文件',
    allow_all_turn: '本轮允许全部文件修改', allow_always: `始终允许${target}`, deny_always: `始终拒绝${target}`,
    deny_with_feedback: '拒绝并给出修改意见' };
  return labels[choice.decision] || choice.label;
}
function renderApproval() {
  const a = state.approval;
  $('approval').hidden = !a;
  if (!a) { approvalKey = ''; return; }
  if (approvalKey === a.id) return;
  approvalKey = a.id;
  selectedApproval = a.choices[0]?.decision;
  const title = a.kind === 'edit' ? '审阅文件修改' : a.kind === 'command' ? '确认执行命令' : '确认访问路径';
  $('approval').innerHTML = `<div class="approval-header">${icon('shield')}<strong>${title}</strong><small>等待你的决定 · 尚未执行</small></div><div class="approval-body"><p class="approval-summary">${escapeHTML(a.scope || a.summary)}</p><div class="approval-preview">${a.kind === 'edit' ? diffHTML(a.details.join('\n')) : escapeHTML(a.details.join('\n'))}</div><div class="approval-actions"><select id="approval-choice" aria-label="授权范围">${a.choices.map(c => `<option value="${escapeHTML(c.decision)}">${escapeHTML(choiceLabel(c, a.kind))}</option>`).join('')}</select><button id="approve-action" class="primary-button">确认选择</button><button id="reject-action" class="secondary-button">本会话拒绝</button>${a.kind === 'edit' ? '<button id="feedback-toggle" class="secondary-button">拒绝并说明</button>' : ''}</div><textarea id="approval-feedback" class="feedback" placeholder="说明你希望如何修改，反馈将交回模型…" hidden></textarea></div>`;
  $('approval-choice').addEventListener('change', e => { selectedApproval = e.target.value; $('approval-feedback').hidden = selectedApproval !== 'deny_with_feedback'; });
  $('approve-action').onclick = () => approve(selectedApproval);
  $('reject-action').onclick = () => approve('deny_once');
  if ($('feedback-toggle')) $('feedback-toggle').onclick = () => { selectedApproval = 'deny_with_feedback'; $('approval-choice').value = selectedApproval; $('approval-feedback').hidden = false; $('approval-feedback').focus(); };
}
async function approve(decision) {
  const id = state.approval?.id;
  if (!id) return;
  if (decision === 'deny_with_feedback' && !$('approval-feedback').value.trim()) return toast('请先填写修改意见，再确认选择。');
  $('approve-action').disabled = true; $('reject-action').disabled = true;
  try { await call('approve', { request_id: id, decision, feedback: $('approval-feedback').value }); }
  catch (error) { showError(error); if ($('approve-action')) $('approve-action').disabled = false; if ($('reject-action')) $('reject-action').disabled = false; }
}
function updateComposer() {
  $('send').hidden = !!state?.busy;
  $('stop').hidden = !state?.busy;
  $('stop').disabled = !!state?.stopping;
  $('send').disabled = !state?.configured || state.busy || sending || !$('prompt').value.trim();
  $('new-session').disabled = !!state?.busy;
  $('choose-project').disabled = !!state?.busy;
  $('activity').classList.toggle('busy', !!state?.busy);
}
function render(next) {
  state = next;
  $('workspace-name').textContent = basename(state.workspace);
  $('workspace-name').title = state.workspace;
  $('session-title').textContent = state.title;
  $('current-workspace').textContent = state.workspace;
  $('current-workspace').title = state.workspace;
  $('model-name').textContent = state.model;
  $('activity-text').textContent = state.status;
  $('save-status').textContent = state.savedAt ? '已保存到本机' : '';
  $('global-error').hidden = !state.configError;
  $('global-error').textContent = state.configError ? `模型尚未就绪：${state.configError} 请在“设置与连接”中编辑并重新加载配置。` : '';
  const key = JSON.stringify([state.workspace, state.sessionId, state.busy, state.sessions]);
  if (key !== sidebarKey) { sidebarKey = key; renderProjects(); renderSessions(); }
  renderTimeline(); renderApproval(); updateComposer();
  if (lastBusy && !state.busy) refreshChanges();
  lastBusy = state.busy;
}
async function openWorkspace(workspace, session_id = null) {
  if (state?.busy) return toast('当前任务仍在运行，请先停止或等待完成。');
  $('activity-text').textContent = '正在打开项目…';
  try {
    render(await call('open_workspace', { workspace, session_id }));
    projects = await window.cortex.native('projects'); renderProjects();
    await refreshChanges(); $('prompt').focus();
  } catch (error) { showError(error); $('activity-text').textContent = state?.status || '就绪'; }
}
async function chooseProject() {
  if (state?.busy) return;
  const folder = await window.cortex.native('choose-project');
  if (folder && normalize(folder) !== normalize(state?.workspace)) await openWorkspace(folder);
}
async function refreshChanges() {
  if (!state?.workspace) return;
  try {
    const result = await call('changes');
    $('branch').textContent = result.branch ? `⑂ ${result.branch}` : '';
    $('change-count').textContent = result.files.length;
    $('changes-subtitle').textContent = result.isRepository ? `${result.files.length} 个文件 · ${result.branch}` : '当前文件夹不是 Git 仓库';
    $('changed-files').innerHTML = result.files.map(file => `<button class="changed-file ${file.path === selectedDiff ? 'active' : ''}" data-diff="${escapeHTML(file.path)}" title="${escapeHTML(file.path)}"><span>${escapeHTML(file.status)}</span><span>${escapeHTML(file.path)}</span></button>`).join('') || '<div class="panel-empty">没有未提交的文件变更</div>';
    if (selectedDiff && result.files.some(f => f.path === selectedDiff)) await showDiff(selectedDiff);
    else { selectedDiff = ''; $('diff-title').textContent = ''; $('diff-content').innerHTML = '<div class="panel-empty">选择文件查看差异</div>'; }
  } catch (error) { showError(error); }
}
async function showDiff(path) {
  try {
    const result = await call('diff', { path }); selectedDiff = path;
    $('diff-title').textContent = result.path;
    $('diff-content').innerHTML = diffHTML(result.content || '这个文件没有可展示的文本差异。') + (result.truncated ? '<p class="panel-empty">内容较长，已截取前 180000 字符。</p>' : '');
    document.querySelectorAll('[data-diff]').forEach(b => b.classList.toggle('active', b.dataset.diff === path));
  } catch (error) { showError(error); }
}
function settings() {
  if (!state) return;
  const row = (label, value) => `<div class="settings-row"><span>${escapeHTML(label)}</span><span>${escapeHTML(value)}</span></div>`;
  $('settings-content').innerHTML = `<section class="settings-section"><h3>模型连接</h3>${row('当前模型', state.model)}${row('服务地址', state.baseUrl || '未配置')}${row('认证状态', state.configured ? '已读取本地配置' : '需要配置')}<p class="settings-description">沿用终端版的配置与环境变量。API 密钥由 Python 执行核心读取，不传入页面。编辑配置后，点击重新加载。</p></section><section class="settings-section"><h3>项目与执行</h3>${row('当前目录', state.workspace)}${row('可用工具', `${state.toolCount} 个`)}<p class="settings-description">模型请求和工具执行在后台进行。停止会阻止后续步骤；已在运行的请求或工具返回后，本轮结束。已完成的文件修改不会自动撤销。</p></section><section class="settings-section"><h3>Skills · ${state.skills.length}</h3>${state.skills.map(s => `<span class="settings-tag" title="${escapeHTML(s.description)}">${escapeHTML(s.name)}</span>`).join('') || '<p class="settings-description">当前项目没有加载 Skills。</p>'}</section><section class="settings-section"><h3>MCP · ${state.mcp.length}</h3>${state.mcp.map(s => row(s.name || 'MCP Server', `${s.status || '未知'}${s.toolCount != null ? ` · ${s.toolCount} 个工具` : ''}`)).join('') || '<p class="settings-description">未配置 MCP 服务器。</p>'}</section><section class="settings-section"><h3>会话与记忆</h3><p class="settings-description">会话与终端版共用本地 JSON 文件和独占锁。历史与经验仍由现有 SQLite 记忆模块保存；模型通过 memory_search / memory_read 按需检索。</p></section>`;
  $('reload-settings').disabled = state.busy;
  if (!$('settings').open) $('settings').showModal();
}

$('composer').addEventListener('submit', async event => {
  event.preventDefault();
  if (!state?.configured || state.busy || sending) return;
  const text = $('prompt').value.trim(); if (!text) return;
  sending = true; $('prompt').value = ''; $('prompt').style.height = ''; updateComposer();
  try { await call('send', { text }); }
  catch (error) { if (!$('prompt').value) $('prompt').value = text; showError(error); }
  finally { sending = false; updateComposer(); }
});
$('prompt').addEventListener('input', () => { $('prompt').style.height = 'auto'; $('prompt').style.height = Math.min($('prompt').scrollHeight, 160) + 'px'; updateComposer(); });
$('prompt').addEventListener('keydown', event => { if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) { event.preventDefault(); if (!state?.busy) $('composer').requestSubmit(); } });
$('stop').onclick = () => call('cancel').catch(showError);
$('new-session').onclick = () => state && openWorkspace(state.workspace);
$('choose-project').onclick = () => chooseProject().catch(showError);
$('workspace-name').onclick = () => window.cortex.native('open-project').catch(showError);
$('session-search').oninput = renderSessions;
$('projects').onclick = e => { const b = e.target.closest('[data-workspace]'); if (b) openWorkspace(b.dataset.workspace); };
$('sessions').onclick = event => {
  const remove = event.target.closest('[data-delete-session]');
  if (remove) return confirmDeleteSession(remove.dataset.deleteSession);
  const open = event.target.closest('[data-session]');
  if (open) openWorkspace(state.workspace, open.dataset.session);
};
document.querySelectorAll('[data-prompt]').forEach(b => b.onclick = () => { $('prompt').value = b.dataset.prompt; $('prompt').dispatchEvent(new Event('input')); $('prompt').focus(); });
document.querySelectorAll('[data-window]').forEach(b => b.onclick = () => window.cortex.native(b.dataset.window));
$('changes-button').onclick = () => { $('changes-panel').hidden = !$('changes-panel').hidden; if (!$('changes-panel').hidden) refreshChanges(); };
$('close-changes').onclick = () => { $('changes-panel').hidden = true; };
$('refresh-changes').onclick = refreshChanges;
$('changed-files').onclick = e => { const b = e.target.closest('[data-diff]'); if (b) showDiff(b.dataset.diff); };
$('settings-button').onclick = settings;
$('close-settings').onclick = () => $('settings').close();
$('edit-settings').onclick = () => window.cortex.native('settings-file').catch(showError);
$('reload-settings').onclick = async () => {
  $('reload-settings').disabled = true;
  try { render(await call('refresh_config')); settings(); toast('配置已重新加载'); }
  catch (error) { showError(error); } finally { $('reload-settings').disabled = !!state?.busy; }
};
document.addEventListener('click', event => { const a = event.target.closest('a[href]'); if (a) { event.preventDefault(); window.cortex.native('external-link', a.href).catch(showError); } });
document.addEventListener('keydown', event => {
  if ($('delete-session-dialog').open) return;
  if (!event.ctrlKey && !event.metaKey) return;
  if (event.key.toLowerCase() === 'n') { event.preventDefault(); if (!state?.busy) $('new-session').click(); }
  if (event.key.toLowerCase() === 'o') { event.preventDefault(); if (!state?.busy) $('choose-project').click(); }
  if (event.key === ',') { event.preventDefault(); settings(); }
});
window.cortex.subscribe(message => {
  if (message.event === 'state') render(message.data);
  if (message.event === 'fatal') { $('global-error').hidden = false; $('global-error').textContent = message.data; $('send').disabled = true; }
});
Promise.all([call('snapshot'), window.cortex.native('projects')]).then(([snapshot, recent]) => { projects = recent; render(snapshot); refreshChanges(); $('prompt').focus(); }).catch(showError);
