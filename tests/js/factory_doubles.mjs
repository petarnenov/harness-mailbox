import vm from 'node:vm';
import { readFileSync } from 'node:fs';

export const flush = () => new Promise(resolve => setImmediate(resolve));

export function okResponse(body) {
  const text = JSON.stringify(body);
  return { ok: true, status: 200, text: () => Promise.resolve(text), json: () => Promise.resolve(JSON.parse(text)) };
}

// ---- inert page: elements by id, listeners a test can fire, a fetch the test settles ----

class ElementDouble {
  constructor(page, tagName) {
    this.page = page;
    this.tagName = tagName;
    this.textContent = '';
    this.hidden = false;
    this.disabled = false;
    this.value = '';
    this.checked = false;
    this.open = false;
    this.style = {};
    this.dataset = {};
    this.attributes = new Map();
    this.children = [];
    this.listeners = {};
    this.clientWidth = 0;
    this.clientHeight = 0;
    this.scrollTop = 0;
    this.offsetWidth = 0;
    this.offsetHeight = 0;
    this.removed = false;
    this.classList = { add() {}, remove() {}, toggle() {}, contains: () => false };
  }

  set innerHTML(markup) { this.page.markupWrites.push(markup); }
  get innerHTML() { return ''; }

  addEventListener(name, handler) { (this.listeners[name] = this.listeners[name] || []).push(handler); }
  fire(name, event = {}) { (this.listeners[name] || []).forEach(handler => handler(event)); }
  appendChild(child) { this.children.push(child); return child; }
  append(...items) { items.forEach(item => this.children.push(item)); }
  replaceChildren(...items) { this.children = [...items]; }
  prepend(...items) { this.children.unshift(...items); }
  setAttribute(name, value) { this.attributes.set(name, String(value)); }
  getAttribute(name) { return this.attributes.get(name); }
  removeAttribute(name) { this.attributes.delete(name); }
  remove() { this.removed = true; }
  focus() {}
  showModal() { this.open = true; }
  close() { this.open = false; }
}

export function createPage() {
  const page = {
    markupWrites: [],
    elements: new Map(),
    requests: [],
    scripts: [],
    windowListeners: {},
    location: { search: '', hash: '', href: 'http://dashboard.test/' }
  };
  page.warnings = [];
  page.sink = new ElementDouble(page, 'sink');
  page.element = id => {
    if (!page.elements.has(id)) page.elements.set(id, new ElementDouble(page, 'div'));
    return page.elements.get(id);
  };
  page.document = {
    getElementById: id => page.element(id),
    createElement: tag => new ElementDouble(page, tag),
    createElementNS: (_namespace, tag) => new ElementDouble(page, tag),
    createTextNode: text => ({ textContent: String(text) }),
    head: { appendChild: script => { page.scripts.push(script); return script; } },
    documentElement: { dataset: { theme: 'dark' } },
    querySelector: () => page.sink,
    querySelectorAll: () => [],
    activeElement: page.sink
  };
  page.window = {
    innerWidth: 1000,
    innerHeight: 800,
    scrollTo() {},
    addEventListener: (name, handler) => { (page.windowListeners[name] = page.windowListeners[name] || []).push(handler); }
  };
  page.context = vm.createContext({
    document: page.document,
    window: page.window,
    location: page.location,
    history: { pushState() {} },
    localStorage: { getItem: () => null, setItem() {} },
    fetch: url => new Promise((resolve, reject) => page.requests.push({ url: String(url), resolve, reject })),
    setInterval: () => 0,
    setTimeout: callback => { queueMicrotask(callback); return 0; },
    clearInterval() {},
    clearTimeout() {},
    URL,
    URLSearchParams,
    console: { warn: (...args) => page.warnings.push(args.map(String).join(' ')) }
  });
  page.runScript = url => vm.runInContext(readFileSync(url, 'utf8'), page.context, { filename: url.href });
  page.eval = code => vm.runInContext(code, page.context);
  page.call = (name, ...args) => {
    page.context.callArguments = args;
    const json = vm.runInContext('JSON.stringify(' + name + '(...callArguments))', page.context);
    return json === undefined ? undefined : JSON.parse(json);
  };
  page.fireWindow = (name, event = {}) => (page.windowListeners[name] || []).forEach(handler => handler(event));
  page.requestTo = prefix => page.requests.filter(request => request.url.startsWith(prefix));
  page.elementTexts = () => [...page.elements.values()].flatMap(element => [element.textContent, ...element.children.map(child => child.textContent)]);
  return page;
}

// ---- Unity WebGL stand-in: records the canvas, the loader script, the config and every SendMessage ----

export function installUnity(page, { webgl = true } = {}) {
  const unity = { calls: [], creates: [], failure: null };
  const makeElement = page.document.createElement;
  page.document.createElement = tag => {
    const element = makeElement(tag);
    if (tag === 'canvas') {
      element.contextRequests = [];
      element.getContext = name => {
        element.contextRequests.push(name);
        return webgl && name === 'webgl2' ? {} : null;
      };
    }
    return element;
  };
  unity.instance = { SendMessage: (...args) => unity.calls.push(args) };
  page.window.createUnityInstance = (canvas, config) => {
    unity.creates.push({ canvas, config });
    return unity.failure ? Promise.reject(unity.failure) : Promise.resolve(unity.instance);
  };
  unity.methods = () => unity.calls.map(call => call[1]);
  unity.loaderLoaded = async () => {
    await flush();
    page.scripts.at(-1).onload();
    await flush();
  };
  return unity;
}
