import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createPage, flush, installUnity } from './factory_doubles.mjs';

const FACTORY3D_URL = new URL('../../static/factory3d.js', import.meta.url);
const FIXED_FAILURE = '3D view could not start';
const RAW_ERROR = 'TypeError: raw https://evil.test/unity.loader.js at /data/secret.json';
const LOADER_SRC = '/unity/Build/unity.loader.js';

function newHost(options) {
  const page = createPage();
  const unity = installUnity(page, options);
  page.runScript(FACTORY3D_URL);
  const status = () => page.element('factory-status').textContent;
  const show = shown => page.eval('factorySetShown(' + shown + ')');
  const open = async () => {
    show(true);
    await unity.loaderLoaded();
  };
  const report = body => page.eval('factory3dReport(' + JSON.stringify(typeof body === 'string' ? body : JSON.stringify(body)) + ')');
  const lastScope = () => JSON.parse(unity.calls.filter(call => call[1] === 'SetScope').at(-1)[2]);
  return { page, unity, status, show, open, report, lastScope };
}

function assertNoRawErrorVisible(page) {
  const visible = [...page.elementTexts(), ...page.markupWrites].join('\n');
  for (const fragment of ['TypeError', 'evil.test', '/data/secret.json', 'raw']) {
    assert.ok(!visible.includes(fragment), fragment);
  }
}

test('the three hooks and the report callback are defined', () => {
  const { page } = newHost();
  for (const name of ['factorySetShown', 'factorySetScope', 'factoryRefresh']) assert.equal(page.eval('typeof ' + name), 'function', name);
  assert.equal(typeof page.window.factory3dReport, 'function');
});

test('showing the tab loads the loader as a script src only and starts the build with the fixed urls', async () => {
  const { page, unity, status } = newHost();
  page.eval('factorySetShown(true)');
  assert.equal(status(), 'Loading the factory…');
  await flush();

  assert.equal(page.scripts.length, 1);
  assert.equal(page.scripts[0].src, LOADER_SRC);
  assert.equal(page.scripts[0].textContent, '');
  assert.equal(page.scripts[0].innerHTML, '');
  assert.deepEqual(page.markupWrites, []);
  page.scripts[0].onload();
  await flush();

  assert.equal(unity.creates.length, 1);
  const { canvas, config } = unity.creates[0];
  assert.equal(page.element('factory-content').children[0], canvas);
  assert.deepEqual([canvas.id, canvas.tabIndex], ['factory3d-canvas', -1]);
  assert.deepEqual(canvas.contextRequests, [], 'the probe uses another canvas, so Unity gets a canvas without a context');
  assert.deepEqual([config.dataUrl, config.frameworkUrl, config.codeUrl],
    ['/unity/Build/unity.data', '/unity/Build/unity.framework.js', '/unity/Build/unity.wasm']);
  assert.equal(typeof config.errorHandler, 'function');
});

test('calls before the instance exists are queued and flushed in the fixed order', async () => {
  const { page, unity, show, open } = newHost();
  page.eval("factorySetScope({ p: 'proj' })");
  page.eval("factory3dSend('Refresh', '')");
  page.eval("factory3dSend('Replay', 'task-1')");
  page.eval("factory3dSend('Pause', '0')");
  page.eval("factory3dSend('SetSpeed', '2')");
  assert.deepEqual(unity.calls, []);

  await open();

  assert.deepEqual(unity.methods().slice(-10), ['SetMode', 'SetTheme', 'SetScope', 'SetSpeed', 'SetSound', 'Pause', 'SetShown', 'Replay', 'Refresh', 'Refresh']);
  assert.deepEqual(unity.methods().slice(0, 2), ['SetMode', 'SetTheme']);
  assert.equal(page.eval('factory3dView.queued.size'), 0);
  show(true);
  assert.equal(unity.creates.length, 1, 'an opened view is not started twice');
});

test('every message to Unity goes to the FactoryBridge object with a string value', async () => {
  const { page, unity, open } = newHost();
  await open();
  page.eval("factorySetScope({ p: 'x' })");
  page.eval('factoryRefresh()');
  page.eval('factorySetShown(false)');

  assert.ok(unity.calls.length >= 6);
  for (const [object, method, value] of unity.calls) {
    assert.equal(object, 'FactoryBridge');
    assert.equal(typeof method, 'string');
    assert.equal(typeof value, 'string', method);
  }
  assert.deepEqual(unity.calls.at(-1), ['FactoryBridge', 'SetShown', '0']);
});

test('shown, mode and theme follow the page and an unchanged value is not sent twice', async () => {
  const { page, unity, open, show } = newHost();
  page.element('demo').checked = true;
  page.document.documentElement.dataset.theme = 'light';
  await open();
  const sentOf = method => unity.calls.filter(call => call[1] === method).map(call => call[2]);

  assert.deepEqual([...new Set(sentOf('SetMode'))], ['demo']);
  assert.deepEqual([...new Set(sentOf('SetTheme'))], ['light']);
  assert.deepEqual(sentOf('SetShown').at(-1), '1');
  const before = unity.calls.length;
  show(true);
  assert.deepEqual(unity.calls.length, before, 'the same shown value and environment are not resent');
  page.element('demo').checked = false;
  page.document.documentElement.dataset.theme = 'dark';
  page.eval('factoryRefresh()');
  assert.deepEqual(unity.calls.slice(before), [
    ['FactoryBridge', 'SetMode', 'live'], ['FactoryBridge', 'SetTheme', 'dark'], ['FactoryBridge', 'Refresh', '']]);
});

test('refresh before the view is open does nothing', () => {
  const { page, unity } = newHost();
  page.eval('factoryRefresh()');
  assert.deepEqual([unity.calls, page.scripts.length], [[], 0]);
});

test('hiding the tab before it was ever shown queues the hidden state without starting the build', () => {
  const { page, unity, show } = newHost();
  show(false);
  assert.deepEqual([page.scripts.length, unity.calls, page.eval("factory3dView.queued.get('SetShown')")], [0, [], '0']);
});

test('scope for an open selection lists no limit and the sorted unique task ids', async () => {
  const { page, open, lastScope } = newHost();
  await open();
  page.eval("factorySetScope({ p: '', e: '', taskId: '', team: '', q: '', invalid: [], scopedTasks: [{ id: 'b' }, { id: 'a' }, { id: 'b' }, { id: 7 }, null, {}] })");

  assert.deepEqual(lastScope(), { limited: false, taskIds: ['a', 'b'], key: 'open' });
});

test('scope for a limited selection carries the sorted ids as its key', async () => {
  const { page, open, lastScope, unity } = newHost();
  await open();
  const fields = { p: 'proj', e: 'epic', taskId: 't', team: 'BE', q: 'text' };
  for (const [field, value] of Object.entries(fields)) {
    page.context.selection = { [field]: value, scopedTasks: [{ id: 'tb' }, { id: 'ta' }] };
    page.eval('factorySetScope(selection)');
    assert.deepEqual(lastScope(), { limited: true, taskIds: ['ta', 'tb'], key: '["ta","tb"]' }, field);
  }
  const sent = unity.calls.length;
  page.eval('factorySetScope(selection)');
  assert.equal(unity.calls.length, sent, 'the same scope is not resent');
});

test('scope for an invalid selection is limited with no task', async () => {
  const { page, open, lastScope } = newHost();
  await open();
  page.eval("factorySetScope({ invalid: ['bad'], scopedTasks: [] })");

  assert.deepEqual(lastScope(), { limited: true, taskIds: [], key: '[]' });
});

test('scope from a selection that is not an object is open and empty', async () => {
  const { page, open, lastScope } = newHost();
  await open();
  for (const selection of ['null', 'undefined', "'text'", '5', '{ scopedTasks: 3, invalid: 4 }']) {
    page.eval('factorySetScope(' + selection + ')');
    assert.deepEqual(lastScope(), { limited: false, taskIds: [], key: 'open' }, selection);
  }
});

test('status keys map to fixed texts and unknown keys leave the text unchanged', async () => {
  const { open, report, status } = newHost();
  await open();
  const expected = {
    'factory.ok': 'Current state', 'factory.loading': 'Loading the factory…', 'factory.unavailable': 'Factory data could not be loaded.',
    'factory.invalid': 'Factory data could not be loaded.', 'factory.empty': 'No tasks on the floor', 'factory.replaying': 'Replaying task'
  };
  for (const [key, text] of Object.entries(expected)) {
    report({ status: key, tasks: [] });
    assert.equal(status(), text, key);
  }
  for (const key of ['constructor', '__proto__', 'toString', 'factory.other', 5, null]) {
    report({ status: key, tasks: [] });
    assert.equal(status(), 'Replaying task', String(key));
  }
});

test('an unreadable or non-object report is ignored and only warned about', async () => {
  const { page, open, report, status } = newHost();
  await open();
  report({ status: 'factory.empty', tasks: [] });

  report('{not json');
  report('null');
  report('5');

  assert.equal(status(), 'No tasks on the floor');
  assert.equal(page.warnings.length, 1);
  assert.ok(page.warnings[0].startsWith('factory3d: unreadable report'));
});

test('replay options carry titles through textContent only and keep a still-valid selection', async () => {
  const { page, open, report } = newHost();
  await open();
  const markup = '<img src=x onerror=alert(1)>';
  const tasks = [{ task_id: 'abcdefgh-1234', title: markup }, { task_id: 'zz', title: 'Second' },
    { task_id: 5, title: 'bad id' }, { task_id: 'x', title: 7 }, null];

  report({ status: 'factory.ok', tasks });
  const select = page.element('factory-replay');
  assert.deepEqual(select.children.map(option => [option.value, option.textContent]), [
    ['', 'Current state'], ['abcdefgh-1234', markup + ' · abcdefgh'], ['zz', 'Second · zz']]);
  assert.deepEqual(page.markupWrites, []);
  assert.equal(select.value, '');

  select.value = 'zz';
  report({ status: 'factory.ok', tasks });
  assert.equal(select.value, 'zz');
  report({ status: 'factory.ok', tasks: [tasks[0]] });
  assert.equal(select.value, '');
  report({ status: 'factory.ok' });
  assert.deepEqual(select.children.map(option => option.value), ['']);
});

test('the controls send pause, speed and replay and the pause button follows', async () => {
  const { page, unity, open, report } = newHost();
  await open();
  const pause = page.element('factory-pause');
  const select = page.element('factory-replay');
  report({ status: 'factory.ok', tasks: [{ task_id: 'task-1', title: 'One' }] });
  assert.deepEqual([pause.textContent, pause.disabled], ['Pause', true]);

  select.value = 'task-1';
  select.fire('change');
  assert.deepEqual(unity.calls.slice(-2), [['FactoryBridge', 'Pause', '0'], ['FactoryBridge', 'Replay', 'task-1']]);
  assert.deepEqual([pause.textContent, pause.disabled], ['Pause', false]);

  pause.fire('click');
  assert.deepEqual(unity.calls.at(-1), ['FactoryBridge', 'Pause', '1']);
  assert.equal(pause.textContent, 'Play');
  pause.fire('click');
  assert.deepEqual([unity.calls.at(-1)[2], pause.textContent], ['0', 'Pause']);

  const speed = page.element('factory-speed');
  for (const [chosen, sent] of [['4', '4'], ['1', '1'], ['3', '0.5'], ['', '0.5']]) {
    speed.value = chosen;
    speed.fire('change');
    assert.deepEqual(unity.calls.at(-1), ['FactoryBridge', 'SetSpeed', sent], JSON.stringify(chosen));
  }
});

test('the theme button sends the new theme after the page has switched it', async () => {
  const { page, unity, open } = newHost();
  await open();
  page.document.documentElement.dataset.theme = 'light';

  page.element('theme-toggle').fire('click');
  await flush();

  assert.deepEqual(unity.calls.at(-1), ['FactoryBridge', 'SetTheme', 'light']);
});

test('raw loader error shows fixed text', async () => {
  const { page, unity, status, show } = newHost();
  show(true);
  await flush();
  page.scripts[0].onerror(new Error(RAW_ERROR));
  await flush();

  assert.equal(status(), FIXED_FAILURE);
  assert.equal(page.scripts[0].removed, true);
  assert.deepEqual(unity.creates, []);
  assert.equal(page.warnings.length, 1);
  assert.ok(page.warnings[0].includes('start failed') && page.warnings[0].includes('unity loader failed to load'));
  assertNoRawErrorVisible(page);
});

test('webgl2 unsupported shows fixed text', async () => {
  const { page, unity, status, show } = newHost({ webgl: false });
  show(true);
  await flush();

  assert.equal(status(), FIXED_FAILURE);
  assert.equal(page.scripts.length, 0, 'the loader is not fetched without webgl2');
  assert.deepEqual(unity.creates, []);
  assert.ok(page.warnings[0].includes('webgl2 unavailable'));
  assert.deepEqual(page.element('factory-content').children, []);
  assert.deepEqual(page.warnings.length, 1);
});

test('a createUnityInstance rejection shows fixed text and keeps the raw message in the console only', async () => {
  const { page, unity, status, open } = newHost();
  unity.failure = new Error(RAW_ERROR);
  await open();

  assert.equal(status(), FIXED_FAILURE);
  assert.ok(page.warnings[0].includes(RAW_ERROR));
  assertNoRawErrorVisible(page);
  assert.equal(page.eval('factory3dView.opening'), false);
});

test('the runtime error handler shows fixed text, warns with the raw message and returns true', async () => {
  const { page, unity, status, open, report } = newHost();
  await open();
  const { errorHandler } = unity.creates[0].config;

  const handled = errorHandler(RAW_ERROR, 'file.js', 1);

  assert.equal(handled, true);
  assert.equal(status(), FIXED_FAILURE);
  assert.ok(page.warnings[0].includes(RAW_ERROR));
  assertNoRawErrorVisible(page);
  report({ status: 'factory.ok', tasks: [] });
  assert.equal(status(), FIXED_FAILURE, 'a later report does not hide the failure');
});

test('after a failed start the next show tries again and recovers', async () => {
  const { page, unity, status, show } = newHost();
  unity.failure = new Error(RAW_ERROR);
  show(true);
  await unity.loaderLoaded();
  assert.equal(status(), FIXED_FAILURE);

  unity.failure = null;
  show(true);
  await unity.loaderLoaded();

  assert.equal(page.scripts.length, 2);
  assert.equal(page.eval('factory3dView.opened'), true);
  assert.equal(page.eval('factory3dView.failed'), false);
  assert.notEqual(status(), FIXED_FAILURE);
});

test('showing the tab twice while the build starts requests one instance', async () => {
  const { page, unity, show } = newHost();
  show(true);
  show(true);
  await unity.loaderLoaded();

  assert.equal(page.scripts.length, 1);
  assert.equal(unity.creates.length, 1);
});

const ACTIONS = ['factory-call-secretary', 'factory-kick-worker'];
const disabledOf = (page, ids) => ids.map(id => page.element(id).disabled);

test('the action buttons send CallSecretary and KickWorker with an empty value', async () => {
  const { page, unity, open } = newHost();
  await open();

  for (const [id, method] of [['factory-call-secretary', 'CallSecretary'], ['factory-kick-worker', 'KickWorker']]) {
    page.element(id).fire('click');
    page.element(id).fire('click');
    assert.deepEqual(unity.calls.slice(-2), [['FactoryBridge', method, ''], ['FactoryBridge', method, '']], id);
  }
});

test('the action buttons are disabled until the view opens and during a replay', async () => {
  const { page, open, report } = newHost();
  page.eval('factory3dUpdateActionButtons()');
  assert.deepEqual(disabledOf(page, [...ACTIONS, 'factory-sound']), [true, true, true]);

  await open();
  assert.deepEqual(disabledOf(page, [...ACTIONS, 'factory-sound']), [false, false, false]);

  report({ status: 'factory.ok', tasks: [{ task_id: 'task-1', title: 'One' }] });
  const select = page.element('factory-replay');
  select.value = 'task-1';
  select.fire('change');
  assert.deepEqual(disabledOf(page, [...ACTIONS, 'factory-sound']), [true, true, false]);
});

test('the action buttons are enabled again when Show returns to Current state and after a refill resets it', async () => {
  const { page, open, report } = newHost();
  await open();
  const tasks = [{ task_id: 'task-1', title: 'One' }];
  report({ status: 'factory.ok', tasks });
  const select = page.element('factory-replay');

  select.value = 'task-1';
  select.fire('change');
  select.value = '';
  select.fire('change');
  assert.deepEqual(disabledOf(page, ACTIONS), [false, false]);

  select.value = 'task-1';
  select.fire('change');
  assert.deepEqual(disabledOf(page, ACTIONS), [true, true]);
  report({ status: 'factory.ok', tasks: [] });
  assert.equal(select.value, '');
  assert.deepEqual(disabledOf(page, ACTIONS), [false, false]);
});

test('a failed instance disables the action buttons and the sound button', async () => {
  const { page, unity, open } = newHost();
  await open();
  unity.creates[0].config.errorHandler(RAW_ERROR, 'file.js', 1);
  assert.deepEqual(disabledOf(page, [...ACTIONS, 'factory-sound']), [true, true, true]);

  const failing = newHost();
  failing.unity.failure = new Error(RAW_ERROR);
  await failing.open();
  assert.deepEqual(disabledOf(failing.page, [...ACTIONS, 'factory-sound']), [true, true, true]);
});

test('the sound button starts off, toggles icon/aria and sends SetSound', async () => {
  const { page, unity, open } = newHost();
  await open();
  const sound = page.element('factory-sound');
  assert.equal(unity.calls.filter(call => call[1] === 'SetSound').at(-1)[2], '0');

  sound.fire('click');
  assert.deepEqual([sound.textContent, sound.attributes.get('aria-pressed'), sound.attributes.get('aria-label')], ['🔊', 'true', 'Sound on']);
  assert.deepEqual(unity.calls.at(-1), ['FactoryBridge', 'SetSound', '1']);
  sound.fire('click');
  assert.deepEqual([sound.textContent, sound.attributes.get('aria-pressed'), sound.attributes.get('aria-label')], ['🔇', 'false', 'Sound off']);
  assert.deepEqual(unity.calls.at(-1), ['FactoryBridge', 'SetSound', '0']);
});

test('SetSound is queued and flushed after SetSpeed', async () => {
  const { page, unity, open } = newHost();
  page.eval("factory3dSend('SetSpeed', '2')");
  assert.deepEqual(unity.calls, []);

  await open();
  const methods = unity.methods();
  assert.equal(methods.lastIndexOf('SetSound'), methods.indexOf('SetSpeed') + 1);
  assert.deepEqual(unity.calls.at(methods.lastIndexOf('SetSound')), ['FactoryBridge', 'SetSound', '0']);
  assert.equal(page.eval('factory3dView.queued.size'), 0);
});

test('the sound button is enabled after open', async () => {
  const { page, open } = newHost();
  page.eval('factory3dUpdateActionButtons()');
  assert.equal(page.element('factory-sound').disabled, true);
  await open();
  assert.equal(page.element('factory-sound').disabled, false);
});
