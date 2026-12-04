import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import vm from 'node:vm';

const APP_URL = new URL('../../static/app.js', import.meta.url);
const APP_SOURCE = readFileSync(APP_URL, 'utf8');
const PAGE = readFileSync(new URL('../../static/index.html', import.meta.url), 'utf8');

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
    children: [],
    append(...items) { node.children.push(...items); },
    replaceChildren(...items) { node.children = [...items]; },
  };
  return node;
}

const NAMED_IDS = ['health-telemetry-body', 'health-heartbeats', 'health-incidents-active', 'health-incidents-resolved', 'factory-health-banner'];

function loadDashboard() {
  const inert = inertElement();
  const named = new Map();
  const document = new Proxy({}, {
    get: (_target, property) => {
      if (property === 'createElement') return recordingNode;
      if (property === 'getElementById') {
        return (id) => {
          if (!NAMED_IDS.includes(id)) return inert;
          if (!named.has(id)) named.set(id, recordingNode('named'));
          return named.get(id);
        };
      }
      return inert;
    },
  });
  const context = vm.createContext({
    document, window: inert, history: inert, location: { search: '', hash: '', href: 'http://dashboard.test/' },
    fetch: () => new Promise(() => {}), setInterval: () => 0, setTimeout: () => 0, clearInterval: () => {}, clearTimeout: () => {},
    URL, URLSearchParams,
  });
  vm.runInContext(APP_SOURCE, context, { filename: APP_URL.href });
  return { context, named };
}

const { context: dashboard, named } = loadDashboard();
const SESSION = 'ea1c0b7c-5368-4ef4-90dd-c097dd166fcd';
const ABSENT_TEXT = 'No telemetry. Start the local collector with make telemetry-up; team-launched agent sessions then report here.';
const HEADERS = ['Harness', 'Session', 'Requests', 'API errors', 'Failed tools', 'Tokens in/out', 'Cost (USD, approx.)', 'Active', 'Last event'];

function session(overrides = {}) {
  return { session_id: SESSION, project: 'probe', role: 'worker', worker: '2', api_requests: 3, api_errors: 0, tool_results: 4,
    tool_failures: 0, input_tokens: 1200, output_tokens: 340, cache_read_tokens: 99, cost_usd: 0.12345, active_seconds: 45,
    last_event: '2026-12-02T10:57:46Z', ...overrides };
}

function telemetry(overrides = {}) {
  return { state: 'present', window: { from: '2026-12-02T10:00:00Z', to: '2026-12-02T10:57:46Z' }, sessions: [session()], ...overrides };
}

function plain(value) { return JSON.parse(JSON.stringify(value)); }

function texts(node) { return [node.textContent, ...node.children.flatMap(texts)].filter((text) => text !== ''); }

function find(node, tag) { return [...(node.tag === tag ? [node] : []), ...node.children.flatMap((child) => find(child, tag))]; }

function render(telemetryValue, factoryHealth = {}) {
  dashboard.__data = { factory_health: { ...factoryHealth, telemetry: telemetryValue } };
  vm.runInContext('data = __data', dashboard);
  dashboard.renderTelemetry();
  return named.get('health-telemetry-body');
}

test('normalizeTelemetry accepts the absent state and normalises it', () => {
  assert.deepEqual(plain(dashboard.normalizeTelemetry({ state: 'absent', window: null, sessions: [] })), { state: 'absent', window: null, sessions: [] });
  assert.deepEqual(plain(dashboard.normalizeTelemetry({ state: 'absent', extra: 1 })), { state: 'absent', window: null, sessions: [] });
});

test('normalizeTelemetry accepts the present state with and without a window and keeps only contract fields', () => {
  const withWindow = plain(dashboard.normalizeTelemetry(telemetry({ sessions: [{ ...session(), cache_read_tokens: 5, injected: '<b>' }] })));
  assert.deepEqual(withWindow.window, { from: '2026-12-02T10:00:00Z', to: '2026-12-02T10:57:46Z' });
  assert.equal(withWindow.sessions[0].injected, undefined);
  assert.equal(withWindow.sessions[0].cache_read_tokens, 5);
  assert.deepEqual(plain(dashboard.normalizeTelemetry(telemetry({ window: null, sessions: [] }))), { state: 'present', window: null, sessions: [] });
});

test('normalizeTelemetry keeps null labels', () => {
  const [row] = plain(dashboard.normalizeTelemetry(telemetry({ sessions: [session({ project: null, role: null, worker: null })] }))).sessions;
  assert.deepEqual([row.project, row.role, row.worker], [null, null, null]);
});

test('normalizeTelemetry rejects missing, malformed and wrong-typed shapes', () => {
  const badSession = (overrides) => telemetry({ sessions: [session(overrides)] });
  const cases = {
    undefined: undefined,
    null: null,
    string: 'present',
    'unknown state': { state: 'broken', window: null, sessions: [] },
    'missing state': { window: null, sessions: [] },
    'sessions not an array': telemetry({ sessions: {} }),
    'window not an object': telemetry({ window: 'x' }),
    'window missing to': telemetry({ window: { from: 'a' } }),
    'window from number': telemetry({ window: { from: 1, to: 'b' } }),
    'window undefined': telemetry({ window: undefined }),
    'session null': telemetry({ sessions: [null] }),
    'session string': telemetry({ sessions: ['x'] }),
    'session id number': badSession({ session_id: 7 }),
    'last event missing': badSession({ last_event: undefined }),
    'project number': badSession({ project: 1 }),
    'role object': badSession({ role: {} }),
    'worker undefined': badSession({ worker: undefined }),
    'requests string': badSession({ api_requests: '3' }),
    'errors negative': badSession({ api_errors: -1 }),
    'failures infinite': badSession({ tool_failures: Infinity }),
    'tokens NaN': badSession({ input_tokens: NaN }),
    'unknown host': badSession({ host: 'unknown' }),
    'active missing': badSession({ active_seconds: undefined }),
    'one bad among good': telemetry({ sessions: [session(), session({ api_errors: 'x' })] }),
  };
  for (const [name, value] of Object.entries(cases)) {
    assert.equal(dashboard.normalizeTelemetry(value), null, name);
  }
});

test('absent telemetry shows exactly the fixed collector hint', () => {
  const area = render({ state: 'absent', window: null, sessions: [] });
  assert.deepEqual(texts(area), [ABSENT_TEXT]);
  assert.equal(find(area, 'table').length, 0);
});

test('present telemetry shows the window line and a table with nine columns', () => {
  const area = render(telemetry());
  assert.equal(texts(area)[0], 'Window 2026-12-02T10:00:00Z → 2026-12-02T10:57:46Z');
  const [table] = find(area, 'table');
  const [head] = find(table, 'thead');
  assert.deepEqual(find(head, 'th').map((cell) => cell.textContent), HEADERS);
  const [row] = find(table, 'tbody').flatMap((body) => body.children);
  assert.deepEqual(find(row, 'td').map((cell) => cell.textContent), [
    'Claude Code', 'probe / worker #2 · ea1c0b7c', '3', '0', '0', '1200 / 340', '0.1235', '45 s', '2026-12-02T10:57:46Z']);
});

test('a session without labels is described as unknown and a worker number is shown only when present', () => {
  const area = render(telemetry({ sessions: [session({ project: null, role: null, worker: null }), session({ worker: null, session_id: 'abcdefghij' })] }));
  const rows = find(area, 'tbody').flatMap((body) => body.children);
  assert.deepEqual(rows.map((row) => find(row, 'td')[1].textContent), ['unknown / unknown · ea1c0b7c', 'probe / worker · abcdefgh']);
});

test('active time is shown in seconds below a minute and in minutes and seconds above', () => {
  const cases = [[0, '0 s'], [59, '59 s'], [60, '1 min 0 s'], [125, '2 min 5 s'], [3599, '59 min 59 s']];
  for (const [seconds, expected] of cases) {
    assert.equal(dashboard.formatActiveSeconds(seconds), expected);
  }
});

test('rows with API errors or failed tools carry the alert class and clean rows do not', () => {
  const area = render(telemetry({ sessions: [session(), session({ api_errors: 1 }), session({ tool_failures: 2 }), session({ api_errors: 1, tool_failures: 1 })] }));
  const rows = find(area, 'tbody').flatMap((body) => body.children);
  assert.deepEqual(rows.map((row) => row.className), ['', 'telemetry-alert', 'telemetry-alert', 'telemetry-alert']);
});

test('present telemetry without sessions or window says that no events were read and shows no table', () => {
  const area = render(telemetry({ window: null, sessions: [] }));
  assert.deepEqual(texts(area), ['No events in the telemetry files yet.']);
  assert.equal(find(area, 'table').length, 0);
});

test('malformed telemetry shows the unavailable text in the telemetry panel only', () => {
  const heartbeats = named.get('health-heartbeats') ?? { children: [] };
  const before = JSON.stringify(heartbeats.children);
  for (const bad of [undefined, null, 'x', { state: 'present' }, telemetry({ sessions: [session({ cost_usd: -1 })] })]) {
    const area = render(bad);
    assert.deepEqual(texts(area), ['Health data unavailable']);
    assert.equal(area.children[0].className, 'muted');
    assert.equal(JSON.stringify(named.get('health-heartbeats')?.children ?? []), JSON.stringify(heartbeats.children));
  }
  assert.equal(JSON.stringify(heartbeats.children), before);
});

test('missing factory health shows the unavailable text in the telemetry panel', () => {
  dashboard.__data = { factory_health: null };
  vm.runInContext('data = __data', dashboard);
  dashboard.renderTelemetry();
  assert.deepEqual(texts(named.get('health-telemetry-body')), ['Health data unavailable']);
});

test('hostile strings are only ever set as text content and never as markup', () => {
  const hostile = '<img src=x onerror=alert(1)>';
  const area = render(telemetry({ window: { from: hostile, to: hostile }, sessions: [session({ project: hostile, role: hostile, worker: hostile, last_event: hostile })] }));
  const everyNode = (node) => [node, ...node.children.flatMap(everyNode)];
  assert.ok(texts(area).some((text) => text.includes(hostile)));
  for (const node of everyNode(area)) {
    assert.equal(node.innerHTML, undefined);
    assert.equal(node.outerHTML, undefined);
    assert.equal(node.tag === 'img', false);
  }
});

test('a rerender replaces the previous telemetry content', () => {
  render(telemetry());
  const area = render({ state: 'absent', window: null, sessions: [] });
  assert.deepEqual(texts(area), [ABSENT_TEXT]);
});

test('the telemetry panel sits inside the health view after the resolved incidents and carries the fixed note', () => {
  const health = PAGE.slice(PAGE.indexOf('id="view-health"'));
  assert.equal((PAGE.match(/id="health-telemetry"/g) ?? []).length, 1);
  assert.equal((PAGE.match(/id="health-telemetry-body"/g) ?? []).length, 1);
  assert.ok(health.indexOf('id="health-telemetry"') > health.indexOf('id="health-incidents-resolved"'));
  assert.ok(health.includes('<h2>Agent telemetry</h2>'));
  assert.ok(health.includes('Only telemetry metadata is displayed. Cost is approximate where reported; a dash means unavailable.'));
});

test('mixed hosts with the same session ID retain distinct labels and render unavailable quantities as dashes', () => {
  const rows = [session(), session({ host: 'codex', input_tokens: null, output_tokens: 0, cost_usd: null, active_seconds: null }),
    session({ host: 'copilot', input_tokens: 0, output_tokens: null, cost_usd: null, active_seconds: null, api_errors: 5 })];
  const normalized = dashboard.normalizeTelemetry(telemetry({ sessions: rows }));
  assert.deepEqual(plain(normalized.sessions.map(row => row.host)), ['claude-code', 'codex', 'copilot']);
  const rendered = find(render(telemetry({ sessions: rows })), 'tbody')[0].children;
  const cells = rendered.map(row => find(row, 'td').map(cell => cell.textContent));
  assert.deepEqual(cells.map(row => row[0]), ['Claude Code', 'Codex', 'Copilot']);
  assert.deepEqual(cells[1].slice(5, 8), ['— / 0', '—', '—']);
  assert.deepEqual(cells[2].slice(5, 8), ['0 / —', '—', '—']);
  assert.equal(rendered[2].className, 'telemetry-alert');
});
