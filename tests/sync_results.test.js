const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync(require('node:path').join(__dirname, '../static/workspace-tools.js'), 'utf8');
const code = source.slice(source.indexOf('async function showSyncResult('), source.indexOf('async function clearAiCredential('));

function setup(api = {}) {
  const blocks = [], buttons = [];
  const context = vm.createContext({
    syncResultViewId: 0, toolKind: 'sync', toolCloseRequested: false,
    uiText: first => first, toolBody: {append() {}}, toolFooter: {},
    document: {createElement: () => ({append() {}})},
    openWorkspaceTool: () => true,
    textBlock: text => {blocks.push(text);},
    toolButton(label, action) {const button = {label, action, remove() {this.removed = true;}}; buttons.push(button); return button;},
    window: {pywebview: {api}},
  });
  vm.runInContext(code, context);
  return {context, blocks, buttons};
}

function report() {
  return {project: 'project', at: 'now', transaction_id: 'a', summary: {delete: 13022},
    total_changes: 13022, next_offset: 100,
    changes: Array.from({length: 100}, (_, index) => ({path: `icons/${index}.svg`, action: 'delete', diff_available: true}))};
}

test('large sync results render one page and fetch no diffs before a click', async () => {
  let details = 0;
  const h = setup({get_sync_change_detail: async () => {details++; return {diff: '-before'};}});
  await h.context.showSyncResult(report());
  assert.equal(h.blocks.length, 102);
  assert.equal(details, 0);
  assert.match(h.context.toolFooter.textContent, /100 \/ 13022/);
  await h.buttons.find(button => button.label === '查看差异').action();
  assert.equal(details, 1);
  assert.equal(h.blocks.at(-1), '-before');
});

test('loading another page is bound to the same transaction and appends bounded rows', async () => {
  let requested;
  const h = setup({get_last_sync_result: async (...args) => {
    requested = args;
    return {report: {changes: [{path: 'icons/100.svg', action: 'delete'}], next_offset: null}};
  }});
  await h.context.showSyncResult(report());
  const more = h.buttons.find(button => button.label === '加载更多记录');
  await more.action();
  assert.deepEqual(requested, [100, 100, 'a']);
  assert.equal(h.blocks.length, 103);
  assert.equal(more.removed, true);
});

test('a detail that returns after the result panel closes cannot alter another panel', async () => {
  let finish;
  const h = setup({get_sync_change_detail: () => new Promise(resolve => {finish = resolve;})});
  await h.context.showSyncResult(report());
  const pending = h.buttons.find(button => button.label === '查看差异').action();
  h.context.toolKind = 'trash';
  finish({diff: 'late response'});
  await pending;
  assert.equal(h.blocks.length, 102);
});
