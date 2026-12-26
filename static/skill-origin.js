// Origins describe the library copy. They do not change its update source.
const skillOrigins = (() => {
  const types = ['personal', 'online', 'unknown'];
  const labels = {
    zh: { all: '全部来源', personal: '自建', online: '外部导入', unknown: '待确认', mixed: '混合', auto: '恢复自动识别' },
    en: { all: 'All sources', personal: 'Created by me', online: 'Imported', unknown: 'Unconfirmed', mixed: 'Mixed', auto: 'Detect automatically' },
  };
  const summaries = new WeakMap();
  let filter;
  const kindOf = skill => types.includes(skill.origin) ? skill.origin : 'unknown';

  // A collection may include both downloaded and locally added members.
  function summarize(group) {
    if (summaries.has(group)) return summaries.get(group);
    const counts = new Map();
    for (const member of group.collection_members) {
      const kind = kindOf(member);
      counts.set(kind, (counts.get(kind) || 0) + 1);
    }
    summaries.set(group, counts);
    return counts;
  }

  function selected() {
    return currentProjectPath ? '' : filter?.value || '';
  }

  function filterRows(rows) {
    const choice = selected();
    if (!choice) return rows;
    return rows.filter(skill => skill.is_collection
      ? summarize(skill).has(choice)
      : kindOf(skill) === choice);
  }

  function orderedMembers(group) {
    const choice = selected();
    // Keep the same collection and toggles. Put relevant members in the first
    // rendered batch and keep a controller first within its own group.
    const first = [], rest = [];
    for (const member of group.collection_members) {
      const batch = !choice || kindOf(member) === choice ? first : rest;
      if (member.collection?.is_controller) batch.unshift(member);
      else batch.push(member);
    }
    return rest.length ? first.concat(rest) : first;
  }

  function badge(skill) {
    if (skill.project_rules || skill.project_only) return '';
    const text = labels[currentLanguage];
    if (skill.is_collection) {
      const counts = summarize(skill);
      const kind = counts.size > 1 ? 'mixed' : counts.keys().next().value || 'unknown';
      const summary = types.filter(key => counts.has(key)).map(key => text[key] + ' ' + counts.get(key)).join(' · ');
      const match = selected();
      if (kind === 'mixed' && counts.has(match)) {
        return `<span class="skill-origin ${match}" title="${summary}">${text[match]} ${counts.get(match)}</span>`;
      }
      return `<span class="skill-origin ${kind}" title="${summary}">${text[kind]}</span>`;
    }
    const kind = kindOf(skill);
    const zh = currentLanguage === 'zh';
    const source = skill.update_source ? (zh ? '更新来源 · ' : 'Updates from ') + skill.update_source : '';
    if (currentProjectPath) return `<span class="skill-origin ${kind}" title="${escapeHtml(source || text[kind])}">${text[kind]}</span>`;
    const title = zh ? '修改来源分类' : 'Change skill origin';
    const hint = escapeHtml([source, title].filter(Boolean).join('\n'));
    const name = escapeHtml(skill.filename);
    const choices = [...types, 'auto'].map(key =>
      `<option value="${key}" ${key === kind ? 'selected' : ''}>${text[key]}</option>`).join('');
    return `<label class="skill-origin ${kind}" title="${hint}">
      <select class="skill-origin-select" data-filename="${name}" data-original="${kind}"
        aria-label="${title} · ${name}"${source ? ` aria-description="${escapeHtml(source)}"` : ''}>${choices}</select>
    </label>`;
  }

  function translate() {
    if (!filter) return;
    const text = labels[currentLanguage];
    filter.setAttribute('aria-label', currentLanguage === 'zh' ? '按技能来源筛选' : 'Filter by skill origin');
    const counts = { personal: 0, online: 0, unknown: 0 };
    for (const skill of skills) counts[kindOf(skill)]++;
    for (const option of filter.options) {
      const count = option.value ? counts[option.value] : skills.length;
      option.textContent = text[option.value || 'all'] + (skills.length ? ' · ' + count : '');
    }
  }

  function mount(parent) {
    filter = document.createElement('select');
    filter.id = 'skill-origin-filter';
    filter.className = 'workspace-select';
    for (const value of ['', ...types]) filter.add(new Option('', value));
    filter.onchange = renderSkillsGrid;
    parent.append(filter);
    translate();
    for (const root of [cardsGrid, collectionMembersList, skillDetailMeta]) {
      root.addEventListener('change', save);
    }
  }

  function updateRow(skill) {
    const group = skill.collection?.id && getCollectionDisplaySkill(skill.collection.id);
    if (group) summaries.delete(group);
    const row = group || skill;
    if (selected() && !filterRows([row]).length) {
      renderSkillsGrid();
      return;
    }
    const card = [...cardsGrid.querySelectorAll('.skill-card')].find(item => item.dataset.filename === row.filename);
    const marker = card?.querySelector('.skill-origin');
    if (marker) marker.outerHTML = badge(row);
  }

  async function save(event) {
    const input = event.target;
    if (!input.matches('.skill-origin-select') || input.disabled) return;
    const { filename, original } = input.dataset;
    const library = skillsDirPath.textContent;
    const root = event.currentTarget;
    input.disabled = true;
    let saved = false;
    try {
      const result = await window.pywebview.api.set_skill_origin(filename, input.value);
      if (library !== skillsDirPath.textContent) return;
      if (!result?.ok) throw new Error(result?.error || 'Invalid origin response');
      saved = true;
      let skill = skills.find(item => item.filename === filename);
      if (skill && types.includes(result.origin) && !fetchSkills.inFlight) {
        skill.origin = result.origin;
        translate();
        updateRow(skill);
      } else {
        // A bundle can change the detected origin of several virtual members.
        await fetchSkills({ throwOnError: true });
        if (library !== skillsDirPath.textContent) return;
        if (activeCollectionId) openCollectionModal(activeCollectionId);
        skill = skills.find(item => item.filename === filename);
      }
      if (skill && input.isConnected) input.closest('.skill-origin').outerHTML = badge(skill);
      if (document.activeElement === document.body && !root.closest('[inert]')) {
        const next = [...root.querySelectorAll('.skill-origin-select')].find(item => item.dataset.filename === filename);
        next?.focus({ preventScroll: true });
      }
      showToast(currentLanguage === 'zh' ? '技能来源已更新' : 'Skill origin updated', 'success');
    } catch (error) {
      if (library !== skillsDirPath.textContent) return;
      input.value = original;
      input.disabled = false;
      const zh = currentLanguage === 'zh';
      const reason = saved ? (zh ? '来源已保存，刷新失败' : 'Saved but refresh failed')
        : (zh ? '修改来源失败' : 'Could not change origin');
      showToast(reason + ' · ' + error.message, 'error');
    }
  }

  return { badge, filterRows, orderedMembers, selected, mount, translate };
})();
