import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import vm from 'node:vm';

const APP_URL = new URL('../../static/app.js', import.meta.url);
const APP_SOURCE = readFileSync(APP_URL, 'utf8');

function inertElement() {
  const element = new Proxy(function () {}, {
    get: (_target, property) => {
      if (property === Symbol.toPrimitive) return () => '';
      if (property === Symbol.iterator) return function* () {};
      return element;
    },
    set: () => true,
    apply: () => element,
  });
  return element;
}

function recordingNode(tag) {
  const node = {
    tag,
    textContent: '',
    className: '',
    hidden: false,
    href: '',
    children: [],
    append(...items) { node.children.push(...items); },
    replaceChildren(...items) { node.children = [...items]; },
  };
  return node;
}

const HEALTH_IDS = ['factory-health-banner', 'health-heartbeats'];

function loadDashboard() {
  const inert = inertElement();
  const named = new Map();
  const document = new Proxy({}, {
    get: (_target, property) => {
      if (property === 'createElement') return recordingNode;
      if (property === 'getElementById') {
        return (id) => {
          if (!HEALTH_IDS.includes(id)) return inert;
          if (!named.has(id)) named.set(id, recordingNode('named'));
          return named.get(id);
        };
      }
      return inert;
    },
  });
  const context = vm.createContext({
    document,
    window: inert,
    history: inert,
    location: { search: '', hash: '', href: 'http://dashboard.test/' },
    fetch: () => new Promise(() => {}),
    setInterval: () => 0,
    setTimeout: () => 0,
    clearInterval: () => {},
    clearTimeout: () => {},
    URL,
    URLSearchParams,
  });
  vm.runInContext(APP_SOURCE, context, { filename: APP_URL.href });
  return { context, named };
}

const { context: dashboard, named } = loadDashboard();

const FRESH = { state: 'fresh', newest_slot: '2026-12-01T12:00:00Z' };
const STALE = { state: 'stale', newest_slot: '2026-12-01T11:00:00Z' };
const ABSENT = { state: 'absent', newest_slot: null };

function health(overrides = {}) {
  return { status_runner: FRESH, watcher: FRESH, unresponsive_workers: [], orphaned_tasks: [], ...overrides };
}

function plain(value) {
  return JSON.parse(JSON.stringify(value));
}

function textsOf(node) {
  return [node.textContent, ...node.children.flatMap(textsOf)].filter((text) => text !== '');
}

function render(factoryHealth) {
  dashboard.__health = factoryHealth;
  vm.runInContext('data = {factory_health: __health}', dashboard);
  dashboard.renderHealth();
  return { banner: named.get('factory-health-banner'), area: named.get('health-heartbeats') };
}

test('normalizeHealth accepts the contract shape', () => {
  const result = plain(dashboard.normalizeHealth(health({
    status_runner: STALE,
    unresponsive_workers: [{ project: 'p', session_id: 's-1', missed_rounds: 4 }],
    orphaned_tasks: [{ task_id: 'T1', project: 'p' }],
  })));
  assert.deepEqual(result, {
    runner: { state: 'stale', slot: '2026-12-01T11:00:00Z' },
    watcher: { state: 'fresh', slot: '2026-12-01T12:00:00Z' },
    workers: [{ project: 'p', session_id: 's-1', missed_rounds: 4 }],
    orphans: [{ task_id: 'T1', project: 'p' }],
  });
});

test('normalizeHealth rejects missing, malformed and wrong-typed shapes', () => {
  const cases = {
    undefined: undefined,
    null: null,
    string: 'x',
    'missing runner': health({ status_runner: undefined }),
    'runner not object': health({ status_runner: 'fresh' }),
    'unknown state': health({ status_runner: { state: 'broken', newest_slot: null } }),
    'missing watcher': health({ watcher: undefined }),
    'workers not array': health({ unresponsive_workers: {} }),
    'worker not object': health({ unresponsive_workers: ['s-1'] }),
    'worker null': health({ unresponsive_workers: [null] }),
    'worker project number': health({ unresponsive_workers: [{ project: 1, session_id: 's', missed_rounds: 4 }] }),
    'worker missed string': health({ unresponsive_workers: [{ project: 'p', session_id: 's', missed_rounds: '4' }] }),
    'worker missed infinite': health({ unresponsive_workers: [{ project: 'p', session_id: 's', missed_rounds: Infinity }] }),
    'orphans not array': health({ orphaned_tasks: 'T1' }),
    'orphan task_id number': health({ orphaned_tasks: [{ task_id: 1, project: 'p' }] }),
    'orphan missing project': health({ orphaned_tasks: [{ task_id: 'T1' }] }),
  };
  for (const [label, value] of Object.entries(cases)) {
    assert.equal(dashboard.normalizeHealth(value), null, label);
  }
});

test('a non-string newest slot is dropped to null instead of being kept', () => {
  const result = dashboard.normalizeHealth(health({ watcher: { state: 'stale', newest_slot: { error: 'Traceback (most recent call last)' } } }));
  assert.equal(result.watcher.slot, null);
});

test('banner is hidden when both heartbeats are fresh or absent and nothing is wrong', () => {
  for (const [runner, watcher] of [[FRESH, FRESH], [ABSENT, ABSENT], [FRESH, ABSENT], [ABSENT, FRESH]]) {
    const { banner } = render(health({ status_runner: runner, watcher }));
    assert.equal(banner.hidden, true, runner.state + '/' + watcher.state);
    assert.deepEqual(banner.children, []);
  }
});

test('healthAlerts words each alert with the last slot and the counts', () => {
  const alerts = dashboard.healthAlerts(dashboard.normalizeHealth(health({
    status_runner: STALE,
    watcher: { state: 'stale', newest_slot: '2026-12-01T10:30:00Z' },
    unresponsive_workers: [{ project: 'p', session_id: 'a', missed_rounds: 4 }, { project: 'p', session_id: 'b', missed_rounds: 5 }],
    orphaned_tasks: [{ task_id: 'T1', project: 'p' }, { task_id: 'T2', project: 'p' }, { task_id: 'T3', project: 'q' }],
  })));
  assert.deepEqual(Array.from(alerts), [
    'Status round runner stopped — last slot 2026-12-01T11:00:00Z',
    'Watcher stopped — last slot 2026-12-01T10:30:00Z',
    '2 worker(s) unresponsive',
    '3 orphaned task(s)',
  ]);
});

test('each alert alone shows the banner with one text and a link to the Health tab', () => {
  const cases = [
    [health({ status_runner: STALE }), 'Status round runner stopped — last slot 2026-12-01T11:00:00Z'],
    [health({ watcher: STALE }), 'Watcher stopped — last slot 2026-12-01T11:00:00Z'],
    [health({ unresponsive_workers: [{ project: 'p', session_id: 's', missed_rounds: 4 }] }), '1 worker(s) unresponsive'],
    [health({ orphaned_tasks: [{ task_id: 'T1', project: 'p' }] }), '1 orphaned task(s)'],
  ];
  for (const [value, text] of cases) {
    const { banner } = render(value);
    assert.equal(banner.hidden, false, text);
    assert.deepEqual(textsOf(banner), [text, 'Open Health']);
    const link = banner.children.at(-1);
    assert.equal(link.tag, 'a');
    assert.equal(link.href, '#health');
  }
});

test('stale alert without a slot has no last-slot suffix', () => {
  const alerts = dashboard.healthAlerts(dashboard.normalizeHealth(health({ status_runner: { state: 'stale', newest_slot: null } })));
  assert.deepEqual(Array.from(alerts), ['Status round runner stopped']);
});

test('Health tab shows heartbeat rows for fresh and stale states', () => {
  const { area } = render(health({ status_runner: FRESH, watcher: STALE }));
  const texts = textsOf(area);
  assert.ok(texts.includes('Status round runner'));
  assert.ok(texts.includes('Fresh — newest slot 2026-12-01T12:00:00Z'));
  assert.ok(texts.includes('Watcher'));
  assert.ok(texts.includes('Stale — newest slot 2026-12-01T11:00:00Z'));
});

test('Health tab shows the fixed absent texts', () => {
  const texts = textsOf(render(health({ status_runner: ABSENT, watcher: ABSENT })).area);
  assert.ok(texts.includes('No status round recorded'));
  assert.ok(texts.includes('Not installed — no watch-runs recorded'));
});

test('workers are unknown unless status rounds are fresh', () => {
  for (const runner of [STALE, ABSENT]) {
    const texts = textsOf(render(health({
      status_runner: runner,
      unresponsive_workers: [{ project: 'p', session_id: 's', missed_rounds: 4 }],
    })).area);
    assert.ok(texts.includes('Unknown — status rounds are not fresh'), runner.state);
    assert.equal(texts.some((text) => text.includes('missed rounds')), false, runner.state);
  }
});

test('Health tab lists unresponsive workers and orphaned tasks or None', () => {
  const listed = textsOf(render(health({
    unresponsive_workers: [{ project: 'p', session_id: 's-1', missed_rounds: 4 }],
    orphaned_tasks: [{ task_id: 'T1', project: 'p' }],
  })).area);
  assert.ok(listed.includes('p / s-1 — 4 missed rounds'));
  assert.ok(listed.includes('p / T1'));
  const empty = textsOf(render(health()).area);
  assert.equal(empty.filter((text) => text === 'None').length, 2);
});

test('malformed health renders only the fixed unavailable text and hides the banner', () => {
  for (const value of [undefined, null, 'Traceback (most recent call last)', health({ unresponsive_workers: 'boom' })]) {
    const { banner, area } = render(value);
    assert.deepEqual(textsOf(area), ['Health data unavailable']);
    assert.equal(banner.hidden, true);
  }
});

test('raw-looking slot text is only ever set as text content and never as markup', () => {
  const hostile = 'Traceback (most recent call last)<img src=x onerror=alert(1)>';
  const { banner, area } = render(health({ status_runner: { state: 'stale', newest_slot: hostile } }));
  for (const node of [banner, area]) {
    const stack = [node];
    while (stack.length) {
      const current = stack.pop();
      assert.equal('innerHTML' in current, false);
      stack.push(...current.children);
    }
  }
  assert.ok(textsOf(banner).includes('Status round runner stopped — last slot ' + hostile));
});

test('a non-string slot never reaches the rendered text', () => {
  const { area } = render(health({ watcher: { state: 'stale', newest_slot: { error: 'Traceback (most recent call last)' } } }));
  const texts = textsOf(area);
  assert.ok(texts.includes('Stale — newest slot unknown'));
  assert.equal(texts.some((text) => text.includes('Traceback')), false);
});

test('health is a registered view with its own title', () => {
  const titles = vm.runInContext('viewTitles', dashboard);
  assert.deepEqual(Array.from(titles.health), [
    'Check the factory heartbeats.',
    'Status rounds, watcher, unresponsive workers and orphaned tasks across the whole factory.',
  ]);
});
