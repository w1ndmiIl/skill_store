const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const path = require('node:path');
const source = fs.readFileSync(path.join(__dirname, '../static/project-profile.js'), 'utf8');
const blank = {overview: '', environment: '', run: '', verify: '', limits: '', delivery: ''};

function harness(api, confirm = true) {
  const elements = new Map();
  const element = () => ({
    value: '', hidden: false, children: [], classList: {toggle() {}, contains() {return false;}},
    setAttribute() {}, focus() {}, addEventListener() {}, append(child) {this.children.push(child);},
    replaceChildren() {this.children = [];}
  });
  const el = id => {
    if (!elements.has(id)) elements.set(id, element());
    return elements.get(id);
  };
  const refreshes = [];
  const context = vm.createContext({
    window: {pywebview: {api}},
    document: {getElementById: el, createElement: element}, projects: [],
    activateModal(m) {m.open = true;}, deactivateModal(m) {m.open = false;},
    refreshIcons() {}, showToast() {}, uiText: zh => zh, renderMarkdown: text => text,
    refreshProjectRulesState: project => refreshes.push(project), showCustomDialog: async () => confirm
  });
  vm.runInContext(source, context);
  const form = vm.runInContext('projectProfile', context);
  const field = index => el('profile-fields').children[index].children[0];
  return {form, field, el, refreshes};
}

test('the form previews without saving, then saves only the selected project and version', async () => {
  const writes = [];
  const h = harness({
    get_project_profile: async () => ({version: 'a', fields: blank}),
    preview_project_profile: async (_, data) => ({content: data.overview}),
    save_project_profile: async (...args) => {writes.push(args); return {status: 'configured'};}
  });
  await h.form.open('first');
  assert.equal(h.el('profile-save').disabled, true);
  h.field(0).value = 'Project overview';
  h.el('profile-fields').oninput();
  await h.el('profile-preview').onclick();
  assert.equal(h.el('profile-output').innerHTML, 'Project overview');
  assert.equal(writes.length, 0);
  await h.el('profile-save').onclick();
  assert.equal(writes[0][0], 'first');
  assert.equal(writes[0][1].overview, 'Project overview');
  assert.equal(writes[0][2], 'a');
  assert.deepEqual(h.refreshes, ['first']);
});

test('a late load cannot put another project’s rules in this form', async () => {
  let done;
  const h = harness({get_project_profile: project => project === 'a' ? new Promise(r => {done = r;})
    : {fields: {...blank, verify: 'B'}}});
  const pending = h.form.open('a');
  await h.form.close();
  await h.form.open('b');
  done({fields: {...blank, verify: 'A'}});
  await pending;
  assert.equal(h.field(3).value, 'B');
});

test('external edits require reload, keeping input when only the file outside the form changed', async () => {
  let version = 'a';
  const h = harness({
    get_project_profile: async () => ({version, fields: blank}),
    save_project_profile: async () => ({conflict: true, error: 'changed'})
  });
  await h.form.open('project');
  h.field(2).value = 'node run.js';
  h.el('profile-fields').oninput();
  version = 'b';
  await h.el('profile-save').onclick();
  assert.equal(h.el('profile-reload').hidden, false);
  assert.equal(h.el('profile-save').disabled, true);
  await h.el('profile-reload').onclick();
  assert.equal(h.field(2).value, 'node run.js');
  assert.equal(h.el('profile-save').disabled, false);
  assert.equal(h.el('profile-reload').hidden, true);
});

test('clearing existing rules and discarding unsaved changes both require confirmation', async () => {
  let calls = 0;
  const h = harness({
    get_project_profile: async () => ({fields: {...blank, run: 'npm start'}, status: 'configured'}),
    save_project_profile: async () => {calls++;return {};}
  }, false);
  await h.form.open('x');
  h.field(2).value = '';
  h.el('profile-fields').oninput();
  await h.el('profile-save').onclick();
  await h.form.close();
  assert.equal(calls, 0);
  assert.equal(h.el('project-profile-modal').open, true);
});
