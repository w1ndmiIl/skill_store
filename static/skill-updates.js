// Keep update checks off the startup path. Only a button click or an enabled
// daily check can contact upstream services.
const skillUpdates = (() => {
  const byId = id => document.getElementById(id);
  const dialog = byId('skill-updates-modal');
  const list = byId('updates-list');
  const check = byId('updates-check');
  const search = byId('updates-search');
  const filters = byId('updates-filters');
  const apply = byId('updates-apply');
  const select = byId('updates-select');
  const badge = byId('update-badge');
  const button = byId('btn-skill-updates');
  const t = (zh, en) => currentLanguage === 'zh' ? zh : en;
  const text = (id, zh, en) => { byId(id).textContent = t(zh, en); };
  let prefs = { auto: true, silent: false, sync: false };
  let state = { items: [] };
  let busy = '', filter = 'all', timer, started = false, library = '', refreshAfter = false;
  const selected = new Set();

  function describe(code) {
    const labels = {
      all: ['全部', 'All'], available: ['可更新', 'Ready'], review: ['需确认', 'Review'],
      unlinked: ['未关联', 'Unlinked'], error: ['检查失败', 'Failed'],
      current: ['已是最新', 'Up to date'], unchecked: ['待检查', 'Unchecked'],
      paid: ['含付费内容', 'Paid content'], conflict: ['本地有改动', 'Local changes'],
      first: ['首次比对有差异', 'First comparison differs'],
      identity: ['上游技能名称已变更', 'Upstream skill renamed'],
      risk: ['含敏感操作', 'Sensitive operations'],
      network: ['网络暂不可用', 'Network unavailable'],
      limited: ['服务限流，请稍后重试', 'Rate limited. Try again later.'],
      owner_changed: ['发布者或标识不匹配', 'Publisher or package ID changed'],
      invalid_source: ['请使用 GitHub 仓库、技能目录或 SkillHub 技能链接', 'Use a GitHub repository, skill folder or SkillHub skill URL'],
      missing_skill: ['未找到上游技能，请核对来源', 'Upstream skill missing. Check source.'],
      missing_local: ['本地技能已移动', 'Local skill has moved'],
      unsafe_path: ['本地路径不可用', 'Local path unavailable'],
      unsafe_package: ['安装包路径异常', 'Unsafe package path'],
      too_large: ['本次更新过大，请分开处理', 'Update too large to install'],
      invalid_package: ['无法读取安装包', 'Unreadable package'],
      changed: ['内容已变化，请重新检查', 'Contents changed. Check again.'],
      storage: ['无法读写本地更新记录或文件', 'Could not read or write local data'],
      busy: ['正在检查或更新，请稍候', 'Check or update in progress'],
    };
    return t(...(labels[code] || labels.error));
  }

  function translate() {
    text('update-label', '技能更新', 'Updates');
    text('updates-title', '技能更新', 'Skill updates');
    text('settings-nav-updates', '技能更新', 'Updates');
    text('settings-heading-updates', '技能更新', 'Skill updates');
    text('settings-label-auto-check', '自动检查更新', 'Check automatically');
    text('settings-desc-auto-check', '应用打开时每天检查一次。关闭后仅手动检查。', 'Check once a day while the app is open. Turn off for manual checks only.');
    text('settings-label-silent', '静默更新', 'Install silently');
    text('settings-desc-silent', '自动或手动检查后直接更新并备份。首次差异、冲突和风险项会等待确认。', 'Install and back up after either check. First-time differences, conflicts and flagged changes need approval.');
    text('settings-label-update-sync', '更新后自动同步', 'Sync after updates');
    text('settings-desc-update-sync', '只同步到已启用此技能的项目和全局目标，保留手动改动和冲突项。', 'Refresh existing project and global copies only. Local edits and conflicts are kept.');
    if (prefs.sync) text('updates-note', '更新后自动同步到已启用的项目和全局目标。', 'Sync enabled project and global copies after updates.');
    else text('updates-note', '仅更新技能库，项目和全局副本需另行同步。', 'Library only. Sync project and global copies separately.');
    byId('updates-close').ariaLabel = t('关闭', 'Close');
    filters.ariaLabel = t('筛选', 'Filter');
    search.ariaLabel = search.placeholder = t('搜索技能或仓库', 'Search skills or repos');
    render();
  }

  function configure(config) {
    const changed = library !== config.skills_dir;
    const enabled = config.auto_check_updates !== false;
    const restart = changed || prefs.auto !== enabled;
    library = config.skills_dir;
    prefs = { auto: enabled, silent: config.silent_updates === true, sync: config.sync_after_updates === true };
    if (changed) {
      state = { items: [] };
      selected.clear();
    }
    if (started && restart) {
      clearTimeout(timer);
      if (busy) refreshAfter = true;
      else void start();
    }
  }

  function loadPreferences() {
    byId('settings-auto-check').checked = prefs.auto;
    byId('settings-silent').checked = prefs.silent;
    byId('settings-update-sync').checked = prefs.sync;
  }

  function status(row) {
    if (!row.url) return 'unlinked';
    if (row.error) return 'error';
    if (row.pending) return row.pending.warnings.length ? 'review' : 'available';
    return row.revision && state.checked_at ? 'current' : 'unchecked';
  }

  function shown() {
    const keyword = search.value.trim().toLowerCase();
    const order = ['available', 'review', 'error', 'unchecked', 'current', 'unlinked'];
    return state.items.filter(row => (filter === 'all' || filter === status(row))
      && (!keyword || (row.name + ' ' + (row.url || '')).toLowerCase().includes(keyword)))
      .sort((a, b) => order.indexOf(status(a)) - order.indexOf(status(b)));
  }

  function actions() {
    const ready = shown().filter(row => status(row) === 'available');
    const all = ready.length && ready.every(row => selected.has(row.name));
    select.hidden = !ready.length && !selected.size;
    select.disabled = !!busy;
    select.textContent = all || !ready.length ? t('清空选择', 'Clear') : t('选中可更新项', 'Select ready');
    apply.disabled = !!busy || !selected.size;
    apply.textContent = busy === 'apply' ? t('正在更新…', 'Installing…') :
      t('更新所选', 'Install selected') + (selected.size ? ' (' + selected.size + ')' : '');
  }

  function entry(row) {
    const kind = status(row);
    const pending = row.pending;
    const el = document.createElement('div');
    el.className = 'updates-row ' + kind;
    const buttonText = row.url ? t('编辑来源', 'Edit source') : t('关联来源', 'Link source');
    const label = row.url?.replace(/^https:\/\/(github\.com\/|skillhub\.cn\/skills\/)/, '')
      .replace(/\/(tree|blob)\/.*|\/releases\/.*/, '') || t('本地技能', 'Local skill');
    const version = [row.revision, pending?.revision].filter(Boolean).join(' → ');
    const note = pending?.warnings.map(key => describe(key === 'review' ? 'risk' : key)).join(' · ');
    const detail = pending && t(
      `新增 ${pending.added}，修改 ${pending.modified}，删除 ${pending.removed}`,
      `${pending.added} added, ${pending.modified} changed, ${pending.removed} removed`
    );
    const date = row.updated_at && formatDate(row.updated_at);
    const backup = row.backup && t(`${date} 已更新，备份位于 `, `Updated ${date}. Backup in `)
      + '.skill-hub/backups/updates/' + row.backup;
    el.innerHTML = `
      <label class="updates-name">
        ${pending && !row.error ? '<input type="checkbox">' : '<span class="updates-mark"></span>'}
        <span><strong>${escapeHtml(row.name)}</strong>
          <small>${escapeHtml([label, version].filter(Boolean).join(' · '))}</small>
        </span>
      </label>
      <span class="updates-state">${escapeHtml(row.error ? describe(row.error) : describe(kind))}</span>
      <button class="updates-link" type="button">${escapeHtml(buttonText)}</button>
      ${pending ? `<details><summary>${escapeHtml([note, detail].filter(Boolean).join(' · '))}</summary>
        ${pending.conflicts.length ? `<div>${escapeHtml(t('冲突文件', 'Conflicts') + '  ' + pending.conflicts.join(', '))}</div>` : ''}
        <div>${escapeHtml(pending.paths.join(', '))}${pending.paths.length < pending.added + pending.modified + pending.removed ? ' …' : ''}</div>
      </details>` : ''}
      ${backup ? `<details><summary>${escapeHtml(t('上次更新', 'Last install') + '  ' + date)}</summary>
        <div>${escapeHtml(backup)}</div></details>` : ''}`;
    const box = el.querySelector('input');
    if (box) {
      box.checked = selected.has(row.name);
      box.disabled = !!busy;
      box.onchange = () => {
        if (box.checked) selected.add(row.name);
        else selected.delete(row.name);
        actions();
      };
    }
    const link = el.querySelector('button');
    link.disabled = !!busy;
    link.title = row.url || buttonText;
    link.ariaLabel = buttonText + ' ' + row.name;
    link.onclick = () => editSource(row);
    return el;
  }

  function formatDate(timestamp) {
    return new Date(timestamp * 1000).toLocaleString(t('zh-CN', 'en-US'),
      { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
  }

  function showSyncReport() {
    const sync = state.last_sync;
    const panel = byId('updates-sync');
    panel.hidden = !sync?.rows?.length;
    if (panel.hidden) return;
    const success = sync.rows.filter(row => row.status === 'synced');
    const affected = new Set(success.map(row => row.path || row.target)).size;
    const remaining = sync.rows.length - success.length;
    panel.classList.toggle('has-review', remaining > 0);
    panel.querySelector('summary').textContent = [
      t('最近同步', 'Last sync') + '  ' + formatDate(sync.at),
      t('已同步 ' + affected + ' 个目标', affected === 1 ? '1 target synced' : affected + ' targets synced'),
      remaining ? t(remaining + ' 项需处理', remaining + ' to review') : ''
    ].filter(Boolean).join(' · ');
    byId('updates-sync-rows').replaceChildren(...sync.rows.map(row => {
      const item = document.createElement('p');
      item.title = row.path || row.target;
      item.textContent = row.target + ' · ' + row.reason + '  ' + row.names.join(', ');
      if (row.status !== 'synced') item.className = 'needs-review';
      return item;
    }));
  }

  function render() {
    const count = id => state.items.filter(row => id === 'all' || status(row) === id).length;
    const updates = count('available') + count('review');
    const syncIssue = state.last_sync?.rows?.some(row => row.status !== 'synced');
    badge.hidden = !updates && !count('error') && !syncIssue;
    badge.textContent = updates || '!';
    button.ariaLabel = button.title = updates ? t(`${updates} 个更新待处理`, `${updates} pending updates`) : t('管理技能更新', 'Manage skill updates');
    if (!dialog.classList.contains('active')) return;
    showSyncReport();
    const linked = state.items.length - count('unlinked');
    const when = state.checked_at ? t('上次检查 ', 'Last check ') + formatDate(state.checked_at) : t('尚未检查', 'Not checked yet');
    const checking = busy === 'check';
    check.disabled = !!busy || !linked;
    check.classList.toggle('checking', checking);
    check.querySelector('span').textContent = checking ? t('检查中…', 'Checking…')
      : prefs.silent ? t('检查并更新', 'Check and install') : t('检查更新', 'Check now');
    const resultLabel = byId('updates-status').dataset.message;
    byId('updates-status').textContent = (resultLabel ? resultLabel + ' · ' : '') + t(`已关联 ${linked} / ${state.items.length}`, `${linked} of ${state.items.length} linked`) + ' · ' + when;
    byId('updates-settings').querySelector('span').textContent =
      (prefs.auto ? t('每日检查', 'Daily checks') : t('手动检查', 'Manual checks'))
      + ' · ' + (prefs.silent ? t('静默更新', 'Silent install') : t('手动更新', 'Manual install'));
    filters.replaceChildren();
    for (const id of ['all', 'available', 'review', 'error', 'unlinked']) {
      if (id === 'error' && !count(id) && filter !== id) continue;
      const chip = document.createElement('button');
      chip.type = 'button';
      chip.setAttribute('aria-pressed', String(filter === id));
      chip.textContent = describe(id) + ' ' + count(id);
      chip.onclick = () => {
        filter = id;
        list.scrollTop = 0;
        render();
        filters.querySelector('[aria-pressed="true"]').focus();
      };
      filters.append(chip);
    }
    const visible = shown();
    // Build a small initial page, including for very large collections.
    const previous = list.scrollTop;
    list.replaceChildren();
    let cursor = 0;
    function appendPage() {
      const rows = visible.slice(cursor, cursor + 60);
      cursor += rows.length;
      list.append(...rows.map(entry));
    }
    appendPage();
    while (cursor < visible.length && previous > list.scrollHeight - list.clientHeight) appendPage();
    list.scrollTop = previous;
    list.onscroll = () => {
      if (cursor < visible.length && list.scrollTop + list.clientHeight >= list.scrollHeight - 180) appendPage();
    };
    list.onfocusin = event => {
      if (cursor < visible.length && list.lastElementChild?.contains(event.target)) appendPage();
    };
    if (!visible.length) {
      const empty = document.createElement('p');
      empty.textContent = busy ? t('正在读取更新信息…', 'Loading update information…')
        : !state.items.length ? t('导入技能后，可在这里关联更新来源。', 'Import skills to link their sources here.')
        : t('没有符合条件的技能', 'No matching skills');
      list.append(empty);
    }
    actions();
  }

  function close() { deactivateModal(dialog); }

  async function open() {
    filter = 'all';
    selected.clear();
    search.value = '';
    activateModal(dialog, search);
    list.scrollTop = 0;
    render();
    if (!busy) await run('read');
  }

  async function editSource(row) {
    const url = await showCustomDialog({
      title: t('更新来源', 'Update source') + ' · ' + row.name,
      message: t('粘贴可信的 GitHub 仓库、含 SKILL.md 的子目录或 SkillHub 技能链接。清空可解除关联。',
        'Paste a trusted GitHub repository, folder containing SKILL.md, or SkillHub skill URL. Clear to unlink.'),
      emoji: '↗', isPrompt: true, defaultValue: row.url || '',
      placeholder: 'https://github.com/owner/repo/tree/main/skills/name',
      confirmText: t('保存', 'Save')
    });
    if (typeof url === 'string' && url !== (row.url || '')) await run('link', [row.name, url]);
  }

  async function install() {
    const rows = state.items.filter(row => selected.has(row.name) && row.pending && !row.error);
    const flagged = rows.filter(row => row.pending.warnings.length);
    if (flagged.length) {
      const message = flagged.map(row => row.name + ' · ' +
        row.pending.warnings.map(k => describe(k === 'review' ? 'risk' : k)).join(' / ')).join('\n');
      const ok = await showCustomDialog({
        title: t('确认使用上游版本', 'Confirm upstream changes'), emoji: '!',
        message: message + '\n\n' + t('冲突文件会使用上游版本。更新前会备份涉及的文件，其他本地文件保持原样。',
          'Upstream changes will replace conflicting files. A backup is saved first. Other local files are preserved.'),
        confirmText: t('备份并更新', 'Back up and install')
      });
      if (!ok) return;
    }
    await run('apply', [rows.map(row => ({ name: row.name, token: row.pending.token })), !!flagged.length]);
  }

  async function run(action, args = [], automatic = false) {
    if (busy) return;
    const target = library;
    byId('updates-status').dataset.message = '';
    busy = action;
    render();
    try {
      const api = window.pywebview.api;
      const result = await ({
        read: () => api.get_skill_updates(),
        check: () => api.check_skill_updates(automatic),
        apply: () => api.apply_skill_updates(...args),
        link: () => api.set_skill_update_source(...args),
      })[action]();
      if (library !== target) return;
      if (result.error) throw new Error(describe(result.error));
      state = result;
      selected.clear();
      if (action === 'link') {
        filter = 'all';
        await fetchSkills();
        showToast(t('更新来源已保存', 'Update source saved'));
      }
      if (result.updated.length || result.synced_now) {
        await Promise.all([fetchSkills(), fetchProjects()]);
      }
      const pending = result.items.filter(row => row.pending && !row.error).length;
      const failed = result.items.filter(row => row.error).length;
      const syncIssue = result.synced_now && result.last_sync?.rows?.some(row => row.status !== 'synced');
      if (automatic && syncIssue) {
        showToast(t('部分更新未同步，原副本已保留', 'Some updated copies require review'), 'warning',
          { duration: 9000, actionLabel: t('查看', 'View'), onAction: open });
      } else if (automatic && result.checked && result.new_pending && pending) {
        showToast(t(`${pending} 个技能更新待处理`, `${pending} skill updates need your attention`), 'info',
          { duration: 8000, actionLabel: t('查看', 'View'), onAction: open });
      } else if (!automatic && (action === 'apply' || action === 'check')) {
        const notes = [];
        const n = result.updated.length;
        if (n) notes.push(t(`已更新 ${n} 个`, `${n} installed`));
        if (pending) notes.push(t(`${pending} 个待处理`, `${pending} pending`));
        if (failed) notes.push(t(`${failed} 个检查失败`, `${failed} failed`));
        const message = notes.join(' · ') || t('已关联技能均为最新', 'All linked skills are up to date');
        if (dialog.classList.contains('active')) {
          byId('updates-status').dataset.message = message;
        } else {
          showToast(message, failed ? 'warning' : 'success');
        }
      }
    } catch (error) {
      if (target === library) showToast(error.message, 'error');
    } finally {
      busy = '';
      render();
      if (refreshAfter) {
        refreshAfter = false;
        void start();
      }
    }
  }

  async function start() {
    started = true;
    clearTimeout(timer);
    if (busy) {
      refreshAfter = true;
      return;
    }
    if (prefs.auto) {
      const next = new Date();
      next.setHours(24, 0, 5, 0);
      timer = setTimeout(start, next.getTime() - Date.now());
      await run('check', [], true);
    } else {
      await run('read');
    }
  }

  button.onclick = open;
  check.onclick = () => run('check');
  byId('updates-close').onclick = close;
  byId('updates-settings').onclick = () => {
    close();
    openSettingsModal('settings-section-updates');
  };
  select.onclick = () => {
    const ready = shown().filter(row => status(row) === 'available');
    if (ready.every(row => selected.has(row.name))) selected.clear();
    else ready.forEach(row => selected.add(row.name));
    render();
  };
  search.oninput = () => { list.scrollTop = 0; render(); };
  apply.onclick = install;
  return { configure, loadPreferences, translate, start, close };
})();
