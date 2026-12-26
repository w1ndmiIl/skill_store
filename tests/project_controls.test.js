const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '../static/app.js'), 'utf8');
const functions = source.slice(source.indexOf('function clearProjectDragState()'), source.indexOf('function renderProjectsList()'));

function setup(api = {}) {
  const notices = [];
  const a = {path: 'a', name: 'A'};
  const b = {path: 'b', name: 'B'};
  const c = {path: 'c', name: 'C'};
  const selected = new Set(['unsaved-skill']);
  const context = vm.createContext({
    projects: [a, b, c], currentProjectPath: 'b', currentLanguage: 'zh', enabledSkills: selected,
    projectListSaving: false, draggedProjectPath: null,
    renderProjectsList() {}, projectList: {querySelectorAll: () => []},
    fetchProjects() {}, updateStatistics() {},
    document: {getElementById: () => null},
    showToast(message, tone) {notices.push({message, tone});},
    queuePendingSyncSummary() {}, syncBtn: {classList: {add() {}}},
    window: {pywebview: {api}},
  });
  vm.runInContext(functions, context);
  return {context, notices, a, b, c, selected};
}

test('drag reorder saves the requested order while preserving selection and pending skills', async () => {
  let saved;
  const h = setup({async reorder_projects(paths) {saved = [...paths]; return {ok: true};}});
  await h.context.reorderProject('c', 'a', false);
  assert.deepEqual(saved, ['c', 'a', 'b']);
  assert.equal(h.context.projects[2], h.b);
  assert.equal(h.context.currentProjectPath, 'b');
  assert.equal(h.context.enabledSkills, h.selected);
  assert.deepEqual([...h.selected], ['unsaved-skill']);
  assert.equal(h.notices[0].tone, 'success');
});

test('failed order persistence keeps the original order and releases the interaction lock', async () => {
  const h = setup({async reorder_projects() {return {error: 'disk full'};}});
  await h.context.reorderProject('a', 'c', true);
  assert.deepEqual(Array.from(h.context.projects, item => item.path), ['a', 'b', 'c']);
  assert.equal(h.context.projectListSaving, false);
  assert.equal(h.notices[0].tone, 'error');
});

test('a second drag cannot overtake an order that is still saving', async () => {
  let finish, calls = 0;
  const h = setup({reorder_projects() {calls++; return new Promise(resolve => {finish = resolve;});}});
  const pending = h.context.reorderProject('a', 'c', true);
  await h.context.reorderProject('b', 'a', false);
  finish({ok: true});
  await pending;
  assert.equal(calls, 1);
  assert.deepEqual(Array.from(h.context.projects, item => item.path), ['b', 'c', 'a']);
});

test('a project refresh started before reordering cannot restore the old order', async () => {
  let finish;
  const h = setup({get_projects() {return new Promise(resolve => {finish = resolve;});},
    async reorder_projects() {return {ok: true};}});
  vm.runInContext(source.slice(source.indexOf('async function fetchProjects('), source.indexOf('function updateStatistics()')), h.context);
  const pending = h.context.fetchProjects();
  await h.context.reorderProject('c', 'a');
  finish([h.a, h.b, h.c]);
  await pending;
  assert.deepEqual(Array.from(h.context.projects, item => item.path), ['c', 'a', 'b']);
});

function links(overrides = {}) {
  const calls = [];
  const h = setup({
    get_projects() {calls.push('unexpected full scan'); return [];},
    async add_project_via_dialog() {return {name: 'new', path: 'new'};},
    async delete_project(path) {calls.push('unlink ' + path); return {ok: true};},
    async get_project(path) {calls.push('read ' + path); return {path, skills_status: {}, enabled_skills: ['new-skill']};},
    ...overrides
  });
  const control = () => ({classList: {remove() {}, add() {}}, setAttribute() {}, removeAttribute() {}});
  Object.assign(h.context, {
    pendingSyncRequestId: 0, pendingSyncTimer: null, pendingSyncQueued: false, pendingSyncSummary: null,
    hydratingProjectPath: null, projectSelectionDirty: true, clearTimeout() {},
    currentProjectTitle: {}, currentProjectDesc: {}, syncBtn: control(), undoSyncBtn: control(),
    renderCategoryFilterBar() {}, renderSkillsGrid() {}, escapeHtml: s => s, refreshIcons() {},
    locales: {zh: {toastAssocSuccess: 'linked ', toastRemoveSuccess: 'removed', exitProjectMode: 'exit'}},
    showCustomDialog: async () => true,
  });
  h.context.projectList.querySelector = () => null;
  for (const [first, next] of [
    ['function isProjectHydrated(', 'function refreshIcons('],
    ['async function fetchProjects(', 'function updateStatistics()'],
    ['async function handlePickProject()', 'async function handleCreateSkill()'],
    ['function handleSelectProject(', 'function handleToggleSkill('],
    ['async function handleDeleteProject(', 'async function handleSyncSkills()'],
  ]) vm.runInContext(source.slice(source.indexOf(first), source.indexOf(next)), h.context);
  return {...h, calls, unlink: path => h.context.handleDeleteProject({stopPropagation() {}}, path)};
}

test('link shows the new row before its status is ready and selects it exactly once', async () => {
  let resolve;
  const h = links({get_project: path => new Promise(done => {h.calls.push('read ' + path); resolve = done;})});
  await h.context.handlePickProject();
  assert.equal(h.context.projects.at(-1).path, 'new');
  assert.equal(h.context.currentProjectPath, 'new');
  assert.equal(h.context.hydratingProjectPath, 'new');
  assert.deepEqual(h.calls, ['read new']);
  assert.deepEqual(h.notices.map(n => n.message), ['linked new']);
  resolve({path: 'new', name: 'new', enabled_skills: ['demo'], skills_status: {}});
  await new Promise(setImmediate);
  assert.equal(h.context.hydratingProjectPath, null);
  assert.equal(h.context.currentProjectPath, 'new');
  assert.deepEqual([...h.selected], ['demo']);
});

test('unlink never scans the library or discards another project’s unsaved selection', async () => {
  const h = links();
  await h.unlink('a');
  assert.deepEqual(h.calls, ['unlink a']);
  assert.equal(h.context.projects[0], h.b);
  assert.equal(h.context.currentProjectPath, 'b');
  assert.deepEqual([...h.selected], ['unsaved-skill']);
  assert.equal(h.context.projectSelectionDirty, true);
  await h.unlink('b');
  assert.equal(h.context.currentProjectPath, null);
  assert.equal(h.context.projectSelectionDirty, false);
  assert.equal(h.selected.size, 0);
  assert.deepEqual(h.notices.map(n => n.message), ['removed', 'removed']);
  assert.deepEqual(h.calls, ['unlink a', 'unlink b']);
});

test('old scans cannot resurrect removals, drop a linked project, or finish its loading state', async () => {
  let finish, single;
  const h = links({
    get_projects: () => new Promise(resolve => {finish = resolve;}),
    get_project: () => new Promise(resolve => {single = resolve;})
  });
  const background = h.context.fetchProjects();
  await h.unlink('a');
  await h.context.handlePickProject();
  finish([h.a, {...h.b, skills_status: {x: 'synced'}}, h.c]);
  await background;
  assert.deepEqual(Array.from(h.context.projects, p => p.path), ['b', 'c', 'new']);
  assert.equal(h.context.projects[0].skills_status.x, 'synced');
  assert.equal(h.context.hydratingProjectPath, 'new');
  await h.unlink('new');
  single({path: 'new', skills_status: {}, enabled_skills: ['x']});
  await new Promise(setImmediate);
  assert.equal(h.context.currentProjectPath, null);
  assert.equal(h.context.projects.some(p => p.path === 'new'), false);
});

test('cancelled and failed mutations leave rows, selection and order intact', async () => {
  const h = links({add_project_via_dialog: async () => null, delete_project: async () => ({error: 'disk full'})});
  await h.context.handlePickProject();
  assert.equal(h.notices.length, 0);
  await h.unlink('b');
  assert.equal(h.notices[0].tone, 'error');
  assert.equal(h.context.projectListSaving, false);
  assert.equal(h.context.projects[1], h.b);
  assert.equal(h.context.currentProjectPath, 'b');
  assert.deepEqual([...h.selected], ['unsaved-skill']);
});
