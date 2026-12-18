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
