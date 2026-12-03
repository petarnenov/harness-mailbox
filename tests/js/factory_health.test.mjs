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

const HEALTH_IDS = ['factory-health-banner', 'health-heartbeats', 'health-incidents-active', 'health-incidents-resolved'];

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
  return { status_runner: FRESH, watcher: FRESH, unresponsive_workers: [], orphaned_tasks: [], incidents: { open: [], resolved: [] }, ...overrides };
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
  return { banner: named.get('factory-health-banner'), area: named.get('health-heartbeats'),
    active: named.get('health-incidents-active'), resolved: named.get('health-incidents-resolved') };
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
    incidents: { open: [], resolved: [] },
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


// ---- incidents ----

const OPENED = {
  id: '00000000-0000-0000-0000-00abcdef0001', detector: 'worker_unresponsive', subject: 'proj/sess-1',
  first_seen: '2026-12-01T10:15:00Z', anomaly_since: '2026-12-01T10:00:00Z', cause: 'The worker missed at least 4 consecutive status rounds',
  evidence: ['sessions/a.json', 'status-rounds/x.json'],
};
const CLOSED = { ...OPENED, id: '00000000-0000-0000-0000-00abcdef0002', last_seen: '2026-12-01T10:30:00Z', resolved_at: '2026-12-01T11:00:00Z', duration_minutes: 60 };
const DETECTOR_LABELS = {
  status_runner_stale: 'Status round runner stopped',
  worker_unresponsive: 'Worker unresponsive',
  task_orphaned: 'Task orphaned',
  worker_blocked: 'Worker blocked',
  dispatch_refused: 'Dispatch refused',
  dashboard_unreachable: 'Dashboard unreachable',
  gate_request_waiting: 'Gate request waiting for a decision',
  telemetry_errors: 'Session reporting many errors',
};
const UNAVAILABLE = ['Health data unavailable'];

function incidents(open = [], resolved = []) {
  return { open, resolved };
}

test('normalizeIncidents keeps every contract field of open and resolved items', () => {
  assert.deepEqual(plain(dashboard.normalizeIncidents(incidents([OPENED], [CLOSED]))), incidents([OPENED], [CLOSED]));
});

test('normalizeIncidents drops an unknown detector from either list and keeps the rest', () => {
  const result = plain(dashboard.normalizeIncidents(incidents(
    [{ ...OPENED, detector: 'made_up' }, { ...OPENED, id: 'kept' }],
    [{ ...CLOSED, detector: 'other' }, { ...CLOSED, id: 'kept-resolved' }])));
  assert.deepEqual([result.open.map(item => item.id), result.resolved.map(item => item.id)], [['kept'], ['kept-resolved']]);
});

test('normalizeIncidents rejects missing, malformed and wrong-typed shapes', () => {
  const textFields = ['id', 'detector', 'subject', 'first_seen', 'anomaly_since', 'cause'];
  const cases = {
    undefined: undefined, null: null, string: 'x', number: 5, 'open missing': { resolved: [] }, 'resolved missing': { open: [] },
    'open not array': incidents({}), 'resolved not array': { open: [], resolved: 'x' }, 'open item null': incidents([null]),
    'open item string': incidents(['x']), 'evidence missing': incidents([{ ...OPENED, evidence: undefined }]),
    'evidence not array': incidents([{ ...OPENED, evidence: 'sessions/a.json' }]),
    'evidence non-string': incidents([{ ...OPENED, evidence: ['ok', 7] }]),
    'evidence null item': incidents([{ ...OPENED, evidence: [null] }]),
    'resolved evidence non-string': incidents([], [{ ...CLOSED, evidence: [{}] }]),
    'resolved last_seen missing': incidents([], [{ ...CLOSED, last_seen: undefined }]),
    'resolved resolved_at number': incidents([], [{ ...CLOSED, resolved_at: 5 }]),
    'duration negative': incidents([], [{ ...CLOSED, duration_minutes: -1 }]),
    'duration fractional': incidents([], [{ ...CLOSED, duration_minutes: 1.5 }]),
    'duration string': incidents([], [{ ...CLOSED, duration_minutes: '60' }]),
    'duration boolean': incidents([], [{ ...CLOSED, duration_minutes: true }]),
    'duration NaN': incidents([], [{ ...CLOSED, duration_minutes: NaN }]),
    'duration infinite': incidents([], [{ ...CLOSED, duration_minutes: Infinity }]),
    'duration missing': incidents([], [{ ...CLOSED, duration_minutes: undefined }]),
  };
  for (const name of textFields) {
    cases['open ' + name + ' number'] = incidents([{ ...OPENED, [name]: 1 }]);
    cases['open ' + name + ' missing'] = incidents([{ ...OPENED, [name]: undefined }]);
  }
  for (const [label, value] of Object.entries(cases)) {
    assert.equal(dashboard.normalizeIncidents(value), null, label);
  }
});

test('open and resolved incidents of the gate and telemetry detectors render with their label', () => {
  for (const detector of ['gate_request_waiting', 'telemetry_errors']) {
    const { active, resolved } = render(health({ incidents: incidents([{ ...OPENED, detector }], [{ ...CLOSED, detector }]) }));
    assert.equal(textsOf(active)[0], DETECTOR_LABELS[detector], 'open ' + detector);
    assert.equal(textsOf(resolved)[0], DETECTOR_LABELS[detector], 'resolved ' + detector);
    assert.ok(textsOf(active).includes(OPENED.subject), 'open subject ' + detector);
    assert.ok(textsOf(resolved).includes(CLOSED.subject), 'resolved subject ' + detector);
  }
});

test('the new detectors are kept by normalizeIncidents while a near-miss name is dropped', () => {
  const kept = ['gate_request_waiting', 'telemetry_errors'];
  const dropped = ['gate_request', 'telemetry_error', 'Telemetry_errors', ''];
  const result = plain(dashboard.normalizeIncidents(incidents(
    [...kept, ...dropped].map(detector => ({ ...OPENED, detector })),
    [...kept, ...dropped].map(detector => ({ ...CLOSED, detector })))));
  assert.deepEqual(result.open.map(item => item.detector), kept);
  assert.deepEqual(result.resolved.map(item => item.detector), kept);
});

test('a detector named after an Object.prototype member is dropped', () => {
  for (const detector of ['toString', 'constructor', 'hasOwnProperty', '__proto__', 'valueOf']) {
    const result = dashboard.normalizeIncidents(incidents([{ ...OPENED, detector }], [{ ...CLOSED, detector }]));
    assert.deepEqual(plain(result), incidents(), detector);
  }
});

test('zero minutes is a valid duration', () => {
  assert.equal(dashboard.normalizeIncidents(incidents([], [{ ...CLOSED, duration_minutes: 0 }])).resolved.length, 1);
});

test('malformed incidents leave the rest of the health data usable', () => {
  for (const bad of [undefined, null, 'x', incidents('x'), incidents([{ ...OPENED, evidence: 3 }])]) {
    const result = dashboard.normalizeHealth(health({ incidents: bad, orphaned_tasks: [{ task_id: 'T1', project: 'p' }] }));
    assert.notEqual(result, null);
    assert.equal(result.incidents, null);
    assert.equal(result.orphans.length, 1);
  }
});

test('malformed incidents show the fixed unavailable text only in the two incident panels', () => {
  const { area, active, resolved, banner } = render(health({ incidents: 'Traceback (most recent call last)', orphaned_tasks: [{ task_id: 'T1', project: 'p' }] }));
  assert.deepEqual(textsOf(active), UNAVAILABLE);
  assert.deepEqual(textsOf(resolved), UNAVAILABLE);
  assert.equal(textsOf(area).includes('Health data unavailable'), false);
  assert.ok(textsOf(area).includes('p / T1'));
  assert.deepEqual(textsOf(banner), ['1 orphaned task(s)', 'Open Health']);
});

test('missing health data shows the unavailable text in the heartbeat and both incident panels', () => {
  for (const value of [undefined, null, health({ unresponsive_workers: 'boom' })]) {
    const { area, active, resolved } = render(value);
    assert.deepEqual([textsOf(area), textsOf(active), textsOf(resolved)], [UNAVAILABLE, UNAVAILABLE, UNAVAILABLE]);
  }
});

test('empty incident lists show None in each incident panel', () => {
  const { active, resolved } = render(health());
  assert.deepEqual([textsOf(active), textsOf(resolved)], [['None'], ['None']]);
});

test('the banner words the open incident count and links to the Health tab', () => {
  for (const [open, text] of [[[OPENED], '1 open incident(s)'], [[OPENED, { ...OPENED, id: 'b' }, { ...OPENED, id: 'c' }], '3 open incident(s)']]) {
    const { banner } = render(health({ incidents: incidents(open) }));
    assert.equal(banner.hidden, false, text);
    assert.deepEqual(textsOf(banner), [text, 'Open Health']);
    assert.equal(banner.children.at(-1).href, '#health');
  }
});

test('resolved incidents alone never raise the banner', () => {
  const { banner } = render(health({ incidents: incidents([], [CLOSED]) }));
  assert.equal(banner.hidden, true);
  assert.deepEqual(banner.children, []);
});

test('an unknown-detector incident alone never raises the banner', () => {
  assert.equal(render(health({ incidents: incidents([{ ...OPENED, detector: 'made_up' }]) })).banner.hidden, true);
});

test('the incident alert follows the other alerts', () => {
  const alerts = dashboard.healthAlerts(dashboard.normalizeHealth(health({
    status_runner: STALE, orphaned_tasks: [{ task_id: 'T1', project: 'p' }], incidents: incidents([OPENED]),
  })));
  assert.deepEqual(Array.from(alerts), ['Status round runner stopped — last slot 2026-12-01T11:00:00Z', '1 orphaned task(s)', '1 open incident(s)']);
});

test('every detector has its fixed label in the active panel', () => {
  for (const [detector, label] of Object.entries(DETECTOR_LABELS)) {
    const { active } = render(health({ incidents: incidents([{ ...OPENED, detector }]) }));
    assert.equal(textsOf(active)[0], label, detector);
  }
});

test('the active panel shows subject, anomaly start, cause and evidence paths', () => {
  const { active } = render(health({ incidents: incidents([OPENED]) }));
  assert.deepEqual(textsOf(active), ['Worker unresponsive', 'proj/sess-1', 'Since 2026-12-01T10:00:00Z', OPENED.cause, ...OPENED.evidence]);
});

test('an incident without evidence renders no evidence list', () => {
  const { active } = render(health({ incidents: incidents([{ ...OPENED, evidence: [] }]) }));
  assert.deepEqual(textsOf(active), ['Worker unresponsive', 'proj/sess-1', 'Since 2026-12-01T10:00:00Z', OPENED.cause]);
});

test('the resolved panel shows subject, the anomaly span, the duration and the cause', () => {
  const { resolved } = render(health({ incidents: incidents([], [CLOSED]) }));
  assert.deepEqual(textsOf(resolved), ['Worker unresponsive', 'proj/sess-1', '2026-12-01T10:00:00Z → 2026-12-01T11:00:00Z · 1 h 0 min', CLOSED.cause]);
});

test('each panel lists every incident in the order it is given', () => {
  const { active } = render(health({ incidents: incidents([OPENED, { ...OPENED, subject: 'proj/sess-2' }]) }));
  assert.deepEqual(textsOf(active).filter(text => text.startsWith('proj/')), ['proj/sess-1', 'proj/sess-2']);
});

test('formatIncidentDuration words whole hours and minutes', () => {
  const cases = [[0, '0 h 0 min'], [1, '0 h 1 min'], [59, '0 h 59 min'], [60, '1 h 0 min'], [135, '2 h 15 min'], [1440, '24 h 0 min'], [1501, '25 h 1 min']];
  for (const [minutes, text] of cases) {
    assert.equal(dashboard.formatIncidentDuration(minutes), text, String(minutes));
  }
});

test('hostile incident strings are set only as text and never as markup', () => {
  const hostile = '<img src=x onerror=alert(1)>Traceback (most recent call last)';
  const item = { ...OPENED, subject: hostile, cause: hostile, evidence: [hostile], anomaly_since: hostile };
  const { active, resolved } = render(health({ incidents: incidents([item], [{ ...CLOSED, subject: hostile, cause: hostile, resolved_at: hostile }]) }));
  for (const node of [active, resolved]) {
    const stack = [node];
    while (stack.length) {
      const current = stack.pop();
      assert.equal('innerHTML' in current, false);
      assert.equal('outerHTML' in current, false);
      stack.push(...current.children);
    }
  }
  assert.ok(textsOf(active).includes(hostile));
  assert.ok(textsOf(active).includes('Since ' + hostile));
  assert.ok(textsOf(resolved).includes(hostile));
});
