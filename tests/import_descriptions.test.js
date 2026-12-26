const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const source = fs.readFileSync(path.join(__dirname, '../static/app.js'), 'utf8');
const section = (a, b) => source.slice(source.indexOf(a), source.indexOf(b, source.indexOf(a)));

test('import review shows local Chinese descriptions even with no translated title', () => {
  const c = vm.createContext({currentLanguage: 'zh'});
  vm.runInContext(section('function formatImportPreview(', 'function formatAiImportDiff('), c);
  const item = {kind: 'standard', source_name: 'alpha', active_name: 'alpha', display_language: 'zh',
    display_description_source: 'local', display_description: '生成可编辑的幻灯片。', findings: []};
  assert.match(c.formatImportPreview(item), /本地摘要: 生成可编辑的幻灯片/);
  const group = {kind: 'collection', source_name: 'kit', collection_items: [item], findings: []};
  assert.match(c.formatImportPreview(group), /本地摘要: 生成可编辑的幻灯片/);
  c.currentLanguage = 'en';
  assert.doesNotMatch(c.formatImportPreview(item), /生成可编辑的幻灯片/);
});

test('description hints show which text was saved and safely expose the source', () => {
  const c = vm.createContext({currentLanguage: 'zh'});
  vm.runInContext(section('function escapeHtml(', 'function sanitizeHtml(') +
    section('function descriptionTooltip(', 'function renderSkillsGrid('), c);
  const skill = {description: 'Review <data> "tags".', display_description: '检查标签。'};
  for (const [source, label] of [['local','本地摘要'], ['ai','AI 生成'], ['edited','Codex 整理'], [undefined,'已保存的简介']]) {
    skill.display_description_source = source;
    const tip = c.descriptionTooltip(skill, skill.display_description);
    assert.ok(tip.startsWith(label));
    assert.match(tip, /原文 · Review &lt;data&gt; &quot;tags&quot;/);
  }
  c.currentLanguage = 'en';
  assert.equal(c.descriptionTooltip(skill, 'Check tags.'), 'Check tags.');
});

test('theme-only changes keep missing global clients while an explicit empty selection is detectable', () => {
  const c = vm.createContext({});
  vm.runInContext(section('function changedGlobalTargets(', 'function syncSettingsChoiceControls('), c);
  const input = {value:'cursor', checked:false};
  const container = {querySelectorAll(q) { assert.ok(q.includes(':enabled')); return [input]; }};
  assert.equal(c.changedGlobalTargets(container, ['codex']), null);
  assert.deepEqual(Array.from(c.changedGlobalTargets(container, ['cursor'])), []);
  input.checked = true;
  assert.equal(c.changedGlobalTargets(container, ['cursor', 'codex']), null);
  assert.deepEqual(Array.from(c.changedGlobalTargets(container, ['codex'])), ['cursor']);
});

test('new imports show local text immediately, then refresh only after translation', async () => {
  let complete;
  let reads = 0;
  const first = {display_description: '生成报告。', display_translation_pending: true};
  const later = {display_description: '根据月度销售数据生成报告。'};
  const api = {
    get_skills: async () => [++reads === 1 ? first : later],
    complete_import_descriptions: () => new Promise(resolve => {complete = resolve;})
  };
  const c = vm.createContext({
    skillsDirPath: {textContent: 'library'}, window: {pywebview: {api}},
    renderCategoryFilterBar() {}, renderSkillsGrid() {}, skills: []
  });
  vm.runInContext(section('async function fetchSkills(', 'async function fetchProjects('), c);
  await c.fetchSkills();
  assert.equal(c.skills[0], first);
  complete({updated: 1});
  await new Promise(setImmediate);
  assert.equal(c.skills[0], later);
  assert.equal(reads, 2);
});
