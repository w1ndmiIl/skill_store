const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '../static/skill-updates.js'), 'utf8');

function controls(rows = []) {
  const nodes = new Map();
  function element() {
    return {
      value: '', children: [], hidden: false, scrollTop: 0, dataset: {},
      classList: { contains: () => true, toggle() {} },
      setAttribute() {}, focus() {},
      replaceChildren(...items) { this.children = items; },
      append(...items) { this.children.push(...items); },
      querySelector(selector) { return this[selector] ||= element(); },
    };
  }
  function get(id) {
    if (!nodes.has(id)) nodes.set(id, element());
    return nodes.get(id);
  }
  const calls = [];
  const notices = [];
  const state = { items: rows, checked_at: 1000, updated: [] };
  const api = {
    get_skill_updates: async () => { calls.push('local'); return state; },
    check_skill_updates: async auto => {
      calls.push(auto ? 'daily' : 'manual');
      return { ...state, checked: true, new_pending: !!state.new_pending };
    },
    apply_skill_updates: async selection => { calls.push(selection.map(row => row.name).join(',')); return state; },
  };
  const vmContext = vm.createContext({
    currentLanguage: 'zh', document: { getElementById: get, createElement: element },
    window: { pywebview: { api } }, setTimeout() {}, clearTimeout() {}, escapeHtml: String,
    showToast: message => notices.push(message), showCustomDialog: async () => false,
  });
  const control = vm.runInContext(source + '\nskillUpdates;', vmContext);
  return { control, state, get, calls, notices, api };
}

function row(name, warnings = []) {
  return { name, url: 'https://github.com/example/demo', pending: {
    token: 'ok', added: 1, removed: 0, modified: 0, warnings, conflicts: [], paths: ['SKILL.md'],
  } };
}

test('turning off automatic checks reads only local status even when silent installs are enabled', async () => {
  const { control, get, calls } = controls([row('ready')]);
  control.configure({ skills_dir: 'test', auto_check_updates: false, silent_updates: true });
  await control.start();
  control.loadPreferences();
  assert.deepEqual(calls, ['local']);
  assert.equal(get('settings-auto-check').checked, false);
  assert.equal(get('settings-silent').checked, true);
  assert.equal(get('settings-update-sync').checked, false);
  assert.equal(get('updates-check').querySelector('span').textContent, '检查并更新');
  await get('updates-check').onclick();
  assert.deepEqual(calls, ['local', 'manual']);
});

test('bulk selection skips flagged changes and respects search', async () => {
  const { control, get, calls } = controls([
    row('paper'), row('paper-local', ['conflict']), row('paper-paid', ['paid']), row('other'),
  ]);
  await control.start();
  get('updates-search').value = 'paper';
  get('updates-search').oninput();
  get('updates-select').onclick();
  await get('updates-apply').onclick();
  assert.deepEqual(calls, ['daily', 'paper']);
});

test('canceling the explicit review leaves local edits untouched', async () => {
  const { control, get, calls } = controls([row('edited', ['conflict'])]);
  await control.start();
  const box = get('updates-list').children[0].querySelector('input');
  box.checked = true;
  box.onchange();
  await get('updates-apply').onclick();
  assert.deepEqual(calls, ['daily']);
});

test('a pending update keeps its badge without another notification every day', async () => {
  const { control, state, get, notices } = controls([row('update')]);
  state.new_pending = true;
  await control.start();
  state.new_pending = false;
  await control.start();
  assert.equal(notices.length, 1);
  assert.equal(get('update-badge').hidden, false);
  assert.equal(get('update-badge').textContent, 1);
});

test('large update lists render in pages and search all rows', async () => {
  const { control, get } = controls(Array.from({ length: 10000 }, (_, i) => ({ name: 'tool-' + i })));
  await control.start();
  assert.equal(get('updates-list').children.length, 60);
  get('updates-search').value = 'tool-9999';
  get('updates-search').oninput();
  assert.equal(get('updates-list').children.length, 1);
  assert.match(get('updates-list').children[0].innerHTML, /tool-9999/);
});
