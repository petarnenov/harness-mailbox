import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { createPage, flush, installUnity, okResponse } from './factory_doubles.mjs';

const APP_URL = new URL('../../static/app.js', import.meta.url);
const FACTORY_URL = new URL('../../static/factory3d.js', import.meta.url);
const GOVERNANCE_URL = new URL('../../static/governance.js', import.meta.url);
const PAGE_URL = new URL('../../static/index.html', import.meta.url);
const MAILBOXES = [
  { id: 'default', name: 'Default mailbox' },
  { id: 'managed:alpha', name: 'Alpha workspace' },
  { id: 'managed:beta', name: 'Beta workspace' },
];
const ORIGIN = 'http://dashboard.test';

function openPage(path) {
  const page = createPage();
  const location = new URL(path, ORIGIN);
  const navigations = [];
  Object.assign(page.location, {
    href: location.href,
    origin: location.origin,
    search: location.search,
    hash: location.hash,
    assign: url => navigations.push(new URL(url, ORIGIN)),
  });
  for (const id of ['team', 'project', 'epic']) {
    const select = page.element(id);
    Object.defineProperty(select, 'options', { get: () => select.children });
  }
  page.runScript(APP_URL);
  return { page, navigations };
}

function queryOf(page, path) {
  const request = page.requestTo(path).at(-1);
  assert.ok(request, `expected a fetch for ${path}`);
  return new URL(request.url, ORIGIN).searchParams;
}

function answerCatalog(page, payload = { mailboxes: MAILBOXES }) {
  const catalog = page.requestTo('/api/mailboxes').at(-1);
  assert.ok(catalog, 'expected a mailbox catalog request');
  catalog.resolve(okResponse(payload));
  return flush();
}

test('the served page contains a labelled mailbox selector', () => {
  const html = readFileSync(PAGE_URL, 'utf8');
  const controls = html.match(/<select\b[^>]*\bid="mailbox"[^>]*>/g);
  assert.equal(controls?.length, 1);
  assert.match(html, /<label\b[^>]*>\s*Mailbox\s*(?:<\/label>\s*)?<select\b[^>]*\bid="mailbox"/);
});

test('mailbox deep links select the catalog entry and scope live dashboard and context reads', async () => {
  const { page } = openPage('/?mailbox=managed%3Abeta#overview');
  await answerCatalog(page);
  const selector = page.element('mailbox');
  assert.deepEqual(selector.children.map(option => [option.value, option.textContent]),
    MAILBOXES.map(option => [option.id, option.name]));
  assert.equal(selector.value, 'managed:beta');
  assert.equal(selector.disabled, false);
  assert.equal(queryOf(page, '/api/dashboard').get('mailbox'), 'managed:beta');
  page.eval('fetchContextPack("WORK-1", "live")');
  assert.equal(queryOf(page, '/api/context').get('mailbox'), 'managed:beta');
  assert.equal(queryOf(page, '/api/context').get('node'), 'issue:WORK-1');
  page.eval('fetchContextPack("WORK-1", "demo")');
  assert.equal(queryOf(page, '/api/context').has('mailbox'), false);
});

test('switching mailbox navigates to a fresh document with no previous mailbox filters', async () => {
  const { page, navigations } = openPage('/?mailbox=managed%3Aalpha&team=BE&project=one&epic=E-1&search=old&focus=task%3AT1&subtree=1&graph=hierarchy#factory');
  await answerCatalog(page);
  const selector = page.element('mailbox');
  selector.value = 'managed:beta';
  selector.fire('change', { target: selector });
  assert.equal(navigations.length, 1);
  assert.equal(navigations[0].searchParams.get('mailbox'), 'managed:beta');
  assert.equal(navigations[0].hash, '#factory');
  assert.equal(navigations[0].searchParams.get('graph'), 'hierarchy');
  for (const key of ['team', 'project', 'epic', 'search', 'focus', 'subtree']) {
    assert.equal(navigations[0].searchParams.has(key), false, key);
  }
  selector.value = 'default';
  selector.fire('change', { target: selector });
  assert.equal(navigations.length, 2);
  assert.equal(navigations[1].searchParams.has('mailbox'), false);
});

test('managed demo changes use fresh pages and remember the selected live mailbox', async () => {
  const live = openPage('/?mailbox=managed%3Abeta&project=one&focus=task%3AT1#factory');
  await answerCatalog(live.page);
  live.page.eval('data = { mode: "live", projects: [{ id: "one" }] }');
  const liveToggle = live.page.element('demo');
  liveToggle.checked = true;
  liveToggle.fire('change');
  assert.equal(live.page.requestTo('/api/dashboard').length, 1);
  assert.equal(live.navigations.length, 1);
  const demoUrl = live.navigations[0];
  assert.equal(demoUrl.searchParams.get('mode'), 'demo');
  assert.equal(demoUrl.searchParams.get('mailbox'), 'managed:beta');
  assert.equal(demoUrl.searchParams.has('project'), false);
  assert.equal(demoUrl.searchParams.has('focus'), false);
  assert.equal(demoUrl.hash, '#factory');

  const demo = openPage(demoUrl.href);
  await answerCatalog(demo.page);
  const selector = demo.page.element('mailbox');
  assert.equal(selector.value, 'managed:beta');
  assert.equal(selector.disabled, true);
  assert.equal(queryOf(demo.page, '/api/dashboard').get('mode'), 'demo');
  assert.equal(queryOf(demo.page, '/api/dashboard').has('mailbox'), false);
  demo.page.requestTo('/api/dashboard').at(-1).reject(new Error('Synthetic connection failure'));
  await flush();
  assert.equal(demo.page.eval('data === undefined'), true);
  assert.equal(demo.page.element('error').hidden, false);
  assert.match(demo.page.element('error').textContent, /Check the mailbox mount and try again/);

  const demoToggle = demo.page.element('demo');
  demoToggle.checked = false;
  demoToggle.fire('change');
  assert.equal(demo.page.requestTo('/api/dashboard').length, 1);
  assert.equal(demo.navigations.length, 1);
  assert.notEqual(demo.navigations[0].searchParams.get('mode'), 'demo');
  assert.equal(demo.navigations[0].hash, '#factory');
  const back = openPage(demo.navigations[0].href);
  await answerCatalog(back.page);
  assert.equal(back.page.element('mailbox').value, 'managed:beta');
  assert.equal(back.page.element('mailbox').disabled, false);
  assert.equal(queryOf(back.page, '/api/dashboard').get('mode'), 'live');
  assert.equal(queryOf(back.page, '/api/dashboard').get('mailbox'), 'managed:beta');
});

test('governance requests the selected live mailbox and the independent demo endpoint', async () => {
  const { page } = openPage('/?mailbox=managed%3Abeta');
  page.runScript(GOVERNANCE_URL);
  page.eval('governanceLoad()');
  assert.equal(queryOf(page, '/api/governance').get('mailbox'), 'managed:beta');
  page.element('demo').checked = true;
  page.eval('governanceLoad()');
  assert.equal(queryOf(page, '/api/governance').get('mode'), 'demo');
  assert.equal(queryOf(page, '/api/governance').has('mailbox'), false);
});

test('comparison baselines for the same filters stay separate for each live mailbox', () => {
  const baseline = (id, mode) => {
    const { page } = openPage(`/?mailbox=${encodeURIComponent(id)}`);
    page.eval(`data = {mode: ${JSON.stringify(mode)}}`);
    return page.call('comparisonKey', { p: 'shared', hideCompleted: true });
  };
  assert.notEqual(baseline('managed:alpha', 'live'), baseline('managed:beta', 'live'));
  assert.notEqual(baseline('managed:alpha', 'live'), baseline('default', 'live'));
  assert.equal(baseline('managed:alpha', 'demo'), baseline('default', 'demo'));
});

test('Unity transport scopes only the same-origin live factory GET and preserves its options', async () => {
  const { page } = openPage('/?mailbox=managed%3Abeta#overview');
  const unity = installUnity(page);
  page.runScript(FACTORY_URL);
  page.eval('factorySetShown(true)');
  await unity.loaderLoaded();
  const { config } = unity.creates[0];
  const seen = [];
  const module = {
    fetchWithProgress(url, options) {
      assert.equal(this, module);
      seen.push([url, options]);
    },
  };
  assert.equal(config.preRun.length, 1);
  config.preRun[0](module);
  const get = { method: 'GET', onProgress() {} };
  for (const [url, options] of [
    ['/api/factory?mode=live', get],
    [`${ORIGIN}/api/factory?mode=live`, get],
    ['/api/factory?mode=demo', get],
    ['https://elsewhere.test/api/factory?mode=live', get],
    ['/api/factory?mode=live', { method: 'POST' }],
    ['/unity/Build/unity.data', undefined],
  ]) module.fetchWithProgress(url, options);
  assert.deepEqual(seen.map(([url]) => url), [
    `${ORIGIN}/api/factory?mode=live&mailbox=managed%3Abeta`,
    `${ORIGIN}/api/factory?mode=live&mailbox=managed%3Abeta`,
    '/api/factory?mode=demo',
    'https://elsewhere.test/api/factory?mode=live',
    '/api/factory?mode=live',
    '/unity/Build/unity.data',
  ]);
  assert.equal(seen[0][1], get);
});
