const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

function loadApp() {
  const elements = new Map();
  class ClassList {
    constructor() { this.values = new Set(); }
    add(...names) { names.forEach((name) => this.values.add(name)); }
    remove(...names) { names.forEach((name) => this.values.delete(name)); }
    contains(name) { return this.values.has(name); }
    toggle(name, force) {
      const enabled = force === undefined ? !this.values.has(name) : !!force;
      if (enabled) this.values.add(name); else this.values.delete(name);
      return enabled;
    }
  }
  function element(id) {
    if (elements.has(id)) return elements.get(id);
    const node = {
      id,
      value: '',
      textContent: '',
      innerHTML: '',
      disabled: false,
      open: false,
      options: [],
      dataset: {},
      classList: new ClassList(),
      add(option) { this.options.push(option); },
      addEventListener() {},
      querySelectorAll() { return []; },
      showModal() { this.open = true; },
      close() { this.open = false; },
      closest(selector) {
        if (selector !== '.field') return null;
        if (!this.field) this.field = element(`${id}-field`);
        return this.field;
      },
    };
    elements.set(id, node);
    return node;
  }
  const document = {
    hidden: false,
    body: element('body'),
    activeElement: null,
    addEventListener() {},
    querySelector(selector) {
      if (/^#[A-Za-z0-9_-]+$/.test(selector)) return element(selector.slice(1));
      return null;
    },
    querySelectorAll() { return []; },
  };
  class HTMLSelectElement {}
  Object.defineProperty(HTMLSelectElement.prototype, 'value', {
    configurable: true,
    get() { return this._value || ''; },
    set(value) { this._value = String(value); },
  });
  const storage = new Map();
  const context = {
    console,
    document,
    window: { addEventListener() {}, scrollTo() {} },
    HTMLSelectElement,
    Element: class {},
    Option: class { constructor(value, text) { this.value = value; this.textContent = text; } },
    localStorage: {
      getItem(key) { return storage.has(key) ? storage.get(key) : null; },
      setItem(key, value) { storage.set(key, String(value)); },
    },
    location: { hash: '' },
    history: { replaceState() {} },
    navigator: {},
    setTimeout,
    clearTimeout,
    setInterval,
    clearInterval,
    fetch: async () => { throw new Error('Unexpected network request in test'); },
  };
  vm.createContext(context);
  const filename = path.join(__dirname, '..', 'app', 'web', 'app.js');
  let source = fs.readFileSync(filename, 'utf8');
  source = source.replace(/\}\)\(\);\s*$/, `
    globalThis.__test = {
      state, versionKey, versionGroups, versionSummary, seasonVersionItems,
      renderSeasonFiles, groupHtml, mergeManualEdits, openMatch, saveMatch,
      rebuildItemIndexes, clearRootScanState, toggleGroupCollapse,
      readManualFieldEdits, numSetting,
      setHooks(hooks) {
        if (hooks.api) api = hooks.api;
        if (hooks.refreshProposedBatch) refreshProposedBatch = hooks.refreshProposedBatch;
        if (hooks.previewGroupPlan) previewGroupPlan = hooks.previewGroupPlan;
        if (hooks.queueConfirmedGroup) queueConfirmedGroup = hooks.queueConfirmedGroup;
        if (hooks.renderItems) renderItems = hooks.renderItems;
        if (hooks.updateSelection) updateSelection = hooks.updateSelection;
        if (hooks.toast) toast = hooks.toast;
      },
    };
  })();`);
  vm.runInContext(source, context, { filename });
  return { app: context.__test, element, storage };
}

function media() {
  return {
    container: 'MKV',
    video: {
      resolution: '1080p', codec_short: 'H.264', bit_depth: 8,
      fps: 25, fps_text: '25', hdr: { display: 'SDR', label: 'SDR', sdr: true },
    },
    audios: [{ label: 'AAC2.0' }],
    best_audio_index: 0,
  };
}

function item(pathValue, source = 'WEB-DL', season = 1, episode = 1) {
  return {
    path: pathValue,
    name: pathValue.split('/').pop(),
    rootPath: '/lib',
    size: 1024,
    mtime: 1,
    seen_at: 1,
    release: {
      title: 'Show', year: 2020, media_type: 'tv', season, episode,
      source, resolution_hint: '1080p', video_codec_hint: 'H.264',
      hdr_hints: ['HDR10'], fps_hint: '25', audio_hints: ['AAC'],
    },
    media: media(),
    match: { tmdb_id: 123, media_type: 'tv', title: 'Show', year: 2020, score: 1 },
    candidates: [],
    proposed: pathValue.split('/').pop(),
    mode: 'inplace',
  };
}

function prepareMatch(app, scope, items, overrides = {}) {
  app.state.items = items;
  app.state.status = { settings: { tmdb_configured: false } };
  app.state.overrides = new Map(Object.entries(overrides));
  app.state.matchGroupPaths = items.map((entry) => entry.path);
  app.state.matchScope = scope;
  app.rebuildItemIndexes();
  app.openMatch(items[0].path);
}

test('show matching exposes technical fields and organize hides TMDB editing only', () => {
  const { app, element } = loadApp();
  const items = [item('/lib/Show.S01E01.WEB-DL.mkv'), item('/lib/Show.S01E02.WEB-DL.mkv', 'WEB-DL', 1, 2)];
  prepareMatch(app, 'show', items);
  assert.equal(element('match-manual-fields').classList.contains('hidden'), false);
  assert.equal(element('match-query-search').classList.contains('hidden'), false);
  assert.match(element('match-manual-hint').textContent, /未改动的字段各文件保留原值/);

  app.state.matchScope = 'organize';
  app.state.matchGroupPaths = items.map((entry) => entry.path);
  app.openMatch(items[0].path);
  assert.equal(element('match-manual-fields').classList.contains('hidden'), false);
  assert.equal(element('match-id-search').classList.contains('hidden'), true);
  assert.equal(element('match-query-search').classList.contains('hidden'), true);
  assert.equal(element('match-identity-fields').classList.contains('hidden'), true);
  assert.equal(element('match-results').classList.contains('hidden'), true);
  assert.equal(element('match-selected').classList.contains('hidden'), false);
  assert.match(element('match-selected').innerHTML, /TMDB 123/);
  assert.equal(element('btn-match-save').textContent, '生成整理预览');
});

test('show save applies only edited fields and preserves other version values', async () => {
  const { app, element } = loadApp();
  const items = [item('/lib/Show.S01E01.WEB-DL.mkv'), item('/lib/Show.S01E01.BluRay.mkv')];
  prepareMatch(app, 'show', items, {
    [items[0].path]: { tmdb_id: 123, media_type: 'tv', manual: { source: 'WEB-DL', hdr: 'HDR10' } },
    [items[1].path]: { tmdb_id: 123, media_type: 'tv', manual: { source: 'BluRay', fps_tag: '50fps' } },
  });
  element('match-source').value = 'HDTV';
  app.state.matchChoice = { tmdb_id: 123, media_type: 'tv', title: 'Show', year: 2020 };
  let queued = null;
  let lookupCalls = 0;
  app.setHooks({
    api: async (url) => {
      if (url.startsWith('/api/tmdb/lookup')) lookupCalls += 1;
      return url === '/api/overrides' ? { ok: true } : app.state.matchChoice;
    },
    refreshProposedBatch: async () => {},
    queueConfirmedGroup: async (targets) => { queued = targets; return 'noop'; },
    renderItems: () => {}, updateSelection: () => {}, toast: () => {},
  });
  await app.saveMatch();
  assert.equal(lookupCalls, 1);
  assert.equal(app.state.overrides.get(items[0].path).manual.source, 'HDTV');
  assert.equal(app.state.overrides.get(items[1].path).manual.source, 'HDTV');
  assert.equal(app.state.overrides.get(items[0].path).manual.hdr, 'HDR10');
  assert.equal(app.state.overrides.get(items[1].path).manual.fps_tag, '50fps');
  assert.deepEqual(Array.from(queued), items.map((entry) => entry.path));
  assert.equal(app.state.selected.size, 0, 'saving a show match must not select the whole group');
});

test('show save preserves unrelated existing selection', async () => {
  const { app } = loadApp();
  const items = [item('/lib/Show.S01E01.WEB-DL.mkv'), item('/lib/Show.S01E02.WEB-DL.mkv', 'WEB-DL', 1, 2)];
  prepareMatch(app, 'show', items);
  app.state.selected = new Set(['/lib/Already.Selected.mkv']);
  app.setHooks({
    refreshProposedBatch: async () => {}, queueConfirmedGroup: async () => 'noop',
    renderItems: () => {}, updateSelection: () => {}, toast: () => {},
  });
  await app.saveMatch();
  assert.deepEqual([...app.state.selected], ['/lib/Already.Selected.mkv']);
});

test('organize editor preserves TMDB and opens preview without queueing writes', async () => {
  const { app, element } = loadApp();
  const items = [item('/lib/Show.S01E01.WEB-DL.mkv'), item('/lib/Show.S01E01.BluRay.mkv')];
  prepareMatch(app, 'organize', items, {
    [items[0].path]: { tmdb_id: 123, season: 1, episode: 1, manual: { source: 'WEB-DL', hdr: 'HDR10' } },
    [items[1].path]: { tmdb_id: 123, season: 1, episode: 1, manual: { source: 'BluRay', fps_tag: '50fps' } },
  });
  const originalMatches = items.map((entry) => entry.match);
  element('match-source').value = 'HDTV';
  let preview = null;
  app.setHooks({
    api: async (url) => {
      if (url === '/api/overrides') return { ok: true };
      throw new Error('organize must not call TMDB');
    },
    refreshProposedBatch: async () => {},
    previewGroupPlan: async (group) => { preview = group; },
    queueConfirmedGroup: async () => { throw new Error('organize preview must not queue writes'); },
  });
  await app.saveMatch();
  assert.equal(preview.length, 2);
  items.forEach((entry, index) => {
    assert.equal(app.state.overrides.get(entry.path).tmdb_id, 123);
    assert.equal(entry.match, originalMatches[index]);
    assert.equal(app.state.overrides.get(entry.path).manual.source, 'HDTV');
  });
  assert.equal(app.state.overrides.get(items[0].path).manual.hdr, 'HDR10');
  assert.equal(app.state.overrides.get(items[1].path).manual.fps_tag, '50fps');
});

test('manual edits can restore auto without clearing unrelated fields', () => {
  const { app } = loadApp();
  assert.deepEqual(
    { ...app.mergeManualEdits({ source: 'WEB-DL', hdr: 'HDR10' }, { source: null }) },
    { hdr: 'HDR10' },
  );
  assert.deepEqual(
    { ...app.mergeManualEdits({ source: 'WEB-DL', hdr: 'HDR10' }, { source: 'HDTV' }) },
    { source: 'HDTV', hdr: 'HDR10' },
  );
});

test('multi versions nest inside the same season and use backend-compatible keys', () => {
  const { app } = loadApp();
  const a = item('/lib/Show.S01E01.WEB-DL.mkv', 'WEB-DL');
  const b = item('/lib/Show.S01E01.BluRay.mkv', 'BluRay');
  assert.notEqual(app.versionKey(a), app.versionKey(b));
  const stableKey = app.versionKey(a);
  a.media.video.resolution = '2160p';
  assert.equal(app.versionKey(a), stableKey, 'probe changes must not move files between release versions');
  assert.equal(app.versionSummary([a, b]).get(1), 2);

  // 新交互：默认折叠；展开组只到版本子组一层；展开版本才见文件
  app.state.expandedGroups.add('tmdb:123');
  const html = app.groupHtml('g0', 'tmdb:123', [a, b]);
  assert.match(html, /data-auto-collapsed="0"/);
  assert.match(html, /<span class="badge web">2 版本<\/span>/);
  // 展开组 = 只展开一层：季头可见，版本子组与文件仍折叠
  assert.equal((html.match(/class="season-head"(?! version-head)/g) || []).length, 1);
  assert.equal((html.match(/class="season-head version-head"/g) || []).length, 0);
  assert.equal((html.match(/class="group-file season-file/g) || []).length, 0,
    '组展开不直接展示到末级文件');
  // 展开季 = 第二层：版本子组可见，文件仍折叠
  app.state.expandedSeasons.add('tmdb:123:s1');
  const seasonHtml = app.groupHtml('g0', 'tmdb:123', [a, b]);
  assert.equal((seasonHtml.match(/class="season-head version-head"/g) || []).length, 2);
  assert.equal((seasonHtml.match(/class="group-file season-file version-file/g) || []).length, 0);
  // 展开版本 = 末级：文件可见
  app.state.expandedSeasons.add('tmdb:123:s1:v1');
  app.state.expandedSeasons.add('tmdb:123:s1:v2');
  const expandedHtml = app.groupHtml('g0', 'tmdb:123', [a, b]);
  assert.equal((expandedHtml.match(/class="group-file season-file version-file/g) || []).length, 2);
});

test('single-version seasons stay flat and version selection honors edited season', () => {
  const { app } = loadApp();
  const a = item('/lib/Show.S01E01.WEB-DL.mkv', 'WEB-DL');
  const b = item('/lib/Show.S01E02.WEB-DL.mkv', 'WEB-DL', 1, 2);
  const flat = app.renderSeasonFiles("g0", "dir:/lib", 1, [a, b], false, "");
  assert.equal(flat.includes('version-head'), false);

  app.state.overrides.set(a.path, { season: 2 });
  assert.deepEqual(app.seasonVersionItems([a, b], 2, app.versionKey(a)), [a]);
  assert.deepEqual(app.seasonVersionItems([a, b], 1, app.versionKey(a)), [b]);
});

test('version badges: fps gets suffix and diff fields highlight on every version', () => {
  const { app } = loadApp();
  const a = item('/lib/A.50fps.mkv', 'WEB-DL');
  a.release.fps_hint = '50';
  const b = item('/lib/B.60fps.mkv', 'WEB-DL', 1, 2);
  b.release.fps_hint = '60';
  app.state.expandedSeasons.add('dir:/lib:s1:v1');
  app.state.expandedSeasons.add('dir:/lib:s1:v2');
  const html = app.renderSeasonFiles('g0', 'dir:/lib', 1, [a, b], false, '');
  // fps 分量展示时补「fps」后缀（versionKey 存的是裸数字 hint）
  assert.match(html, /<span class="badge diff" title="版本拆分字段（版本间差异）">50fps<\/span>/);
  assert.match(html, /<span class="badge diff" title="版本拆分字段（版本间差异）">60fps<\/span>/);
  // 相同字段不高亮
  assert.match(html, /<span class="badge" title="版本拆分字段">HDR10<\/span>/);
  assert.match(html, /<span class="badge" title="版本拆分字段">1080p<\/span>/);
});

test('rescan keeps manual match overrides (clearRootScanState must not delete them)', () => {
  const { app } = loadApp();
  const a = item('/lib/Show.S01E01.WEB-DL.mkv', 'WEB-DL');
  a.rootPath = '/lib';
  app.state.items = [a];
  app.state.overrides.set(a.path, { tmdb_id: 999, season: 2 });
  app.clearRootScanState('/lib');
  assert.equal(app.state.items.length, 0, 'scan results are cleared');
  assert.equal(app.state.overrides.get(a.path)?.tmdb_id, 999,
    'manual override must survive rescan');
});

test('toggle group inside expand-all mode collapses only the clicked group', () => {
  const { app } = loadApp();
  const a = item('/lib/Show.S01E01.WEB-DL.mkv', 'WEB-DL');
  const b = item('/lib/Show.S01E02.WEB-DL.mkv', 'WEB-DL', 1, 2);
  app.state.rootGroups = new Map([['/lib', new Map([['k1', [a]], ['k2', [b]]])]]);
  app.state.expandAllByRoot.set('/lib', 'open');
  app.toggleGroupCollapse('k1', false, '/lib');
  assert.equal(app.state.expandAllByRoot.has('/lib'), false, 'global expand mode exits');
  assert.equal(app.state.collapsedGroups.has('k1'), true, 'clicked group collapses');
  assert.equal(app.state.expandedGroups.has('k2'), true,
    'other groups stay expanded instead of falling back to default collapsed');
});

test('mixed field: explicitly picking a value unifies files even when it equals the representative value', () => {
  const { app, element } = loadApp();
  // 混合字段：初始为空（各文件保留原值）
  app.state.matchMixed = new Set(['fps_tag']);
  app.state.matchAuto = { fps_tag: '50fps' };
  app.state.matchManualInitial = { fps_tag: '' };
  // 用户明确选择与代表值相同的 50fps —— 必须按「统一为 50fps」生效，
  // 不能转成 null（各文件保留原值）
  element('match-fps').value = '50fps';
  let edits = app.readManualFieldEdits();
  assert.equal(edits.fps_tag, '50fps');
  // 非混合字段：重新选回代表值仍视为未修改（不变更）
  app.state.matchMixed = new Set();
  app.state.matchAuto = { source: 'WEB-DL' };
  app.state.matchManualInitial = { source: 'WEB-DL' };
  element('match-source').value = 'WEB-DL';
  edits = app.readManualFieldEdits();
  assert.equal(edits.source, undefined);
  // 混合字段不选（保持空）→ 不产生任何编辑
  app.state.matchMixed = new Set(['fps_tag']);
  app.state.matchManualInitial = { fps_tag: '' };
  element('match-fps').value = '';
  edits = app.readManualFieldEdits();
  assert.equal(edits.fps_tag, undefined);
});

test('numSetting: empty or invalid numeric settings fall back, explicit values kept', () => {
  const { app, element } = loadApp();
  element('set-threshold').value = '';
  assert.equal(app.numSetting('set-threshold', 0.6), 0.6, 'empty falls back to saved value');
  element('set-threshold').value = 'abc';
  assert.equal(app.numSetting('set-threshold', 0.6), 0.6, 'invalid falls back');
  element('set-threshold').value = '0.8';
  assert.equal(app.numSetting('set-threshold', 0.6), 0.8);
  // 显式输入 0 是用户意图，不回落（与「清空」区分）
  element('set-threshold').value = '0';
  assert.equal(app.numSetting('set-threshold', 0.6), 0);
});

test('multi-value chip fields: comma-joined value flows through readManualFieldEdits', () => {
  const { app, element } = loadApp();
  // 未混合：初始为空（自动），用户点选多个 HDR 值
  app.state.matchMixed = new Set();
  app.state.matchAuto = { hdr: 'HDR10' };
  app.state.matchManualInitial = { hdr: '' };
  element('match-hdr').value = 'DV P7.HDR10,HDR10+';
  let edits = app.readManualFieldEdits();
  assert.equal(edits.hdr, 'DV P7.HDR10,HDR10+');
  // 选回自动值（单值）→ null = 重置为各文件自身探测值（既有语义）
  element('match-hdr').value = 'HDR10';
  edits = app.readManualFieldEdits();
  assert.equal(edits.hdr, null);
  // 混合字段：多选值也必须生效
  app.state.matchMixed = new Set(['hdr']);
  app.state.matchManualInitial = { hdr: '' };
  element('match-hdr').value = 'DV P8.HLG,HDR Vivid';
  edits = app.readManualFieldEdits();
  assert.equal(edits.hdr, 'DV P8.HLG,HDR Vivid');
});
