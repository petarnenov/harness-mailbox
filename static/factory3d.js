// Factory tab host for the Unity WebGL build. Hooks called by app.js: factorySetShown, factorySetScope, factoryRefresh.
// Unity reports back through window.factory3dReport.

const factory3dBridge = 'FactoryBridge';
const factory3dBuild = '/unity/Build/';
const factory3dSpeeds = ['0.5', '1', '2', '4'];
const factory3dTexts = {
  loading: 'Loading the factory…',
  startFailed: '3D view could not start',
  dataFailed: 'Factory data could not be loaded.',
  empty: 'No tasks on the floor',
  replaying: 'Replaying task',
  currentState: 'Current state',
  pauseButton: 'Pause',
  playButton: 'Play',
  soundOn: 'Sound on',
  soundOff: 'Sound off',
  soundOnIcon: '🔊',
  soundOffIcon: '🔇'
};
const factory3dStatusTexts = {
  'factory.ok': () => factory3dTexts.currentState,
  'factory.loading': () => factory3dTexts.loading,
  'factory.unavailable': () => factory3dTexts.dataFailed,
  'factory.invalid': () => factory3dTexts.dataFailed,
  'factory.empty': () => factory3dTexts.empty,
  'factory.replaying': () => factory3dTexts.replaying
};
const factory3dView = {
  instance: null,
  opening: false,
  opened: false,
  failed: false,
  paused: false,
  sound: false,
  queued: new Map(),
  sent: new Map()
};

function factory3dElement(id) {
  return document.getElementById(id);
}

function factory3dTheme() {
  return document.documentElement.dataset.theme === 'light' ? 'light' : 'dark';
}

function factory3dMode() {
  return factory3dElement('demo').checked ? 'demo' : 'live';
}

function factory3dSpeedFrom(value) {
  return factory3dSpeeds.includes(String(value)) ? String(value) : factory3dSpeeds[0];
}

function factory3dList(value) {
  return Array.isArray(value) ? value : [];
}

function factory3dScopeFrom(selection) {
  const source = selection && typeof selection === 'object' ? selection : {};
  const ids = factory3dList(source.scopedTasks).map(task => (task && typeof task.id === 'string' ? task.id : '')).filter(Boolean);
  const taskIds = [...new Set(ids)].sort();
  const valued = [source.p, source.e, source.taskId, source.team, source.q].some(value => typeof value === 'string' && value !== '');
  const limited = valued || factory3dList(source.invalid).length > 0;
  return { limited, taskIds, key: limited ? JSON.stringify(taskIds) : 'open' };
}

// ---- messages to Unity ----

function factory3dDeliver(method, value) {
  factory3dView.instance.SendMessage(factory3dBridge, method, value);
}

function factory3dSend(method, value) {
  if (factory3dView.instance) factory3dDeliver(method, value);
  else factory3dView.queued.set(method, value);
}

function factory3dSendState(method, value) {
  if (factory3dView.sent.get(method) === value && !factory3dView.queued.has(method)) return;
  factory3dView.sent.set(method, value);
  factory3dSend(method, value);
}

function factory3dSyncEnvironment() {
  factory3dSendState('SetMode', factory3dMode());
  factory3dSendState('SetTheme', factory3dTheme());
  factory3dSendState('SetSound', factory3dView.sound ? '1' : '0');
}

function factory3dFlushQueue() {
  const order = ['SetMode', 'SetTheme', 'SetScope', 'SetSpeed', 'SetSound', 'Pause', 'SetShown', 'Replay', 'Refresh'];
  const queued = factory3dView.queued;
  order.filter(method => queued.has(method)).forEach(method => factory3dDeliver(method, queued.get(method)));
  queued.clear();
}

// ---- messages from Unity ----

function factory3dNewOption(value, label) {
  const option = document.createElement('option');
  option.value = value;
  option.textContent = label;
  return option;
}

function factory3dFillReplayOptions(tasks) {
  const select = factory3dElement('factory-replay');
  const previous = select.value;
  const options = tasks.map(task => factory3dNewOption(task.task_id, task.title + ' · ' + task.task_id.slice(0, 8)));
  select.replaceChildren(factory3dNewOption('', factory3dTexts.currentState), ...options);
  select.value = tasks.some(task => task.task_id === previous) ? previous : '';
  factory3dUpdatePauseButton();
}

function factory3dTasksFrom(report) {
  return factory3dList(report.tasks).filter(task => task && typeof task.task_id === 'string' && typeof task.title === 'string');
}

function factory3dShowStatus(text) {
  factory3dElement('factory-status').textContent = text;
}

function factory3dReport(json) {
  let report;
  try {
    report = JSON.parse(json);
  } catch (error) {
    console.warn('factory3d: unreadable report', error);
    return;
  }
  if (!report || typeof report !== 'object' || factory3dView.failed) return;
  const text = Object.hasOwn(factory3dStatusTexts, report.status) ? factory3dStatusTexts[report.status] : null;
  if (text) factory3dShowStatus(text());
  factory3dFillReplayOptions(factory3dTasksFrom(report));
}

// ---- controls ----

function factory3dUpdatePauseButton() {
  const button = factory3dElement('factory-pause');
  button.textContent = factory3dView.paused ? factory3dTexts.playButton : factory3dTexts.pauseButton;
  button.disabled = factory3dElement('factory-replay').value === '';
  factory3dUpdateActionButtons();
}

function factory3dUpdateActionButtons() {
  const view = factory3dView;
  const unavailable = !view.opened || view.failed;
  const replaying = factory3dElement('factory-replay').value !== '';
  factory3dElement('factory-call-secretary').disabled = unavailable || replaying;
  factory3dElement('factory-kick-worker').disabled = unavailable || replaying;
  factory3dElement('factory-sound').disabled = unavailable;
}

function factory3dCallSecretary() {
  factory3dSend('CallSecretary', '');
}

function factory3dKickWorker() {
  factory3dSend('KickWorker', '');
}

function factory3dToggleSound() {
  const view = factory3dView;
  view.sound = !view.sound;
  const button = factory3dElement('factory-sound');
  button.textContent = view.sound ? factory3dTexts.soundOnIcon : factory3dTexts.soundOffIcon;
  button.setAttribute('aria-pressed', String(view.sound));
  button.setAttribute('aria-label', view.sound ? factory3dTexts.soundOn : factory3dTexts.soundOff);
  factory3dSendState('SetSound', view.sound ? '1' : '0');
}

function factory3dTogglePause() {
  factory3dView.paused = !factory3dView.paused;
  factory3dSendState('Pause', factory3dView.paused ? '1' : '0');
  factory3dUpdatePauseButton();
}

function factory3dChooseSpeed() {
  factory3dSendState('SetSpeed', factory3dSpeedFrom(factory3dElement('factory-speed').value));
}

function factory3dChooseReplay() {
  factory3dView.paused = false;
  factory3dSendState('Pause', '0');
  factory3dSend('Replay', factory3dElement('factory-replay').value);
  factory3dUpdatePauseButton();
}

function factory3dFollowTheme() {
  setTimeout(() => factory3dSendState('SetTheme', factory3dTheme()), 0);
}

function factory3dListen() {
  factory3dElement('factory-pause').addEventListener('click', factory3dTogglePause);
  factory3dElement('factory-speed').addEventListener('change', factory3dChooseSpeed);
  factory3dElement('factory-replay').addEventListener('change', factory3dChooseReplay);
  factory3dElement('factory-call-secretary').addEventListener('click', factory3dCallSecretary);
  factory3dElement('factory-kick-worker').addEventListener('click', factory3dKickWorker);
  factory3dElement('factory-sound').addEventListener('click', factory3dToggleSound);
  factory3dElement('theme-toggle').addEventListener('click', factory3dFollowTheme);
}

// ---- starting the build ----

function factory3dFail(error) {
  console.warn('factory3d: start failed', error);
  factory3dView.failed = true;
  factory3dView.opening = false;
  factory3dShowStatus(factory3dTexts.startFailed);
  factory3dUpdateActionButtons();
}

function factory3dCreateCanvas() {
  const canvas = document.createElement('canvas');
  canvas.id = 'factory3d-canvas';
  canvas.tabIndex = -1;
  if (!document.createElement('canvas').getContext('webgl2')) throw new Error('webgl2 unavailable');
  factory3dElement('factory-content').replaceChildren(canvas);
  return canvas;
}

function factory3dLoadLoader() {
  return new Promise((resolve, reject) => {
    const script = document.createElement('script');
    script.src = factory3dBuild + 'unity.loader.js';
    script.onload = resolve;
    script.onerror = () => {
      script.remove();
      reject(new Error('unity loader failed to load'));
    };
    document.head.appendChild(script);
  });
}

// Returning true stops the Unity loader from calling window.alert with the raw message.
function factory3dRuntimeError(message) {
  factory3dFail(message);
  return true;
}

// Route the checked-in Unity player's live API request through this instance's transport.
function factory3dBindMailbox(module, mailbox) {
  const livePath = '/api/factory?mode=live';
  const target = new URL(livePath, location.href);
  const liveUrl = target.href;
  target.searchParams.set('mailbox', mailbox);
  const fetchWithProgress = module.fetchWithProgress.bind(module);
  module.fetchWithProgress = (url, options) => {
    const liveFactory = options?.method === 'GET' && (url === livePath || url === liveUrl);
    return fetchWithProgress(liveFactory ? target.href : url, options);
  };
}

function factory3dConfig() {
  const mailbox = new URLSearchParams(location.search).get('mailbox');
  return {
    dataUrl: factory3dBuild + 'unity.data',
    frameworkUrl: factory3dBuild + 'unity.framework.js',
    codeUrl: factory3dBuild + 'unity.wasm',
    streamingAssetsUrl: '/unity/StreamingAssets',
    companyName: 'harness-mailbox',
    productName: 'Factory',
    productVersion: '1',
    errorHandler: factory3dRuntimeError,
    ...(mailbox && mailbox !== 'default' ? { preRun: [module => factory3dBindMailbox(module, mailbox)] } : {})
  };
}

async function factory3dStartInstance() {
  const canvas = factory3dCreateCanvas();
  await factory3dLoadLoader();
  return window.createUnityInstance(canvas, factory3dConfig());
}

async function factory3dOpen() {
  const view = factory3dView;
  if (view.opening || view.opened) return;
  view.opening = true;
  view.failed = false;
  factory3dShowStatus(factory3dTexts.loading);
  try {
    view.instance = await factory3dStartInstance();
  } catch (error) {
    factory3dFail(error);
    return;
  }
  factory3dListen();
  factory3dSyncEnvironment();
  factory3dFlushQueue();
  factory3dSend('Refresh', '');
  view.opening = false;
  view.opened = true;
  factory3dUpdateActionButtons();
}

// Hooks called by app.js.
function factorySetShown(shown) {
  factory3dSendState('SetShown', shown ? '1' : '0');
  if (!shown) return;
  factory3dSyncEnvironment();
  if (!factory3dView.opened) factory3dOpen();
}

function factorySetScope(selection) {
  const scope = factory3dScopeFrom(selection);
  factory3dSendState('SetScope', JSON.stringify(scope));
}

function factoryRefresh() {
  if (!factory3dView.opened) return;
  factory3dSyncEnvironment();
  factory3dSend('Refresh', '');
}

window.factory3dReport = factory3dReport;
