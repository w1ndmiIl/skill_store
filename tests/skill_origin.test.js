const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const read = name => fs.readFileSync(path.join(__dirname, '../static', name), 'utf8');
const source = read('skill-origin.js');
const app = read('app.js');
const escapeHtml = app.slice(app.indexOf('function escapeHtml('), app.indexOf('function sanitizeHtml('));

function setup(skills = [], response = {ok:true, origin:'personal'}) {
  const notices = [], calls = [];
  const filter = { options: [], value: '', add(option) { this.options.push(option); }, setAttribute() {} };
  const root = () => ({
    addEventListener(name, callback) { this[name] = callback; },
    querySelectorAll() { return []; }, closest() { return null; }
  });
  const context = vm.createContext({
    skills, currentLanguage: 'zh', currentProjectPath: null, activeCollectionId: null,
    skillsDirPath: {textContent:'library'}, cardsGrid: root(), collectionMembersList: root(), skillDetailMeta: root(),
    document: {createElement: () => filter, activeElement: null, body: {}},
    Option: class { constructor(text, value) { this.textContent = text; this.value = value; } },
    renderSkillsGrid: () => calls.push('grid'), fetchSkills: async () => calls.push('reload'),
    openCollectionModal: id => calls.push(['collection', id]),
    showToast: (message, status) => notices.push({message, status}),
    window: {pywebview:{api:{set_skill_origin: async (...args) => {calls.push(args);return response;}}}}
  });
  vm.runInContext(escapeHtml + source + '\nthis.origins = skillOrigins;', context);
  context.origins.mount({append() {}});
  const change = async (root, skill, next) => {
    const label = {};
    const input = {
      matches: () => true, dataset: {filename:skill.filename, original:skill.origin},
      value: next, isConnected: true, closest: () => label
    };
    await root.change({target: input, currentTarget: root});
    return {label, input};
  };
  return {context, origins:context.origins, filter, calls, notices, change};
}

test('origin labels are localized, escaped and excluded from private skills and project rules', () => {
  const {context, origins, filter} = setup();
  assert.deepEqual(filter.options.map(option => option.textContent), ['全部来源','自建','外部导入','待确认']);
  const item = {origin:'online',filename:'a" onclick="alert(1)'};
  const html = origins.badge(item);
  assert.match(html, /value="online" selected/);
  assert.match(html, /恢复自动识别/);
  assert.doesNotMatch(html, / onclick="/);
  assert.match(origins.badge({filename:'untracked'}), /value="unknown" selected/);
  context.currentLanguage = 'en';
  origins.translate();
  assert.equal(filter.options[0].textContent, 'All sources');
  assert.match(origins.badge(item), /Imported/);
  filter.value = 'unknown';
  context.currentProjectPath = 'project';
  assert.equal(origins.badge({project_only:true}), '');
  assert.equal(origins.badge({project_rules:true}), '');
  assert.doesNotMatch(origins.badge(item), /select/);
  assert.equal(origins.filterRows([item]).length, 1);
});

test('origin tooltip shows a linked source independently and escapes the hint', () => {
  const {context, origins} = setup();
  const item = {filename:'x', origin:'personal', update_source:'GitHub · owner/repo" onclick="bad'};
  const html = origins.badge(item);
  assert.match(html, /aria-description="更新来源 · GitHub · owner\/repo&quot;/);
  assert.match(html, /value="personal" selected/);
  assert.doesNotMatch(html, / onclick="bad/);
  context.currentProjectPath = 'project';
  context.currentLanguage = 'en';
  assert.match(origins.badge(item), /title="Updates from GitHub · owner\/repo&quot;/);
  assert.doesNotMatch(origins.badge({filename:'x'}), /Updates from/);
});

test('filtering mixed collections matches every represented origin and reuses the summary', () => {
  const {origins, filter} = setup();
  const a = {origin:'personal'}, b = {origin:'online'};
  const same = {is_collection:true, collection_members:[a,a]};
  let visits = 0;
  const mixed = {is_collection:true, get collection_members() { visits++; return [a,b,b]; }};
  assert.match(origins.badge(same), />自建</);
  assert.match(origins.badge(mixed), /自建 1 · 外部导入 2.*>混合</);
  const rows = [a,b,same,mixed];
  filter.value = 'online';
  assert.deepEqual(origins.filterRows(rows), [b,mixed]);
  filter.value = 'personal';
  assert.deepEqual(origins.filterRows(rows), [a,same,mixed]);
  filter.value = 'unknown';
  assert.deepEqual(origins.filterRows(rows), []);
  assert.equal(visits, 1);
});

test('mixed groups show the matching count and surface those members before lazy rendering', () => {
  const {origins, filter, context} = setup();
  const controller = {origin:'online',collection:{is_controller:true}};
  const self = {origin:'personal'};
  const external = {origin:'online'};
  const rows = [external,controller,self,self];
  const group = {is_collection:true,collection_members:rows};
  filter.value = 'personal';
  assert.match(origins.badge(group), />自建 2</);
  assert.deepEqual(Array.from(origins.orderedMembers(group)), [self,self,controller,external]);
  assert.equal(rows[0], external);
  context.currentProjectPath = 'project';
  assert.match(origins.badge(group), />混合</);
  assert.deepEqual(Array.from(origins.orderedMembers(group)), [controller,external,self,self]);
});

test('a corrected child updates the mixed collection and preserves sibling rows without reloading', async () => {
  const item = {filename:'child',origin:'online',collection:{id:'tools'}};
  const group = {filename:'@collection:tools',is_collection:true,collection_members:[item,{origin:'personal'}]};
  const {context, origins, calls, notices, change, filter} = setup([item]);
  assert.deepEqual(filter.options.map(o => o.textContent), ['全部来源 · 1','自建 · 0','外部导入 · 1','待确认 · 0']);
  const marker = {};
  context.getCollectionDisplaySkill = () => group;
  context.cardsGrid.querySelectorAll = () => [{dataset:{filename:group.filename},querySelector:()=>marker}];
  assert.match(origins.badge(group), />混合</);
  const {label} = await change(context.collectionMembersList, item, 'personal');
  assert.deepEqual(calls, [['child','personal']]);
  assert.match(marker.outerHTML, />自建</);
  assert.equal(filter.options[1].textContent, '自建 · 1');
  assert.equal(filter.options[2].textContent, '外部导入 · 0');
  assert.match(label.outerHTML, /value="personal" selected/);
  assert.equal(notices[0].status, 'success');
});

test('automatic detection can remove the edited row from the current filter', async () => {
  const item = {filename:'demo',origin:'online'};
  const {context,filter,change,calls} = setup([item]);
  filter.value = 'online';
  await change(context.skillDetailMeta, item, 'auto');
  assert.deepEqual(calls, [['demo','auto'],'grid']);
  assert.equal(item.origin,'personal');
});

test('bundle corrections reload dependent members and failed writes restore the previous value', async () => {
  const item = {filename:'kit', origin:'online'};
  const h = setup([item], {ok:true});
  h.context.activeCollectionId = 'tools';
  await h.change(h.context.collectionMembersList, item, 'personal');
  assert.deepEqual(h.calls, [['kit','personal'],'reload',['collection','tools']]);
  const failed = setup([item], {error:'disk full'});
  const {input} = await failed.change(failed.context.cardsGrid, item, 'personal');
  assert.equal(input.value, 'online');
  assert.equal(input.disabled, false);
  assert.equal(failed.notices[0].status, 'error');
  assert.equal(item.origin, 'online');
});
