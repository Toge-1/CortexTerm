/* Renderer has no filesystem, shell, process, or direct network privileges. */
const $ = id => document.getElementById(id);
const icons = {
  plus: '<path d="M12 5v14M5 12h14"/>',
  chat: '<path d="M6 4h12a3 3 0 0 1 3 3v8a3 3 0 0 1-3 3H9l-5 3v-4a3 3 0 0 1-1-2V7a3 3 0 0 1 3-3z"/>',
  compose: '<path d="M12 5H6a2 2 0 0 0-2 2v11a2 2 0 0 0 2 2h11a2 2 0 0 0 2-2v-6M10 14l1-4 7-7 3 3-7 7z"/>',
  sidebar: '<rect x="3" y="4" width="18" height="16" rx="3"/><path d="M9 4v16"/>',
  skills: '<rect x="3" y="3" width="7" height="7" rx="1.6"/><rect x="14" y="3" width="7" height="7" rx="1.6"/><rect x="3" y="14" width="7" height="7" rx="1.6"/><rect x="14" y="14" width="7" height="7" rx="1.6"/>',
  down: '<path d="m7 10 5 5 5-5"/>',
  more: '<g fill="currentColor" stroke="none"><circle cx="5" cy="12" r="1.5"/><circle cx="12" cy="12" r="1.5"/><circle cx="19" cy="12" r="1.5"/></g>',
  pin: '<path d="m15 3 6 6-3 1-3 5-2-2-6 6 5-7-3-3 5-3z"/>',
  trash: '<path d="M4 6h16M9 6V4h6v2M6 6l1 14h10l1-14M10 10v6m4-6v6"/>',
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
  clip: '<path d="m8 13 7-7a3 3 0 0 1 4 4L9 20a5 5 0 0 1-7-7l11-11m-7 13 9-9"/>',
};
function icon(name) { return `<svg viewBox="0 0 24 24" aria-hidden="true">${icons[name] || icons.terminal}</svg>`; }
document.querySelectorAll('[data-icon]').forEach(el => { el.outerHTML = icon(el.dataset.icon); });
const escapeHTML = value => String(value ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
const basename = value => String(value || '').replaceAll('\\', '/').split('/').filter(Boolean).pop() || value || '项目';
function normalize(value) {
  const path = String(value || '').replaceAll('\\', '/');
  return /^[a-z]:\//i.test(path) || path.startsWith('//') ? path.toLowerCase() : path;
}
let state = null, projects = [], selectedDiff = '', selectedApproval = '', toastTimer, sending = false, lastBusy = false;
let sessionKey = '', sidebarKey = '', approvalKey = '';
let diffRequest = 0, changesRequest = 0;
let pendingNavigation = null;
const drafts = new Map();
const draftKey = s => s.entries.length ? s.sessionId : 'new:' + s.workspace;
const nodeCache = new Map();
function toast(text) { $('toast').textContent = String(text).replace(/^Error invoking remote method '[^']+': Error: /, ''); $('toast').hidden = false; clearTimeout(toastTimer); toastTimer = setTimeout(() => { $('toast').hidden = true; }, 5500); }
async function call(method, params = {}) {
  if (state && method !== 'open_workspace' && method !== 'snapshot') params = { ...params, viewer_id: state.sessionId };
  return window.cortex.call(method, params);
}
function showError(error) { toast(error.message || error); }
function markdown(text) { return DOMPurify.sanitize(marked.parse(String(text)), { FORBID_TAGS: ['img', 'iframe', 'form', 'input', 'button', 'style'], FORBID_ATTR: ['style'] }); }
function diffHTML(text) {
  return String(text).split('\n').map(line => `<span class="diff-line ${line.startsWith('+') && !line.startsWith('+++') ? 'diff-add' : line.startsWith('-') && !line.startsWith('---') ? 'diff-remove' : line.startsWith('@@') ? 'diff-hunk' : ''}">${escapeHTML(line) || ' '}</span>`).join('');
}
function reviewLines(result) {
  if (!result.content) return '这个文件没有可展示的文本差异。';
  let oldLine = 0, newLine = 0, inHunk = false;
  return result.content.split('\n').map((line, i) => {
    const header = /^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/.exec(line);
    let number, side = '当前文件', style = '';
    if (result.kind === 'text') number = i + 1;
    else if (header) {
      oldLine = Number(header[1]); newLine = Number(header[2]); inHunk = true; style = 'diff-hunk';
    } else if (inHunk && line.startsWith('-')) {
      number = oldLine++; side = '修改前'; style = 'diff-remove';
    } else if (inHunk && line.startsWith('+')) {
      number = newLine++; style = 'diff-add';
    } else if (inHunk && line.startsWith(' ')) {
      number = newLine++; oldLine++;
    }
    if (number === undefined) return `<span class="diff-line ${style}">${escapeHTML(line) || ' '}</span>`;
    const code = result.kind === 'text' ? line : line.slice(1);
    return `<div class="diff-line review-line ${style}"><button type="button" class="line-number" data-line="${number}" data-side="${side}" title="引用${side}第 ${number} 行到输入框" aria-label="引用${side}第 ${number} 行">${number}</button><span class="line-sign">${result.kind === 'text' ? '' : escapeHTML(line[0])}</span><span class="line-code">${escapeHTML(code)}</span></div>`;
  }).join('');
}
$('diff-content').onclick = event => {
  const button = event.target.closest('button[data-line]');
  if (!button || !selectedDiff) return;
  const code = button.parentElement.querySelector('.line-code').textContent;
  const reference = `${selectedDiff}:${button.dataset.line}${button.dataset.side === '修改前' ? '（修改前）' : ''} ${code}`;
  const input = $('prompt');
  input.value = [input.value, reference, ''].filter((v, i) => i === 2 || v).join('\n');
  input.dispatchEvent(new Event('input')); input.focus(); input.setSelectionRange(input.value.length, input.value.length);
};


function confirmDeleteSession(id) {
  const session = state.sessions.find(item => item.session_id === id);
  if (!session) return;
  const dialog = $('delete-session-dialog');
  dialog.dataset.sessionId = id;
  dialog.dataset.workspace = session.workspace;
  $('delete-session-title').textContent = chatTitle(session);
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
    await call('delete_session', { session_id: id, workspace: dialog.dataset.workspace });
    delete railPrefs.titles[id];
    railPrefs.pinned = railPrefs.pinned.filter(p => p !== id);
    saveRail();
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
  if (kind === 'sandbox_write') return choice.decision === 'allow_once' ? '仅本次命令可写这些目录' : '拒绝本次写入授权';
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
  const title = { edit: '审阅文件修改', command: '确认执行命令', sandbox_write: '允许本次命令写入项目外目录？' }[a.kind] || '确认访问路径';
  $('approval').innerHTML = `<div class="approval-header">${icon('shield')}<strong>${title}</strong><small>等待你的决定 · 尚未执行</small></div><div class="approval-body"><p class="approval-summary">${escapeHTML(a.scope || a.summary)}</p><div class="approval-preview">${a.kind === 'edit' ? diffHTML(a.details.join('\n')) : escapeHTML(a.details.join('\n'))}</div><div class="approval-actions"><select id="approval-choice" aria-label="授权范围">${a.choices.map(c => `<option value="${escapeHTML(c.decision)}">${escapeHTML(choiceLabel(c, a.kind))}</option>`).join('')}</select><button id="approve-action" class="primary-button">确认选择</button><button id="reject-action" class="secondary-button">本会话拒绝</button>${a.kind === 'edit' ? '<button id="feedback-toggle" class="secondary-button">拒绝并说明</button>' : ''}</div><textarea id="approval-feedback" class="feedback" placeholder="说明你希望如何修改，反馈将交回模型…" hidden></textarea></div>`;
  if (a.kind === 'sandbox_write') $('reject-action').textContent = '拒绝本次授权';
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
  const busy = !!state?.busy;
  $('send').title = busy ? '补充要求' : '发送任务';
  $('send').setAttribute('aria-label', $('send').title);
  $('prompt').placeholder = busy ? '补充本次任务的要求…' : '描述任务，或继续追问…';
  document.querySelector('.compose-hint').textContent = busy ? 'Enter 补充 · Shift Enter 换行' : 'Enter 发送 · Shift Enter 换行';
  $('stop').hidden = !state?.busy;
  $('stop').disabled = !!state?.stopping;
  $('send').disabled = !state?.configured || state.stopping || sending || !!pendingNavigation || !$('prompt').value.trim();
  $('activity').classList.toggle('busy', !!state?.busy);
}
function render(next) {
  if (state && next.revision < state.revision) return;
  const switched = state?.sessionId !== next.sessionId;
  if (switched && state) {
    drafts.set(draftKey(state), $('prompt').value);
    $('prompt').value = drafts.get(draftKey(next)) || '';
    $('prompt').style.height = '';
    if ($('prompt').value) $('prompt').dispatchEvent(new Event('input'));
    if ($('delete-session-dialog').open) $('delete-session-dialog').close();
    $('diff-content').textContent = ''; $('diff-title').textContent = ''; $('changed-files').replaceChildren();
    $('change-count').textContent = '…'; $('branch').textContent = ''; selectedDiff = '';
    ++diffRequest;
  }
  state = next;
  if (state.workspace && !projects.some(path => normalize(path) === normalize(state.workspace))) {
    projects.unshift(state.workspace);
  }
  $('workspace-name').textContent = basename(state.workspace);
  $('workspace-name').title = state.workspace;
  $('welcome-project-name').textContent = basename(state.workspace);
  $('welcome-project').disabled = !state.workspace;
  $('welcome-project').title = '切换项目';
  $('welcome-path').textContent = state.workspace;
  $('session-title').textContent = railPrefs.titles[state.sessionId] || state.title;
  $('model-name').textContent = state.model;
  $('activity-text').textContent = state.status;
  $('save-status').textContent = state.savedAt ? '已保存到本机' : '';
  $('global-error').hidden = !state.configError;
  $('global-error').textContent = state.configError ? `模型尚未就绪：${state.configError} 请在“设置与连接”中编辑并重新加载配置。` : '';
  const followups = state.followups || [];
  $('followup-bar').hidden = !followups.length;
  $('followup-label').textContent = state.busy ? '待发送给模型' : '尚未发送 · 可收回编辑，或随下条消息发送';
  $('followup-text').textContent = followups.join(' / ');
  $('followup-text').title = followups.join('\n');
  const key = JSON.stringify([state.workspace, state.sessionId, state.activity, state.sessions]);
  if (key !== sidebarKey) { sidebarKey = key; renderSidebar(); }
  renderTimeline(); renderApproval(); updateComposer();
  if (switched || (lastBusy && !state.busy)) refreshChanges();
  lastBusy = state.busy;
}
async function openWorkspace(workspace, session_id = null) {
  const navigation = { workspace, session_id };
  pendingNavigation = navigation;
  updateComposer();
  $('activity-text').textContent = `正在打开 ${basename(workspace)}…`;
  try {
    render(await call('open_workspace', { workspace, session_id }));
    if (pendingNavigation !== navigation) return;
    $('prompt').focus();
  } catch (error) { if (pendingNavigation === navigation) showError(error); }
  finally {
    if (pendingNavigation === navigation) {
      pendingNavigation = null;
      $('activity-text').textContent = state?.status || '就绪';
      updateComposer();
    }
  }
}
async function chooseProject() {
  const folder = await window.cortex.native('choose-project');
  if (!folder || !state) return;
  railPrefs.view = 'projects';
  await openProject(folder);
}
function openProject(folder) {
  const key = normalize(folder);
  railPrefs.folded = railPrefs.folded.filter(path => path !== key);
  saveRail();
  if (!pendingNavigation && normalize(state.workspace) === key) {
    renderSidebar(); $('prompt').focus(); return;
  }
  return openWorkspace(folder);
}
async function refreshChanges() {
  if (!state?.workspace) return;
  const request = ++changesRequest;
  try {
    const result = await call('changes');
    if (result.obsolete || request !== changesRequest) return;
    $('branch').textContent = result.branch ? `⑂ ${result.branch}` : '';
    $('change-count').textContent = result.files.length;
    $('changes-subtitle').textContent = result.isRepository ? `${result.files.length} 个文件 · ${result.branch}` : '当前文件夹不是 Git 仓库';
    $('changed-files').innerHTML = result.files.map(file => `<button class="changed-file ${file.path === selectedDiff ? 'active' : ''}" data-diff="${escapeHTML(file.path)}" title="${escapeHTML(file.path)}"><span>${escapeHTML(file.status)}</span><span>${escapeHTML(file.path)}</span></button>`).join('') || '<div class="panel-empty">没有未提交的文件变更</div>';
    if (selectedDiff && result.files.some(f => f.path === selectedDiff)) await showDiff(selectedDiff);
    else { selectedDiff = ''; $('diff-title').textContent = ''; $('diff-content').innerHTML = '<div class="panel-empty">选择文件查看差异</div>'; }
  } catch (error) { showError(error); }
}
async function showDiff(path) {
  const request = ++diffRequest;
  try {
    const result = await call('diff', { path });
    if (result.obsolete || request !== diffRequest) return;
    selectedDiff = path;
    $('diff-title').textContent = result.path;
    $('diff-content').innerHTML = reviewLines(result) + (result.truncated ? '<p class="panel-empty">内容较长，已截取前 180000 字符。</p>' : '');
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
$('attach-files').onclick = async () => {
  const sid = state?.sessionId;
  if (!sid) return;
  try {
    const files = await window.cortex.native('choose-files', sid);
    if (!files.length || state.sessionId !== sid) return;
    const input = $('prompt');
    input.setRangeText(files.map(file => `\`${file}\``).join('、') + ' ', input.selectionStart, input.selectionEnd, 'end');
    input.dispatchEvent(new Event('input')); input.focus();
  } catch (error) { showError(error); }
};

$('composer').addEventListener('submit', async event => {
  event.preventDefault();
  if (!state?.configured || state.stopping || sending || pendingNavigation) return;
  const text = $('prompt').value.trim(); if (!text) return;
  const origin = state.sessionId, key = draftKey(state);
  sending = true; $('prompt').value = ''; $('prompt').style.height = ''; updateComposer();
  try { await call('send', { text }); }
  catch (error) {
    if (state.sessionId === origin) $('prompt').value = [text, $('prompt').value].filter(Boolean).join('\n');
    else drafts.set(key, text);
    showError(error);
  }
  finally { sending = false; updateComposer(); }
});
$('prompt').addEventListener('input', () => { $('prompt').style.height = 'auto'; $('prompt').style.height = Math.min($('prompt').scrollHeight, 160) + 'px'; updateComposer(); });
$('prompt').addEventListener('keydown', event => { if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) { event.preventDefault(); $('composer').requestSubmit(); } });
$('withdraw-followups').onclick = async () => {
  const id = state.sessionId;
  try {
    const texts = await call('withdraw_followups');
    if (!texts.length) return toast('模型已经接收了这条补充。');
    if (state.sessionId !== id) { drafts.set(id, [...texts, drafts.get(id)].filter(Boolean).join('\n')); return; }
    $('prompt').value = [...texts, $('prompt').value].filter(Boolean).join('\n');
    $('prompt').dispatchEvent(new Event('input')); $('prompt').focus();
  } catch (error) { showError(error); }
};
$('stop').onclick = () => call('cancel').catch(showError);
$('new-session').onclick = () => state && openWorkspace(state.workspace);
$('choose-project').onclick = () => chooseProject().catch(showError);
$('workspace-name').onclick = () => window.cortex.native('open-project').catch(showError);
initSidebar();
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
  if (document.querySelector('dialog[open]')) return;
  if (!event.ctrlKey && !event.metaKey) return;
  if (event.key.toLowerCase() === 'n') { event.preventDefault(); $('new-session').click(); }
  if (event.key.toLowerCase() === 'o') { event.preventDefault(); $('choose-project').click(); }
  if (event.key.toLowerCase() === 'k') { event.preventDefault(); $('search-button').click(); }
  if (event.key.toLowerCase() === 'b') { event.preventDefault(); toggleRail(); }
  if (event.key === ',') { event.preventDefault(); settings(); }
});
window.cortex.subscribe(message => {
  if (message.event === 'state') render(message.data);
  if (message.event === 'open_project') openProject(message.data);
  if (message.event === 'fatal') { $('global-error').hidden = false; $('global-error').textContent = message.data; $('send').disabled = true; }
});
Promise.all([call('snapshot'), window.cortex.native('projects')]).then(([snapshot, recent]) => {
  projects = recent; render(snapshot); renderSidebar(); $('prompt').focus();
  return window.cortex.native('workspace-picker-ready');
}).catch(showError);
