/* Sidebar presentation preferences belong to this desktop installation. */
const railKey = 'cortexterm.sidebar.v1';
function loadRailPreferences() {
  try { return JSON.parse(localStorage.getItem(railKey)) || {}; } catch { return {}; }
}
const railPrefs = { pinned: [], titles: {}, folded: [], view: 'projects', ...loadRailPreferences() };
function saveRail() { localStorage.setItem(railKey, JSON.stringify(railPrefs)); }
const chatTitle = row => railPrefs.titles[row.session_id] || row.first_message || '新聊天';
const findRow = id => state?.sessions.find(row => row.session_id === id);

function relativeAge(seconds) {
  const date = new Date(seconds * 1000);
  const minutes = Math.max(0, Math.floor((Date.now() - date.getTime()) / 60000));
  if (minutes < 1) return '刚刚';
  if (minutes < 60) return minutes + '分';
  if (minutes < 1440) return Math.floor(minutes / 60) + '时';
  if (minutes < 10080) return Math.floor(minutes / 1440) + '天';
  return date.toLocaleDateString('zh-CN', {month: 'numeric', day: 'numeric'});
}

function taskMark(task) {
  if (!task) return '';
  const label = escapeHTML(task.approval ? '等待审批' : task.status);
  return `<span class="task-mark ${task.approval ? 'waiting' : 'running'}" role="img" title="${label}" aria-label="${label}"></span>`;
}
function chatRow(row, activity) {
  const id = escapeHTML(row.session_id), title = escapeHTML(chatTitle(row));
  const task = activity.get(row.session_id), active = state.sessionId === row.session_id;
  return `<div class="rail-chat${active ? ' selected' : ''}">
    <button class="chat-link" data-session="${id}" title="${title}" ${active ? 'aria-current="page"' : ''}>
      ${taskMark(task)}<span class="rail-ellipsis">${title}</span>
    </button>
    <span class="chat-end"><time title="${escapeHTML(new Date(row.updated_at * 1000).toLocaleString())}">${relativeAge(row.updated_at)}</time>
    <button class="rail-icon chat-more" data-chat-menu="${id}" aria-haspopup="true" aria-label="${title}的更多操作" title="更多操作">${icon('more')}</button></span>
  </div>`;
}
function projectFolders() {
  const folders = new Map();
  for (const folder of [...projects, state.workspace, ...state.activity.map(t => t.workspace)]) {
    if (folder && !folders.has(normalize(folder))) folders.set(normalize(folder), folder);
  }
  return folders;
}
function renderSidebar() {
  if (!state) return;
  const rows = [...state.sessions].sort((a, b) => b.updated_at - a.updated_at);
  const activity = new Map(state.activity.map(t => [t.id, t]));
  const pins = new Set(railPrefs.pinned);
  const pinned = rows.filter(row => pins.has(row.session_id));
  $('pinned-section').hidden = !pinned.length;
  $('pinned-chats').innerHTML = pinned.map(row => chatRow(row, activity)).join('');
  const recent = railPrefs.view === 'recent';
  $('view-label').textContent = recent ? '最近聊天' : '项目';
  if (recent) {
    $('projects').innerHTML = rows.filter(row => !pins.has(row.session_id)).map(row => chatRow(row, activity)).join('') ||
      '<div class="rail-empty">暂无最近聊天</div>';
  } else {
    $('projects').innerHTML = [...projectFolders()].map(([key, folder]) => {
      const path = escapeHTML(folder), name = escapeHTML(basename(folder));
      const opened = !railPrefs.folded.includes(key);
      const children = rows.filter(row => normalize(row.workspace) === key && !pins.has(row.session_id));
      const running = state.activity.filter(t => normalize(t.workspace) === key);
      const pending = running.find(t => t.approval) || running[0];
      const current = normalize(state.workspace) === key;
      const blankHere = current && state.sessionId && !state.entries.length;
      return `<section class="project-group"><div class="folder-row${current ? ' current-project' : ''}">
        <button class="folder-toggle" data-folder="${path}" aria-label="${opened ? '收起' : '展开'}${name}的聊天" aria-expanded="${opened}">${icon('chevron')}</button>
        <button class="project-link" data-select-project="${path}" title="${path}" ${current ? 'aria-current="location"' : ''}>${icon('folder')}<span class="rail-ellipsis">${name}</span>${opened ? '' : taskMark(pending)}</button>
        <button class="rail-icon project-compose" data-compose-in="${path}" aria-label="在${name}中新建聊天" title="在此项目中新建聊天">${icon('compose')}</button>
      </div>${opened ? `<div class="folder-chats">${blankHere ? '<div class="rail-chat selected draft-row" aria-current="page">新聊天</div>' : ''}${children.map(row => chatRow(row, activity)).join('')}${!blankHere && !children.length && !pinned.some(row=>normalize(row.workspace)===key) ? `<button class="empty-compose" data-compose-in="${path}">${icon('plus')}新聊天</button>` : ''}</div>` : ''}</section>`;
    }).join('');
  }
  if ($('chat-search').open) renderSearchResults();
}
function renderSearchResults() {
  const terms = $('session-search').value.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const rows = [...state.sessions].sort((a, b) => b.updated_at - a.updated_at).filter(row => {
    const summary = [chatTitle(row), row.first_message, row.last_message, row.workspace].join(' ').toLowerCase();
    return terms.every(term => summary.includes(term));
  });
  $('search-results').innerHTML = rows.map(row => `<button class="search-result" data-session="${escapeHTML(row.session_id)}">
    ${icon('chat')}<span><strong>${escapeHTML(chatTitle(row))}</strong><small>${escapeHTML(row.workspace)}</small></span>
    <time>${relativeAge(row.updated_at)}</time></button>`).join('') || '<div class="rail-empty">没有匹配的聊天</div>';
}
function openRailMenu(anchor, html) {
  const menu = $('rail-menu');
  if (menu.matches(':popover-open')) menu.hidePopover();
  menu.innerHTML = html;
  menu.showPopover();
  const rect = anchor.getBoundingClientRect();
  menu.style.left = Math.max(8, Math.min(rect.right - menu.offsetWidth, window.innerWidth - menu.offsetWidth - 8)) + 'px';
  menu.style.top = Math.max(8, rect.bottom + menu.offsetHeight + 8 < innerHeight ? rect.bottom + 3 : rect.top - menu.offsetHeight - 3) + 'px';
  menu.querySelector('button')?.focus({preventScroll:true});
}
function showChatMenu(anchor, row) {
  const id = escapeHTML(row.session_id);
  const busy = state.activity.some(t => t.id === row.session_id);
  openRailMenu(anchor, `<button data-pin="${id}">${icon('pin')}${railPrefs.pinned.includes(row.session_id) ? '取消置顶' : '置顶聊天'}</button>
    <button data-rename="${id}">${icon('compose')}重命名</button>
    <button class="danger" data-delete-session="${id}" ${busy ? 'disabled title="任务结束后可删除"' : ''}>${icon('trash')}删除聊天</button>`);
}
function openRailChat(id) {
  const row = findRow(id);
  if (!row) return;
  railPrefs.folded = railPrefs.folded.filter(key => key !== normalize(row.workspace));
  saveRail();
  if ($('chat-search').open) $('chat-search').close();
  if (id !== state.sessionId) openWorkspace(row.workspace, id);
  else { renderSidebar(); $('prompt').focus(); }
}
function handleRailClick(event) {
  const b = event.target.closest('button');
  if (!b || !state) return;
  if (b.dataset.chatMenu) return showChatMenu(b, findRow(b.dataset.chatMenu));
  if (b.dataset.session) return openRailChat(b.dataset.session);
  if (b.dataset.selectProject) return openProject(b.dataset.selectProject);
  if (b.dataset.composeIn) {
    railPrefs.folded = railPrefs.folded.filter(key => key !== normalize(b.dataset.composeIn));
    saveRail(); return openWorkspace(b.dataset.composeIn);
  }
  if (b.dataset.folder) {
    const key = normalize(b.dataset.folder);
    railPrefs.folded = railPrefs.folded.includes(key) ? railPrefs.folded.filter(k => k !== key) : [...railPrefs.folded, key];
    saveRail(); renderSidebar();
    [...$('projects').querySelectorAll('[data-folder]')].find(el => normalize(el.dataset.folder) === key)?.focus({preventScroll:true});
  }
}
function toggleRail() {
  const hidden = document.body.classList.toggle('rail-hidden');
  $('sidebar-toggle').title = hidden ? '展开侧栏 (Ctrl+B)' : '收起侧栏 (Ctrl+B)';
  $('sidebar-toggle').setAttribute('aria-label', hidden ? '展开侧栏' : '收起侧栏');
  $('sidebar-toggle').setAttribute('aria-expanded', String(!hidden));
}
function initSidebar() {
  $('projects').onclick = $('pinned-chats').onclick = handleRailClick;
  $('sidebar-toggle').onclick = toggleRail;
  $('welcome-project').onclick = event => {
    const options = [...projectFolders()].map(([key, path]) => `<button data-select-project="${escapeHTML(path)}" title="${escapeHTML(path)}">
      ${icon('folder')}<span class="picker-project"><strong>${escapeHTML(basename(path))}</strong><small>${escapeHTML(path)}</small></span>${key === normalize(state.workspace) ? icon('check') : ''}</button>`);
    options.push(`<button data-browse-project>${icon('folderPlus')}选择其他目录…</button>`);
    openRailMenu(event.currentTarget, options.join(''));
  };
  $('search-button').onclick = () => {
    if (!state) return;
    $('session-search').value = ''; renderSearchResults();
    $('chat-search').showModal(); $('session-search').focus();
  };
  $('session-search').oninput = renderSearchResults;
  $('close-search').onclick = () => $('chat-search').close();
  $('search-results').onclick = handleRailClick;
  $('session-search').onkeydown = e => {
    if (e.key === 'Enter' && !e.isComposing) $('search-results').querySelector('button')?.click();
    if (e.key === 'ArrowDown') { e.preventDefault(); $('search-results').querySelector('button')?.focus(); }
  };
  $('skills-button').onclick = () => {
    if (!state) return;
    $('skill-list').innerHTML = state.skills.map(s => `<div><strong>${escapeHTML(s.name)}</strong><p>${escapeHTML(s.description)}</p></div>`).join('') || '<p>当前项目没有加载技能。</p>';
    $('rail-skills').showModal();
  };
  $('close-skills').onclick = () => $('rail-skills').close();
  $('view-button').onclick = e => openRailMenu(e.currentTarget,
    ['projects','recent'].map(view => `<button data-view="${view}">${icon(view === 'recent' ? 'chat' : 'folder')}${view === 'recent' ? '最近聊天' : '按项目分组'}${railPrefs.view === view ? '<span class="menu-check">✓</span>' : ''}</button>`).join(''));
  $('rail-menu').onclick = e => {
    const b = e.target.closest('button');
    if (!b || b.disabled) return;
    $('rail-menu').hidePopover();
    if (b.dataset.selectProject) return openProject(b.dataset.selectProject);
    if (b.hasAttribute('data-browse-project')) return chooseProject().catch(showError);
    if (b.dataset.deleteSession) return confirmDeleteSession(b.dataset.deleteSession);
    if (b.dataset.rename) {
      const row = findRow(b.dataset.rename);
      if (!row) return;
      $('rename-chat').dataset.id = row.session_id;
      $('rename-value').value = chatTitle(row); $('rename-chat').showModal(); $('rename-value').select(); return;
    }
    if (b.dataset.view) railPrefs.view = b.dataset.view;
    if (b.dataset.pin) {
      const id = b.dataset.pin;
      railPrefs.pinned = railPrefs.pinned.includes(id) ? railPrefs.pinned.filter(p => p !== id) : [...railPrefs.pinned, id];
    }
    saveRail(); renderSidebar();
  };
  $('cancel-rename').onclick = () => $('rename-chat').close();
  $('rename-chat').querySelector('form').onsubmit = e => {
    e.preventDefault();
    const id = $('rename-chat').dataset.id, title = $('rename-value').value.trim();
    if (!title) return $('rename-value').focus();
    railPrefs.titles[id] = title; saveRail(); $('rename-chat').close(); renderSidebar();
    if (state.sessionId === id) $('session-title').textContent = title;
  };
}
