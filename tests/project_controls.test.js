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
    projectOrderSaving: false, draggedProjectPath: null,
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
  assert.equal(h.context.projectOrderSaving, false);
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
