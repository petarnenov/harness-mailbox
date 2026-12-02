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

// Minimal real nodes so textContent, className and children can be asserted.
function recordingNode(tag) {
  const node = {
    tag,
    textContent: '',
    className: '',
    dataset: {},
    children: [],
    append(...items) { node.children.push(...items); },
  };
  return node;
}

function loadDashboard() {
  const inert = inertElement();
  const document = new Proxy({}, {
    get: (_target, property) => (property === 'createElement' ? recordingNode : inert),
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
  vm.runInContext('data = {issues: []}', context);
  return context;
}

const dashboard = loadDashboard();

function task(orphanRisk) {
  return {
    id: '12345678-aaaa', title: 'Plain work', status: 'open', project: 'p', teams: [],
    issue_keys: [], unresolved_issue_keys: [], blockers: [], evidenced: false,
    updated_at: '2026-12-01T10:00:00Z', source: 'mailbox', orphan_risk: orphanRisk,
  };
}

function badgeTexts(orphanRisk) {
  const badges = dashboard.orphanRiskBadge({ orphan_risk: orphanRisk });
  return Array.from(badges, (badge) => badge.textContent);
}

test('orphaned reason shows the explicit takeover text', () => {
  assert.deepEqual(badgeTexts({ reason: 'orphaned' }), ['Orphaned · needs explicit takeover']);
});

test('badge is a status span marked as orphan risk', () => {
  const [badge] = dashboard.orphanRiskBadge({ orphan_risk: { reason: 'orphaned' } });
  assert.equal(badge.tag, 'span');
  assert.equal(badge.className, 'status orphan-risk');
});

test('unresponsive owner shows the missed round count', () => {
  for (const [missed, shown] of [[4, '4'], [95, '95'], [96, '96+'], [200, '96+']]) {
    assert.deepEqual(
      badgeTexts({ reason: 'owner_unresponsive', missed_rounds: missed }),
      [`Orphan risk · owner missed ${shown} status rounds`],
      String(missed),
    );
  }
});

test('no badge for null, unknown reason or invalid missed_rounds', () => {
  const cases = [
    null,
    undefined,
    { reason: 'something_else' },
    { reason: 'owner_unresponsive' },
    { reason: 'owner_unresponsive', missed_rounds: '5' },
    { reason: 'owner_unresponsive', missed_rounds: -1 },
    { reason: 'owner_unresponsive', missed_rounds: 1.5 },
  ];
  for (const risk of cases) {
    assert.deepEqual(badgeTexts(risk), [], JSON.stringify(risk));
    assert.equal(dashboard.orphanRiskText(risk), null, JSON.stringify(risk));
  }
});

test('task card shows the badge when orphan_risk is set', () => {
  const card = dashboard.taskCard(task({ reason: 'orphaned' }));
  const texts = card.children.map((child) => child.textContent);
  assert.ok(texts.includes('Orphaned · needs explicit takeover'));
});

test('task card without orphan risk has no badge and keeps its content', () => {
  for (const risk of [null, undefined]) {
    const card = dashboard.taskCard(task(risk));
    assert.equal(card.children.some((child) => /orphan/i.test(child.className + child.textContent)), false);
    const texts = card.children.map((child) => child.textContent);
    assert.deepEqual(texts.slice(0, 4), [
      'Local task · 12345678', 'Plain work', 'open', 'p · Unassigned · No Jira mapping recorded',
    ]);
    assert.equal(texts[4], 'No linked issue · original estimate and worked time unavailable');
  }
});

test('badge sits right after title, status and project line', () => {
  const card = dashboard.taskCard(task({ reason: 'orphaned' }));
  assert.equal(card.children[4].className, 'status orphan-risk');
});
