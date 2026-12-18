// Each form is bound to one registered project and one version of AGENTS.md.
const projectProfile = (() => {
  const el = id => document.getElementById('profile-' + id);
  const modal = document.getElementById('project-profile-modal');
  const fields = el('fields'), output = el('output'), status = el('status');
  const edit = el('edit'), preview = el('preview'), save = el('save'), reload = el('reload');
  let active = null;

  function controls() {
    return [
      ['overview', 'book-open', uiText('项目说明', 'Project overview'),
        uiText('这个项目解决什么问题？主要功能和范围是什么？', 'What does this project do? Describe its scope and main features.')],
      ['environment', 'folder-tree', uiText('目录与环境', 'Directories and environment'),
        uiText('例如：在 src 目录修改源码，使用项目内的 .venv。', 'Example: Edit source in src and use the project .venv.')],
      ['run', 'terminal', uiText('运行与调试', 'Run and debug'),
        uiText('如何启动开发环境？可填写命令和所需参数。', 'How do you start the development environment? Include commands and arguments.')],
      ['verify', 'list-checks', uiText('测试与验收', 'Tests and acceptance'),
        uiText('需要运行哪些检查？怎样判断修改已完成？', 'Which checks must pass? How should changes be verified?')],
      ['limits', 'shield-check', uiText('修改限制', 'Editing constraints'),
        uiText('例如：保留用户数据，未经确认不要修改生产配置。', 'Example: Preserve user data and ask before changing production settings.')],
      ['delivery', 'package-check', uiText('交付要求', 'Delivery requirements'),
        uiText('交付哪些文件？如何打包、更新或提交代码？', 'What should be delivered? Describe packaging, updates or commit rules.')]
    ];
  }

  function values(state) {
    return Object.fromEntries(Object.entries(state.inputs).map(([key, input]) => [key, input.value]));
  }

  function dirty(state) {
    return state.ready && Object.entries(state.inputs).some(([key, input]) => input.value !== state.original[key]);
  }

  function message(text, error = false) {
    status.textContent = text;
    status.classList.toggle('error', error);
  }

  function update(state) {
    const disabled = !state.ready || state.busy;
    for (const input of Object.values(state.inputs)) input.disabled = disabled;
    edit.disabled = preview.disabled = disabled;
    const blank = !state.configured && !Object.values(state.inputs).some(input => input.value.trim());
    save.disabled = disabled || blank || !dirty(state) || !reload.hidden;
    reload.disabled = state.busy;
    el('close').disabled = state.saving;
  }

  function showPreview(visible) {
    fields.hidden = visible;
    output.hidden = !visible;
    edit.classList.toggle('active', !visible);
    preview.classList.toggle('active', visible);
    edit.setAttribute('aria-pressed', String(!visible));
    preview.setAttribute('aria-pressed', String(visible));
  }

  function populate(state, data) {
    state.version = data.version;
    state.original = data.fields;
    state.configured = data.status === 'configured';
    for (const [key, input] of Object.entries(state.inputs)) input.value = data.fields[key];
    state.ready = true;
    el('note').textContent = data.has_manual
      ? uiText('已有手写规约会保留，可在预览中对照。', 'Existing manual rules are preserved. Review them in Preview.')
      : uiText('各项选填，支持 Markdown。留空的栏目不会写入。', 'All fields are optional. Markdown is supported. Empty sections are omitted.');
    message(uiText('仅更新本项目的 AGENTS.md，保留手写内容和技能索引。',
      'Only this project’s AGENTS.md is updated. Manual text and the Skill index stay intact.'));
    reload.hidden = true;
    showPreview(false);
    fields.scrollTop = 0;
  }

  async function open(project) {
    if (!project || active) return;
    const state = { project, inputs: {}, busy: true, saving: false, ready: false };
    active = state;
    const name = projects.find(item => item.path === project)?.name || project;
    el('title').textContent = uiText('项目配置', 'Project settings') + ' · ' + name;
    el('path').textContent = el('path').title = project;
    el('close').setAttribute('aria-label', uiText('关闭项目配置', 'Close project settings'));
    el('edit-label').textContent = uiText('填写配置', 'Settings');
    el('preview-label').textContent = uiText('预览 AGENTS.md', 'Preview AGENTS.md');
    el('reload-label').textContent = uiText('重新载入', 'Reload');
    reload.hidden = true;
    el('save-label').textContent = uiText('保存并生成规约', 'Save and generate rules');
    el('note').textContent = '';
    output.replaceChildren();
    fields.replaceChildren();
    for (const [key, icon, title, hint] of controls()) {
      const label = document.createElement('label');
      label.innerHTML = '<span><i aria-hidden="true" data-lucide="' + icon + '"></i>' + title + '</span>';
      const input = document.createElement('textarea');
      input.id = 'profile-' + key;
      input.placeholder = hint;
      input.spellcheck = false;
      input.rows = 4;
      label.append(input);
      fields.append(label);
      state.inputs[key] = input;
    }
    showPreview(false);
    message(uiText('读取项目配置…', 'Loading project settings…'));
    update(state);
    refreshIcons(modal);
    activateModal(modal);
    try {
      const data = await window.pywebview.api.get_project_profile(project);
      if (active !== state) return;
      if (data.error) throw new Error(data.error);
      populate(state, data);
    } catch (error) {
      if (active === state) message(error.message, true);
    } finally {
      if (active === state) {
        state.busy = false;
        update(state);
        if (state.ready) state.inputs.overview.focus();
      }
    }
  }

  async function close() {
    const state = active;
    if (!state || state.saving) return;
    if (dirty(state) && !await showCustomDialog({
      title: uiText('放弃未保存的项目配置？', 'Discard unsaved project settings?'),
      message: uiText('关闭后会丢失本次填写的内容，项目文件保持原样。', 'Closing discards your edits. The project file will remain unchanged.'),
      confirmText: uiText('放弃修改', 'Discard')
    })) return;
    if (active !== state) return;
    active = null;
    deactivateModal(modal);
  }

  async function submit(write) {
    const state = active;
    if (!state?.ready || state.busy || (write && save.disabled)) return;
    const data = values(state);
    const empty = !Object.values(data).some(value => value.trim());
    if (write && empty && state.configured && !await showCustomDialog({
      title: uiText('清空本项目配置？', 'Clear this project’s settings?'),
      message: uiText('只移除表单生成的规约。手写内容和技能索引会保留。', 'Only form-generated rules will be removed. Manual text and the Skill index will remain.'),
      confirmText: uiText('清空配置', 'Clear settings')
    })) return;
    if (active !== state) return;
    state.busy = true;
    state.saving = write;
    update(state);
    message(write ? uiText('正在保存…', 'Saving…') : uiText('正在生成预览…', 'Preparing preview…'));
    try {
      const api = window.pywebview.api;
      const result = write
        ? await api.save_project_profile(state.project, data, state.version)
        : await api.preview_project_profile(state.project, data, state.version);
      if (active !== state) return;
      if (result.conflict) reload.hidden = false;
      if (result.error) throw new Error(result.error);
      if (write) {
        active = null;
        deactivateModal(modal);
        showToast(empty ? uiText('项目配置已清空', 'Project settings cleared')
          : uiText('项目规约已保存到 AGENTS.md', 'Project rules saved to AGENTS.md'), 'success');
        await refreshProjectRulesState(state.project);
      } else {
        output.innerHTML = result.content.trim() ? renderMarkdown(result.content) : '';
        if (!result.content.trim()) output.textContent = uiText('填写任意一项即可生成项目规约。', 'Fill in a field to generate project rules.');
        showPreview(true);
        output.scrollTop = 0;
        message(uiText('预览包含保存后的完整文件。', 'Preview of the complete file after saving.'));
      }
    } catch (error) {
      if (active === state) message(error.message, true);
    } finally {
      if (active === state) {
        state.busy = state.saving = false;
        update(state);
      }
    }
  }

  reload.onclick = async () => {
    const state = active;
    if (!state || state.busy) return;
    state.busy = true;
    update(state);
    try {
      const data = await window.pywebview.api.get_project_profile(state.project);
      if (active !== state) return;
      if (data.error) throw new Error(data.error);
      const changed = Object.keys(state.original).some(key => data.fields[key] !== state.original[key]);
      if (changed && dirty(state) && !await showCustomDialog({
        title: uiText('载入磁盘上的项目配置？', 'Load settings from disk?'),
        message: uiText('表单内容也已在外部修改。重新载入会替换当前未保存的输入。', 'The form was also edited externally. Reloading will replace your unsaved input.'),
        confirmText: uiText('替换并载入', 'Replace and reload')
      })) return;
      if (active !== state) return;
      const local = values(state);
      populate(state, data);
      if (!changed) {
        for (const key of Object.keys(local)) state.inputs[key].value = local[key];
        message(uiText('已载入最新文件并保留输入，请重新预览。', 'Latest file loaded. Your input was preserved. Preview again.'));
      }
    } catch (error) {
      if (active === state) message(error.message, true);
    } finally {
      if (active === state) {
        state.busy = false;
        update(state);
      }
    }
  };
  fields.oninput = () => {
    if (!active?.ready) return;
    if (reload.hidden) message(dirty(active) ? uiText('未保存 · Ctrl + S 保存', 'Unsaved · Ctrl + S to save') : '');
    update(active);
  };
  el('close').onclick = close;
  edit.onclick = () => { showPreview(false); fields.oninput(); };
  preview.onclick = () => submit(false);
  save.onclick = () => submit(true);
  modal.addEventListener('keydown', event => {
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 's') {
      event.preventDefault();
      if (!document.getElementById('dialog-modal').classList.contains('active')) submit(true);
    }
  });
  return { open, close };
})();
