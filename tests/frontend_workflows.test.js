const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '../static/app.js'), 'utf8');
function section(start, end) {
  const offset = source.indexOf(start);
  assert.ok(offset >= 0, start);
  const limit = source.indexOf(end, offset + start.length);
  assert.ok(limit > offset, end);
  return source.slice(offset, limit);
}

function harness(extra = {}) {
  let nextTimer = 0;
  const timers = new Map();
  const notices = [];
  const context = vm.createContext({
    console,
    currentProjectPath: 'project',
    currentLanguage: 'en',
    enabledSkills: new Set(['a']),
    pendingSyncSummary: null,
    pendingSyncRequestId: 0,
    pendingSyncTimer: null,
    pendingSyncInFlight: false,
    pendingSyncQueued: false,
    updateStatistics() {},
    setTimeout(callback) { timers.set(++nextTimer, callback); return nextTimer; },
    clearTimeout(id) { timers.delete(id); },
    showToast(message, type) { notices.push({ message, type }); },
    ...extra,
  });
  return {
    context, notices,
    runTimers() {
      const callbacks = [...timers.values()];
      timers.clear();
      callbacks.forEach(callback => callback());
    },
    load(code) { vm.runInContext(code, context); },
  };
}

function deferred() {
  let resolve, reject;
  const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
}
const settle = () => new Promise(resolve => setImmediate(resolve));
const previewCode = section('async function refreshPendingSyncSummary()', 'function updateWorkspaceMode()');

test('rapid changes run one preview at a time and keep only the latest selection', async () => {
  const calls = [];
  const h = harness({ window: { pywebview: { api: {
    preview_sync(project, selection) {
      const request = deferred();
      calls.push({ project, selection: [...selection], ...request });
      return request.promise;
    },
  } } } });
  h.load(previewCode);
  h.context.queuePendingSyncSummary(); h.runTimers();
  h.context.enabledSkills.add('b');
  h.context.queuePendingSyncSummary(); h.runTimers();
  h.context.enabledSkills.delete('a');
  h.context.queuePendingSyncSummary(); h.runTimers();
  assert.equal(calls.length, 1);
  calls[0].resolve({ summary: { add: 99 } }); await settle();
  assert.equal(h.context.pendingSyncSummary, null);
  assert.equal(calls.length, 2);
  assert.deepEqual(calls[1].selection, ['b']);
  calls[1].resolve({ summary: { add: 1 } }); await settle();
  assert.equal(h.context.pendingSyncSummary.add, 1);
  assert.equal(h.context.pendingSyncInFlight, false);
});

test('selection change invalidates a result before the debounce timer fires', async () => {
  const request = deferred();
  const h = harness({ window: { pywebview: { api: { preview_sync: () => request.promise } } } });
  h.load(previewCode);
  h.context.queuePendingSyncSummary(); h.runTimers();
  h.context.enabledSkills.add('b'); h.context.queuePendingSyncSummary();
  request.resolve({ summary: { add: 99 } }); await settle();
  assert.equal(h.context.pendingSyncSummary, null);
  assert.equal(h.context.pendingSyncInFlight, false);
});

test('a failed old preview still lets the latest project finish', async () => {
  const calls = [];
  const h = harness({ window: { pywebview: { api: {
    preview_sync(project) {
      const request = deferred(); calls.push({ project, ...request }); return request.promise;
    },
  } } } });
  h.load(previewCode);
  h.context.queuePendingSyncSummary(); h.runTimers();
  h.context.currentProjectPath = 'other';
  h.context.queuePendingSyncSummary(); h.runTimers();
  calls[0].reject(new Error('read failed')); await settle();
  assert.equal(calls.length, 2);
  assert.equal(calls[1].project, 'other');
  calls[1].resolve({ summary: { modify: 2 } }); await settle();
  assert.equal(h.context.pendingSyncSummary.modify, 2);
  assert.equal(h.context.pendingSyncInFlight, false);
});

test('leaving project mode suppresses old results and queued work', async () => {
  const request = deferred(); let calls = 0;
  const h = harness({ window: { pywebview: { api: {
    preview_sync() { calls++; return request.promise; },
  } } } });
  h.load(previewCode);
  h.context.queuePendingSyncSummary(); h.runTimers();
  h.context.queuePendingSyncSummary(); h.runTimers();
  h.context.currentProjectPath = null;
  request.resolve({ summary: { add: 1 } }); await settle();
  assert.equal(h.context.pendingSyncSummary, null);
  assert.equal(calls, 1);
});

function row(filename) {
  const status = { innerHTML: 'original' };
  const toggle = { checked: false, indeterminate: false };
  return {
    dataset: { filename }, status, toggle,
    querySelector(selector) {
      return selector === '.skill-row-status' ? status : toggle;
    },
  };
}

test('selection updates preserve row and checkbox identity, including collection partial state', () => {
  const a = { filename: 'a' }, b = { filename: 'b' };
  const member = filename => ({ filename, collection: { effective_enabled: true } });
  const collection = { filename: '@collection:kit', is_collection: true, collection_members: [member('c'), member('d')] };
  const rows = [row('a'), row('b'), row('@collection:kit')];
  const focusedCheckbox = rows[0].toggle;
  const messages = new Proxy({}, { get: (_target, key) => key });
  const h = harness({
    enabledSkills: new Set(),
    projects: [{ path: 'project', skills_status: { a: 'synced' }, managed_skills: ['a'] }],
    locales: { en: messages },
    escapeHtml: value => value,
    cardsGrid: { querySelectorAll: () => rows },
    displaySkillsByFilename: new Map([a, b, collection].map(skill => [skill.filename, skill])),
    syncBtn: { classList: { add() {} } },
    queuePendingSyncSummary() {},
    renderSkillsGrid() { throw new Error('Must not rebuild the list'); },
  });
  h.load(section('function resolveCollectionProjectState(', 'function renderSkillsGrid()'));
  h.load(section('function resolveCollectionMemberProjectState(', 'function openCollectionModal('));
  h.load(section('function handleToggleSkill(', 'function getCollectionDisplaySkill('));
  h.context.handleToggleSkill('a', true);
  assert.equal(rows[0].toggle, focusedCheckbox);
  assert.equal(focusedCheckbox.checked, true);
  assert.match(rows[0].status.innerHTML, /statusSynced/);
  assert.equal(rows[1].status.innerHTML, 'original');
  h.context.handleToggleSkill('a', false);
  assert.match(rows[0].status.innerHTML, /statusPendingUnmount/);
  h.context.handleToggleSkill('c', true);
  assert.equal(rows[2].toggle.indeterminate, true);
  assert.match(rows[2].status.innerHTML, /statusPartiallyEnabled/);
  h.context.handleToggleCollectionMount(collection, true);
  assert.equal(rows[2].toggle.indeterminate, false);
  assert.equal(rows[2].toggle.checked, true);
  h.context.handleToggleCollectionMount(collection, false);
  assert.equal(rows[2].toggle.checked, false);
  assert.equal(rows[2].toggle.indeterminate, false);
});

function refreshHarness(api) {
  const h = harness({
    window: { pywebview: { api } },
    document: { querySelector: () => null },
    locales: { en: { toastLoadFail: 'Load failed: ', toastProjectFail: 'Project failed: ', toastRefreshSuccess: 'refreshed' } },
    skills: [{ filename: 'old' }], projects: [{ path: 'project' }],
    renderCategoryFilterBar() {}, renderSkillsGrid() {}, renderProjectsList() {},
    _loadProjectState() {},
  });
  h.load(section('async function fetchSkills(', 'function updateStatistics()'));
  h.load(section('async function handleRefreshSkills()', '// Settings Modal Handlers'));
  return h;
}

test('refresh failures show one failure and never a success notice', async () => {
  for (const failure of ['skills', 'projects']) {
    const h = refreshHarness({
      async get_skills() { if (failure === 'skills') throw new Error('disk'); return []; },
      async get_projects() { if (failure === 'projects') throw new Error('disk'); return []; },
    });
    await h.context.handleRefreshSkills();
    assert.equal(h.notices.length, 1);
    assert.equal(h.notices[0].type, 'error');
  }
});

test('malformed refresh responses retain existing data and report failure', async () => {
  const h = refreshHarness({ async get_skills() { return { error: 'unavailable' }; } });
  assert.equal(await h.context.fetchSkills(), false);
  assert.equal(h.context.skills[0].filename, 'old');
  assert.equal(h.notices[0].type, 'error');
});

test('successful refresh replaces data and emits success', async () => {
  const h = refreshHarness({
    async get_skills() { return [{ filename: 'new' }]; },
    async get_projects() { return [{ path: 'project' }]; },
  });
  await h.context.handleRefreshSkills();
  assert.equal(h.context.skills[0].filename, 'new');
  assert.deepEqual(h.notices, [{ message: 'refreshed', type: 'success' }]);
});

test('late skill and project refreshes cannot replace newer state or show stale errors', async () => {
  for (const kind of ['skills', 'projects']) {
    const first = deferred(), second = deferred(); let calls = 0;
    const api = {[kind === 'skills' ? 'get_skills' : 'get_projects']: () => (++calls === 1 ? first.promise : second.promise)};
    const h = refreshHarness(api);
    const refresh = kind === 'skills' ? h.context.fetchSkills : h.context.fetchProjects;
    const a = refresh(), b = refresh();
    second.resolve(kind === 'skills' ? [{filename: 'new'}] : [{path: 'new'}]); await b;
    first.resolve(kind === 'skills' ? [{filename: 'old'}] : [{path: 'old'}]);
    assert.equal(await a, false);
    assert.equal(h.context[kind][0][kind === 'skills' ? 'filename' : 'path'], 'new');
    const old = deferred(); calls = 0;
    api[kind === 'skills' ? 'get_skills' : 'get_projects'] = () => (++calls === 1 ? old.promise : Promise.resolve([]));
    const c = refresh(), d = refresh(); await d;
    old.reject(new Error('stale failure')); await c;
    assert.equal(h.notices.length, 0);
  }
});

test('changing library identity invalidates an old list request', async () => {
  const request = deferred();
  const h = refreshHarness({get_skills: () => request.promise});
  h.context.skillsDirPath = {textContent: 'A'};
  const load = h.context.fetchSkills();
  h.context.skillsDirPath.textContent = 'B';
  request.resolve([{filename: 'from-A'}]);
  assert.equal(await load, false);
  assert.equal(h.context.skills[0].filename, 'old');
});

test('single-project refresh keeps unrelated project identity', async () => {
  const untouched = {path: 'other'};
  const h = refreshHarness({async get_project(path) {return {path, managed_skills: ['demo']};}});
  h.context.projects = [{path: 'project'}, untouched];
  assert.equal(await h.context.fetchProjects({projectPath: 'project'}), true);
  assert.equal(h.context.projects[1], untouched);
  assert.equal(h.context.projects[0].managed_skills[0], 'demo');
});

test('settings directory pickers stage choices and cancellation leaves backend library unchanged', async () => {
  const flags = [];
  const h = harness({
    settingsSkillsDir: {value: 'A'}, settingsScanDir: {value: 'old-scan'}, settingsModal: {},
    locales: {en: {toastPathUpdate: 'path'}}, deactivateModal() {},
    window: {pywebview: {api: {
      async change_skills_dir(apply) {flags.push(apply); return {skills_dir: 'B'};},
      async pick_default_scan_dir(apply) {flags.push(apply); return {default_scan_dir: 'new-scan'};},
    }}},
  });
  h.load(section('function closeSettingsModal()', 'async function handleSaveSettings()'));
  await h.context.handleSettingsPickSkillsDir();
  await h.context.handleSettingsPickScanDir();
  h.context.closeSettingsModal();
  assert.deepEqual(flags, [false, false]);
  assert.equal(h.context.settingsSkillsDir.value, 'B');
});

test('a second sync plan change never produces a success notice', async () => {
  let calls = 0;
  const preview = {plan_token: 'one', summary: {add: 1, adopt: 0, modify: 0, delete: 0, preserve: 0}, has_conflicts: false};
  const h = harness({
    locales: {en: new Proxy({}, {get: (_t, key) => key})},
    syncBtn: {innerHTML: 'Sync', setAttribute() {}, removeAttribute() {}, classList: {contains: () => true, add() {}, remove() {}}},
    lucide: {createIcons() {}}, buildSyncReview: p => p, showStructuredReview: async () => true,
    queuePendingSyncSummary() {},
    saveSyncResult() {throw new Error('Unapplied result cannot be saved');},
    window: {pywebview: {api: {
      async preview_sync() {return preview;},
      async sync_skills() {calls++; return {requires_confirmation: true, error: '', preview: {...preview, plan_token: String(calls)}};},
    }}},
  });
  h.load(section('async function handleSyncSkills()', 'function formatImportPreview('));
  await h.context.handleSyncSkills();
  assert.equal(calls, 2);
  assert.equal(h.notices.some(n => n.type === 'success'), false);
  assert.equal(h.notices[0].type, 'error');
});

test('selecting an unhydrated project waits for hydration and then loads mounted skills', async () => {
  const project = { name: 'demo-app', path: 'D:/examples/demo-app' };
  const fullProjects = deferred();
  const singleProject = deferred();
  const previews = [];
  let gridRenders = 0;
  let statsUpdates = 0;
  const noopEl = () => ({
    textContent: '', innerHTML: '', disabled: false, hidden: false,
    style: {}, classList: { add() {}, remove() {}, toggle() {} },
    setAttribute() {}, removeAttribute() {},
  });
  const h = harness({
    currentProjectPath: null,
    hydratingProjectPath: null,
    projectSelectionDirty: false,
    projects: [{ ...project }],
    locales: { en: new Proxy({}, { get: (_t, key) => key }) },
    currentProjectTitle: noopEl(),
    currentProjectDesc: noopEl(),
    syncBtn: noopEl(),
    undoSyncBtn: noopEl(),
    toolbarStats: noopEl(),
    syncBarSummary: noopEl(),
    escapeHtml: v => String(v ?? ''),
    renderProjectsList() {},
    renderCategoryFilterBar() {},
    renderSkillsGrid() { gridRenders++; },
    updateSkillSelectionRows() {},
    updateStatistics() { statsUpdates++; },
    refreshIcons() {},
    window: {
      pywebview: {
        api: {
          get_projects: () => fullProjects.promise,
          get_project: () => singleProject.promise,
          preview_sync: async (project, selection) => {
            previews.push({ project, selection: [...selection] });
            return { summary: { add: 0, adopt: 0, modify: 0, delete: 0 } };
          },
        },
      },
    },
  });
  h.load(section('function isProjectHydrated(', 'function refreshIcons('));
  h.load(section('async function fetchProjects(', 'function updateStatistics()'));
  h.load(section('async function refreshPendingSyncSummary()', 'function updateWorkspaceMode()'));
  h.load(section('function handleSelectProject(', 'function getCollectionDisplaySkill('));

  const bgProjects = h.context.fetchProjects();
  h.context.handleSelectProject(project.path);
  h.runTimers();
  await settle();
  assert.equal(h.context.hydratingProjectPath, project.path);
  assert.equal(previews.length, 0);

  singleProject.resolve({
    ...project,
    enabled_skills: ['handoff', 'demo-server'],
    skills_status: { handoff: 'synced', 'demo-server': 'synced' },
    can_undo_sync: true,
  });
  await settle();
  h.runTimers();
  await settle();
  assert.equal(h.context.hydratingProjectPath, null);
  assert.deepEqual([...h.context.enabledSkills], ['handoff', 'demo-server']);
  assert.ok(gridRenders >= 2);
  assert.ok(statsUpdates >= 2);
  assert.equal(previews.length, 1);
  assert.deepEqual(previews[0].selection, ['handoff', 'demo-server']);

  h.context.handleToggleSkill('extra', true);
  assert.equal(h.context.projectSelectionDirty, true);
  fullProjects.resolve([{
    ...project,
    enabled_skills: ['handoff', 'demo-server'],
    skills_status: { handoff: 'synced', 'demo-server': 'synced' },
  }]);
  await bgProjects;
  assert.equal(h.context.enabledSkills.has('extra'), true);
});

test('buildDisplaySkills caches unchanged inputs and invalidates on state change', () => {
  const displayCode = section('function buildDisplaySkills()', 'function getCardFilename(');
  const h = harness({
    skills: [{ filename: 'alpha.md', title: 'Alpha', description: 'First', tags: ['Git'] }],
    projects: [{ path: 'project', skills_status: { 'alpha.md': 'synced' } }],
    currentProjectPath: null,
    globalSkillTargetOptions: [],
    displaySkillsByFilename: new Map(),
    resolveCollectionDisplayMetadata: (_p, id) => ({ title: id, description: id, display_title: id, display_description: id }),
  });
  h.load(displayCode);
  const first = h.context.buildDisplaySkills();
  const second = h.context.buildDisplaySkills();
  assert.equal(first, second);
  assert.match(first[0]._searchText, /alpha\.md/);
  h.context.currentLanguage = 'zh';
  const third = h.context.buildDisplaySkills();
  assert.notEqual(third, first);
});

test('the project summary uses the compact bridge response when available', async () => {
  const calls = [];
  const h = harness({ window: { pywebview: { api: {
    preview_sync_summary(project, selection) {
      calls.push([project, ...selection]);
      return { summary: { modify: 9 }, skill_summary: { delete: 3 } };
    },
    preview_sync() { throw new Error('Unexpected full preview'); },
  } } } });
  h.load(previewCode);
  await h.context.refreshPendingSyncSummary();
  assert.deepEqual(calls, [['project', 'a']]);
  assert.equal(h.context.pendingSyncSummary.modify, 9);
  assert.equal(h.context.pendingSyncSummary.removed_skill_count, 3);
});

test('switching projects reuses collection search text and replaces only project-specific rows', () => {
  const members = Array.from({ length: 1000 }, (_, i) => ({
    filename: 'child-' + i, collection: { id: 'tools', title: 'Kit' }, modified_at: i
  }));
  const h = harness({
    skills: members, globalSkillTargetOptions: [], displaySkillsByFilename: new Map(),
    projects: [{ path: 'project', project_skills: [{ filename: 'project-only' }] },
      { path: 'other', project_rules: { filename: 'rules', project_rules: true } }],
  });
  h.load(section('function resolveCollectionDisplayMetadata(', 'function getCardFilename('));
  const c = h.context;
  const kit = c.buildDisplaySkills()[0];
  assert.match(kit._searchText, /child-999/);
  assert.equal(kit.modified_at, 999);
  c.currentProjectPath = 'other';
  assert.equal(c.buildDisplaySkills()[1], kit);
  assert.deepEqual([...c.displaySkillsByFilename.keys()], ['rules', '@collection:tools']);
  c.currentProjectPath = null;
  assert.equal(c.buildDisplaySkills()[0], kit);
  assert.equal(c.buildDisplaySkills().length, 1);
  c.globalSkillTargetOptions = [{ id: 'new-target' }];
  assert.equal(c.buildDisplaySkills()[0].global_target_states[0].id, 'new-target');
  c.skills = members.slice(0, 5);
  assert.doesNotMatch(c.buildDisplaySkills()[0]._searchText, /child-999/);
});

test('large collections render in batches, support keyboard loading and ignore stale observers', () => {
  let rendered = [], observer, more, focused;
  const list = {
    replaceChildren() { rendered = []; },
    append(item) { if (item.type === 'button') more = item; },
  };
  const document = {
    createElement(tag) {
      if (tag === 'button') return { remove() { more = null; } };
      return { content: { querySelector: () => ({ focus() { focused = true; } }) } };
    }
  };
  const h = harness({
    activeCollectionId: 'tools', collectionModal: {}, collectionMembersList: list, document,
    IntersectionObserver: class {
      constructor(callback) { this.next = () => callback([{ isIntersecting: true }]); }
      observe() { observer = this; }
      disconnect() { this.disconnected = true; }
    },
    deactivateModal() {}, refreshIcons(root) { assert.ok(root); },
  });
  h.load(section('function renderCollectionMembers(', '// COLLECTION_PROJECT_MEMBER_TOGGLE_START'));
  const members = Array.from({ length: 250 }, (_, i) => i);
  h.context.renderCollectionMembers(members, false, item => rendered.push(item));
  const firstBatch = rendered.length;
  assert.ok(firstBatch > 0 && firstBatch <= 100);
  observer.next();
  assert.equal(rendered.length, 2 * firstBatch);
  h.context.closeCollectionModal();
  assert.ok(observer.disconnected);
  const stale = observer;
  h.context.IntersectionObserver = undefined;
  h.context.renderCollectionMembers(members, false, item => rendered.push(item));
  stale.next();
  assert.equal(rendered.length, firstBatch);
  document.activeElement = more;
  for (let i = 0; more && i < 250; i++) more.onclick();
  assert.equal(focused, true);
  assert.deepEqual(rendered, members);
  assert.equal(more, null);
});

test('a project member toggle preserves focus, marks the selection dirty and patches only its row', () => {
  let change, enabled, updated;
  const label = {};
  const row = { classList: { toggle(_key, value) { enabled = value; } }, querySelector: () => label };
  const h = harness({
    collectionMembersList: { addEventListener(_event, handler) { change = handler; } },
    activeCollectionId: 'tools', projectSelectionDirty: false,
    getCollectionDisplaySkill: () => ({
      filename: '@collection:tools',
      collection_members: [{ filename: 'child', collection: { effective_enabled: true } }]
    }),
    updateSkillSelectionRows(names) { updated = [...names]; },
    openCollectionModal() { throw new Error('The focused checkbox should survive'); },
    syncBtn: { classList: { add() {} } }, queuePendingSyncSummary() {},
  });
  h.load(section('function resolveCollectionMemberProjectState(', 'function openCollectionModal('));
  h.load(section('// COLLECTION_PROJECT_MEMBER_TOGGLE_START', '// COLLECTION_PROJECT_MEMBER_TOGGLE_END'));
  const target = { matches: () => true, dataset: { filename: 'child' }, closest: () => row, checked: true };
  change({ target });
  assert.equal(enabled, true);
  assert.equal(label.textContent, 'Enabled here');
  assert.equal(h.context.projectSelectionDirty, true);
  assert.deepEqual(updated, ['@collection:tools']);
  target.checked = false;
  change({ target });
  assert.equal(enabled, false);
  assert.equal(label.textContent, 'Disabled here');
  assert.equal(h.context.enabledSkills.has('child'), false);
});

test('availability writes patch only the affected collection and preserve controller choices', async () => {
  let change;
  const members = ['tools', 'child', 'offscreen'].map(filename => ({
    filename, collection: { controller: 'tools', controller_enabled: true,
      is_controller: filename === 'tools', enabled: true, effective_enabled: true }
  }));
  const group = { filename: '@collection:tools', collection_id: 'tools', collection_members: members };
  const rows = members.slice(0, 2).map(member => {
    const toggle = { dataset: {filename: member.filename}, checked: true, matches: () => true };
    const state = {};
    return { toggle, state, dataset: toggle.dataset, classList: { toggle() {} },
      querySelector: selector => selector === '.collection-member-state' ? state : toggle };
  });
  const writes = [];
  const h = harness({
    currentProjectPath: null, activeCollectionId: 'tools', skillsDirPath: {textContent: 'lib'},
    collectionMembersList: {
      addEventListener(_event, handler) { change = handler; },
      querySelectorAll: () => rows,
    },
    getCollectionDisplaySkill: () => group,
    window: { pywebview: { api: {
      set_collection_member_enabled(id, filename, enabled) {
        const request = deferred();
        writes.push({id, filename, enabled, ...request});
        return request.promise;
      }
    } } },
    fetchSkills() { assert.fail('No whole-library read is needed'); },
    openCollectionModal() { assert.fail('The modal should not be rebuilt'); },
  });
  h.load(section('function collectionAvailability(', 'function openCollectionModal('));
  h.load(section('// COLLECTION_AVAILABILITY_TOGGLE_START', '// COLLECTION_AVAILABILITY_TOGGLE_END'));
  rows[0].toggle.checked = false;
  const pause = change({target: rows[0].toggle});
  await settle();
  writes[0].resolve({filename: 'tools', controller: 'tools', enabled_members: ['child', 'offscreen']});
  await pause;
  assert.equal(group.collection_enabled_count, 0);
  assert.equal(group.collection_configured_count, 2);
  assert.equal(rows[1].toggle.disabled, true);
  assert.equal(rows[1].toggle.checked, true);
  assert.equal(rows[1].state.textContent, 'Choice preserved');
  assert.equal(members[2].collection.effective_enabled, false);

  rows[0].toggle.checked = true;
  const resume = change({target: rows[0].toggle});
  await settle();
  writes[1].resolve({filename: 'tools', controller: 'tools', enabled_members: ['tools', 'child', 'offscreen']});
  await resume;
  assert.equal(rows[1].toggle.disabled, false);
  assert.equal(members[2].collection.effective_enabled, true);
  assert.equal(group.collection_enabled_count, 3);
  assert.equal(h.notices.some(notice => notice.type === 'error'), false);
});
