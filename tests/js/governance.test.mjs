import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createPage, flush, okResponse } from './factory_doubles.mjs';

const APP_URL = new URL('../../static/app.js', import.meta.url);
const GOVERNANCE_URL = new URL('../../static/governance.js', import.meta.url);
const UNAVAILABLE = 'Governance data unavailable';
const HOSTILE = '<img src=x onerror=alert(1)>"\'&';

function newPage({ withApp = false } = {}) {
  const page = createPage();
  page.runScript(GOVERNANCE_URL);
  if (withApp) page.runScript(APP_URL);
  return page;
}

function area(page) { return page.element('governance-content'); }
function walk(node) { return [node, ...(node.children || []).flatMap(walk)]; }
function texts(node) { return walk(node).map(item => item.textContent).filter(text => text); }
function byTag(node, tag) { return walk(node).filter(item => item.tagName === tag); }
function byClass(node, name) { return walk(node).filter(item => item.className === name); }
function rowsOf(table) { return byTag(table, 'tr').filter(row => byTag(row, 'td').length).map(row => byTag(row, 'td').map(cell => cell.textContent)); }
function headersOf(table) { return byTag(table, 'th').map(cell => cell.textContent); }
function tableWith(page, firstHeader, secondHeader) {
  return byTag(area(page), 'table').find(table => headersOf(table)[0] === firstHeader && (!secondHeader || headersOf(table)[1] === secondHeader));
}

function decision(overrides = {}) {
  return { decided_at: '2026-12-02T10:00:00Z', folder: 'GEO-123', task: 'task-1', kind: 'review', verdict: 'accepted',
    verdict_label: 'accepted', decided_by: 'orchestrator', path: 'decisions/GEO-123/a.json', ...overrides };
}

function audit(overrides = {}) {
  return { created_at: '2026-12-02T10:05:00Z', project: 'atlas', task_id: 'T-1', operation: 'dispatch', allowed: true, reasons: [], ...overrides };
}

function payload(overrides = {}) {
  return {
    warnings: [],
    decisions: { counts: { accepted: 1, changes_requested: 2, blocked: 3, other: 4 }, total: 10, partial: false, items: [decision()] },
    dispatch_audit: {
      counts: { allowed: 5, denied: 6 }, partial: false, items: [audit(), audit({ allowed: false, task_id: 'T-2', reasons: ['Unmet prerequisite', 'Other gate reason'] })],
      by_project: [{ project: 'atlas', allowed: 5, denied: 6 }, { project: null, allowed: 0, denied: 1 }],
      by_task: [{ task_id: 'T-1', project: 'atlas', allowed: 1, denied: 0, last_at: '2026-12-02T10:05:00Z' }, { task_id: 'T-2', project: null, allowed: 0, denied: 1, last_at: null }],
      by_task_total: 2, denial_reasons: [{ reason: 'Unmet prerequisite', count: 4 }]
    },
    ...overrides
  };
}

function render(page, value) { page.context.__payload = value; page.eval('governanceRender(__payload)'); }

async function settleLoad(page, index, response) {
  page.requests[index].resolve(response);
  await flush();
}

test('malformed payloads show only the fixed unavailable text', () => {
  const page = newPage();
  const decisions = payload().decisions;
  const cases = {
    null: null, string: 'x', array: [], 'no decisions': { dispatch_audit: payload().dispatch_audit },
    'no audit': { decisions }, 'counts missing': payload({ decisions: { ...decisions, counts: null } }),
    'audit counts missing': payload({ dispatch_audit: { ...payload().dispatch_audit, counts: [] } }),
    'items not array': payload({ decisions: { ...decisions, items: {} } }),
    'item not object': payload({ decisions: { ...decisions, items: ['x'] } }),
    'by_task null item': payload({ dispatch_audit: { ...payload().dispatch_audit, by_task: [null] } }),
    'reasons missing': payload({ dispatch_audit: { ...payload().dispatch_audit, denial_reasons: undefined } })
  };
  for (const [name, value] of Object.entries(cases)) {
    render(page, value);
    assert.deepEqual(texts(area(page)), [UNAVAILABLE], name);
    assert.equal(byTag(area(page), 'table').length, 0, name);
  }
});

test('fetch failure and non-OK responses show the same fixed text without error details', async () => {
  for (const settle of [
    request => request.reject(new TypeError('socket secret detail')),
    request => request.resolve({ ok: false, status: 500, json: () => Promise.resolve({ error: 'secret server detail' }) }),
    request => request.resolve({ ok: true, json: () => Promise.reject(new SyntaxError('bad json secret')) })
  ]) {
    const page = newPage();
    const loading = page.eval('governanceLoad()');
    settle(page.requests[0]);
    await loading;
    assert.deepEqual(texts(area(page)), [UNAVAILABLE]);
  }
});

test('the verdict label appears in parentheses only when it differs from the verdict', () => {
  const page = newPage();
  const items = [
    decision({ verdict: 'accepted', verdict_label: 'accepted' }), decision({ verdict: 'other', verdict_label: 'approved' }),
    decision({ verdict: 'blocked', verdict_label: null }), decision({ verdict: 'changes_requested', verdict_label: 'changes_requested' }),
    decision({ verdict: 'unknown-bucket', verdict_label: undefined })
  ];
  render(page, payload({ decisions: { ...payload().decisions, items } }));
  const verdicts = rowsOf(tableWith(page, 'Time', 'Task / issue')).map(row => row[3]);
  assert.deepEqual(verdicts, ['Accepted', 'Other (approved)', 'Blocked', 'Changes requested', 'Other']);
});

test('decisions say who recorded them and use the folder for the Task / issue column', () => {
  const page = newPage();
  const items = [
    decision({ decided_by: 'orchestrator' }), decision({ decided_by: 'user', folder: undefined, task: 'only-task' }),
    decision({ folder: '', task: undefined, kind: undefined, decided_at: undefined, path: undefined })
  ];
  render(page, payload({ decisions: { ...payload().decisions, items } }));
  const table = tableWith(page, 'Time', 'Task / issue');
  assert.deepEqual(headersOf(table), ['Time', 'Task / issue', 'Kind', 'Verdict', 'By', 'Record']);
  const rows = rowsOf(table);
  assert.deepEqual(rows[0], ['2026-12-02T10:00:00Z', 'GEO-123', 'review', 'Accepted', 'Recorded by the orchestrator', 'decisions/GEO-123/a.json']);
  assert.deepEqual([rows[1][1], rows[1][4]], ['only-task', 'User']);
  assert.deepEqual([rows[2][0], rows[2][1], rows[2][2], rows[2][5]], Array(4).fill('not recorded'));
  assert.ok(texts(area(page)).includes('Decisions recorded by the orchestrator in decisions/. They are not human approval unless marked By: user.'));
});

test('decision counts render as chips and a missing count shows a question mark', () => {
  const page = newPage();
  render(page, payload({ decisions: { ...payload().decisions, counts: { accepted: 1, changes_requested: -1, blocked: 'x', other: 4 }, total: NaN } }));
  const chips = byClass(area(page), 'gov-chip').map(chip => chip.textContent);
  assert.deepEqual(chips.slice(0, 5), ['Accepted 1', 'Changes requested ?', 'Blocked ?', 'Other 4', 'Total ?']);
  assert.deepEqual(chips.slice(5), ['Allowed 5', 'Denied 6']);
});

test('a partial ledger or audit shows the fixed partial note and a complete one does not', () => {
  const page = newPage();
  const base = payload();
  render(page, base);
  assert.equal(texts(area(page)).filter(text => text === 'Partial: newest 5000 records').length, 0);
  render(page, payload({ decisions: { ...base.decisions, partial: true } }));
  assert.equal(texts(area(page)).filter(text => text === 'Partial: newest 5000 records').length, 1);
  render(page, payload({ decisions: { ...base.decisions, partial: true }, dispatch_audit: { ...base.dispatch_audit, partial: true } }));
  assert.equal(texts(area(page)).filter(text => text === 'Partial: newest 5000 records').length, 2);
});

test('empty decisions and an empty audit show their fixed messages and no tables', () => {
  const page = newPage();
  const base = payload();
  render(page, payload({
    decisions: { ...base.decisions, items: [] },
    dispatch_audit: { ...base.dispatch_audit, items: [], by_project: [], by_task: [], denial_reasons: [] }
  }));
  const shown = texts(area(page));
  assert.ok(shown.includes('No decisions recorded.'));
  assert.ok(shown.includes('No dispatch gate records.'));
  assert.equal(byTag(area(page), 'table').length, 0);
  assert.ok(shown.includes('Factory-wide: ignores the team, project and task filters.'));
});

test('denied dispatch rows are styled and allowed rows are not', () => {
  const page = newPage();
  render(page, payload());
  const table = tableWith(page, 'Time', 'Project');
  assert.deepEqual(headersOf(table), ['Time', 'Project', 'Task / issue', 'Operation', 'Result', 'Reasons']);
  const rows = byTag(table, 'tr').filter(row => byTag(row, 'td').length);
  assert.deepEqual(rows.map(row => row.className || ''), ['', 'gov-denied']);
  assert.deepEqual(rowsOf(table), [
    ['2026-12-02T10:05:00Z', 'atlas', 'T-1', 'dispatch', 'Allowed', '—'],
    ['2026-12-02T10:05:00Z', 'atlas', 'T-2', 'dispatch', 'Denied', 'Unmet prerequisite; Other gate reason']
  ]);
});

test('non-boolean allowed is treated as denied and unknown operations and odd reasons are tolerated', () => {
  const page = newPage();
  const items = [audit({ allowed: 'true', operation: 'rm -rf', project: null, task_id: undefined, created_at: undefined, reasons: [1, null, 'kept'] })];
  render(page, payload({ dispatch_audit: { ...payload().dispatch_audit, items } }));
  assert.deepEqual(rowsOf(tableWith(page, 'Time', 'Project')), [['not recorded', 'No project', 'not recorded', 'other', 'Denied', 'kept']]);
});

test('by-project, by-task and denial reasons are rendered', () => {
  const page = newPage();
  render(page, payload());
  assert.deepEqual(rowsOf(tableWith(page, 'Project', 'Allowed')), [['atlas', '5', '6'], ['No project', '0', '1']]);
  const byTask = tableWith(page, 'Task / issue', 'Project');
  assert.deepEqual(headersOf(byTask), ['Task / issue', 'Project', 'Allowed', 'Denied', 'Last record']);
  assert.deepEqual(rowsOf(byTask), [['T-1', 'atlas', '1', '0', '2026-12-02T10:05:00Z'], ['T-2', 'No project', '0', '1', 'not recorded']]);
  const items = byTag(area(page), 'li').map(item => item.textContent);
  assert.deepEqual(items, ['Unmet prerequisite — 4']);
  assert.equal(texts(area(page)).some(text => text.startsWith('Showing ')), false);
});

test('a truncated task list states how many tasks are shown, and no denials says so', () => {
  const page = newPage();
  const base = payload().dispatch_audit;
  render(page, payload({ dispatch_audit: { ...base, by_task_total: 7, denial_reasons: [] } }));
  const shown = texts(area(page));
  assert.ok(shown.includes('Showing 2 of 7 tasks.'));
  assert.ok(shown.includes('No denials recorded.'));
  assert.equal(byTag(area(page), 'li').length, 0);
  render(page, payload({ dispatch_audit: { ...base, denial_reasons: [{ reason: undefined, count: 'x' }] } }));
  assert.deepEqual(byTag(area(page), 'li').map(item => item.textContent), ['not recorded — ?']);
  render(page, payload({ dispatch_audit: { ...base, by_project: [{ allowed: 'x', denied: -2 }], by_task: [{}] } }));
  assert.deepEqual(rowsOf(tableWith(page, 'Project', 'Allowed')), [['No project', '?', '?']]);
});

test('data quality warnings are listed and non-string warnings are dropped', () => {
  const page = newPage();
  render(page, payload({ warnings: ['decisions/x.json: skipped', 7, null] }));
  const shown = texts(area(page));
  assert.ok(shown.includes('Data quality'));
  assert.deepEqual(byTag(area(page), 'li').filter(item => item.textContent.includes('skipped')).map(item => item.textContent), ['decisions/x.json: skipped']);
  render(page, payload({ warnings: 'nope' }));
  assert.equal(texts(area(page)).includes('Data quality'), false);
});

test('hostile strings are only ever set as text and never as markup or attributes', () => {
  const page = newPage();
  const base = payload();
  const hostile = payload({
    warnings: [HOSTILE],
    decisions: { ...base.decisions, items: [decision({ folder: HOSTILE, kind: HOSTILE, verdict_label: HOSTILE, verdict: 'other', path: HOSTILE })] },
    dispatch_audit: { ...base.dispatch_audit,
      items: [audit({ project: HOSTILE, task_id: HOSTILE, reasons: [HOSTILE], allowed: false })],
      by_project: [{ project: HOSTILE, allowed: 1, denied: 1 }],
      by_task: [{ task_id: HOSTILE, project: HOSTILE, allowed: 1, denied: 1, last_at: HOSTILE }],
      denial_reasons: [{ reason: HOSTILE, count: 1 }] }
  });
  render(page, hostile);
  const nodes = walk(area(page));
  assert.deepEqual(page.markupWrites, []);
  assert.ok(nodes.filter(node => node.textContent.includes(HOSTILE)).length >= 8);
  assert.equal(nodes.some(node => node.attributes.size > 0), false);
  assert.equal(nodes.some(node => (node.className || '').includes('<')), false);
});

test('a stale response is dropped when a newer request has started', async () => {
  const page = newPage();
  const first = page.eval('governanceLoad()');
  const second = page.eval('governanceLoad()');
  assert.equal(page.requests.length, 2);
  page.requests[1].resolve(okResponse(payload()));
  await second;
  const afterNewer = texts(area(page));
  page.requests[0].resolve(okResponse({ broken: true }));
  await first;
  assert.deepEqual(texts(area(page)), afterNewer);
  assert.notEqual(afterNewer[0], UNAVAILABLE);

  const third = page.eval('governanceLoad()');
  const fourth = page.eval('governanceLoad()');
  page.requests[3].reject(new Error('x'));
  await fourth;
  page.requests[2].resolve(okResponse(payload()));
  await third;
  assert.deepEqual(texts(area(page)), [UNAVAILABLE]);
});

test('the fetch URL carries the mode and loading text shows only before the first success', async () => {
  const page = newPage();
  page.element('demo').checked = true;
  const first = page.eval('governanceLoad()');
  assert.deepEqual(texts(area(page)), ['Loading governance data…']);
  assert.equal(page.requests[0].url, '/api/governance?mode=demo');
  await settleLoad(page, 0, okResponse(payload()));
  await first;
  assert.equal(page.eval('governanceLoaded'), true);
  page.element('demo').checked = false;
  const second = page.eval('governanceLoad()');
  assert.equal(page.requests[1].url, '/api/governance?mode=live');
  assert.equal(texts(area(page)).includes('Loading governance data…'), false, 'the previous data stays while refreshing');
  await settleLoad(page, 1, okResponse(payload()));
  await second;
});

test('opening the tab fetches once, staying open does not refetch, and governanceRefresh runs only while shown', async () => {
  const page = newPage();
  assert.equal(page.eval('governanceRefresh()'), undefined);
  assert.equal(page.requests.length, 0);

  const opening = page.eval('governanceSetShown(true)');
  assert.equal(page.requests.length, 1);
  assert.equal(page.eval('governanceSetShown(true)'), undefined);
  assert.equal(page.requests.length, 1);
  await settleLoad(page, 0, okResponse(payload()));
  await opening;

  const refreshing = page.eval('governanceRefresh()');
  assert.equal(page.requests.length, 2);
  await settleLoad(page, 1, okResponse(payload()));
  await refreshing;

  page.eval('governanceSetShown(false)');
  assert.equal(page.eval('governanceRefresh()'), undefined);
  assert.equal(page.requests.length, 2);
  page.eval('governanceSetShown(true)');
  assert.equal(page.requests.length, 3);
});

test('app.js wiring: the governance hash opens the tab, loads once, and leaving hides it', async () => {
  const page = newPage({ withApp: true });
  const govRequests = () => page.requestTo('/api/governance');
  assert.equal(govRequests().length, 0);

  page.location.hash = '#governance';
  page.fireWindow('hashchange');
  assert.equal(govRequests().length, 1);
  assert.equal(govRequests()[0].url, '/api/governance?mode=live');

  page.location.hash = '#governance';
  page.fireWindow('hashchange');
  assert.equal(govRequests().length, 1, 'reselecting the open tab does not refetch');

  page.location.hash = '#health';
  page.fireWindow('hashchange');
  assert.equal(page.eval('governanceShown'), false);
  page.location.hash = '#governance';
  page.fireWindow('hashchange');
  assert.equal(govRequests().length, 2, 'reopening refetches');
});

test('app.js wiring: a successful dashboard refresh refetches governance only while the tab is shown', async () => {
  const page = newPage({ withApp: true });
  const dashboard = {
    mode: 'live', generated_at: '2026-01-01T00:00:00Z', warnings: [], reported_statistics: [], epics: [],
    totals: { scope_complete: true }, estimate_method: { low: 1, likely: 2, high: 3, review_multiplier: 1 },
    projects: [], issues: [], tasks: [], graph: { nodes: [], edges: [] }
  };
  await settleLoad(page, page.requests.findIndex(request => request.url.startsWith('/api/dashboard')), okResponse(dashboard));
  assert.equal(page.requestTo('/api/governance').length, 0, 'hidden tab: no governance request');

  page.location.hash = '#governance';
  page.fireWindow('hashchange');
  assert.equal(page.requestTo('/api/governance').length, 1);
  page.element('refresh').fire('click');
  await flush();
  const dashboardRequests = page.requestTo('/api/dashboard');
  dashboardRequests[dashboardRequests.length - 1].resolve(okResponse(dashboard));
  await flush();
  assert.equal(page.requestTo('/api/governance').length, 2, 'refresh while shown refetches governance');
});

test('app.js alone still selects the governance view without the governance script', () => {
  const page = createPage();
  page.runScript(APP_URL);
  assert.equal(page.eval('typeof governanceSetShown'), 'undefined');
  page.location.hash = '#governance';
  page.fireWindow('hashchange');
  assert.equal(page.requestTo('/api/governance').length, 0);
});
