import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import { join } from 'node:path';
import vm from 'node:vm';

const distDir = fileURLToPath(new URL('../dist/', import.meta.url));
const EXT_ID = 'workflowcapture-test-ext-id';

function createChromeHarness(initialStorage = {}, initialPermissions = []) {
  const storage = structuredClone(initialStorage);
  const permissions = new Set(initialPermissions);
  const downloads = [];
  const registeredScripts = [];
  const unregisteredScripts = [];
  const executedScripts = [];
  const listeners = { onMessage: [], onAdded: [], onUpdated: [] };

  const chromeMock = {
    runtime: {
      id: EXT_ID,
      getURL: path => `chrome-extension://${EXT_ID}/${path}`,
      getManifest: () => ({}),
      onMessage: { addListener: fn => listeners.onMessage.push(fn) },
    },
    storage: {
      local: {
        get: async keys => {
          if (keys === null || keys === undefined) return structuredClone(storage);
          const list = Array.isArray(keys) ? keys : [keys];
          const out = {};
          for (const k of list) {
            if (k in storage) out[k] = structuredClone(storage[k]);
          }
          return out;
        },
        set: async items => {
          for (const [k, v] of Object.entries(items)) {
            storage[k] = structuredClone(v);
          }
        },
      },
    },
    permissions: {
      contains: async ({ origins = [] }) => origins.every(o => permissions.has(o)),
      onAdded: { addListener: fn => listeners.onAdded.push(fn) },
    },
    scripting: {
      executeScript: async opts => {
        executedScripts.push(opts);
        return [];
      },
      registerContentScripts: async scripts => {
        registeredScripts.push(...scripts);
      },
      unregisterContentScripts: async opts => {
        unregisteredScripts.push(opts);
      },
    },
    downloads: {
      download: async opts => {
        downloads.push(opts);
        return 1;
      },
    },
    tabs: {
      get: async tabId => ({ id: tabId, url: 'https://new-app.example.test/home' }),
      onUpdated: { addListener: fn => listeners.onUpdated.push(fn) },
    },
  };

  async function sendMessage(message, sender) {
    assert.ok(listeners.onMessage.length > 0, 'Expected runtime.onMessage listener');
    return await new Promise(resolve => {
      listeners.onMessage[0](message, sender, resolve);
    });
  }

  return {
    chromeMock,
    storage,
    permissions,
    downloads,
    registeredScripts,
    unregisteredScripts,
    executedScripts,
    sendMessage,
  };
}

// 1. SEC-005: Manifest must NOT statically declare content_scripts for all sites.
{
  const manifest = JSON.parse(await readFile(join(distDir, 'manifest.json'), 'utf8'));
  assert.equal(
    manifest.content_scripts,
    undefined,
    'SEC-005: manifest.json must not declare static content_scripts across all sites',
  );
}

// 2. SEC-005: Control and event sender validation in background.js.
{
  const harness = createChromeHarness(
    {
      active: true,
      tab_id: 1,
      allowed_origins: ['https://good.example.test'],
      recording: {
        version: '1',
        id: 'rec-sec-005',
        events: [{ kind: 'navigate', url: 'https://good.example.test/', timestamp: 1 }],
      },
    },
    ['https://good.example.test/*', 'https://evil-page.example.test/*'],
  );
  globalThis.chrome = harness.chromeMock;
  await import(`../dist/background.js?t=sec005-${Date.now()}`);

  const evilTabSender = {
    id: EXT_ID,
    tab: { id: 999, url: 'https://evil-page.example.test/' },
    url: 'https://evil-page.example.test/',
    origin: 'https://evil-page.example.test',
  };

  for (const msg of [
    { type: 'state' },
    { type: 'arm', url: 'https://evil-page.example.test/', tabId: 999 },
    { type: 'disarm' },
    { type: 'start', url: 'https://evil-page.example.test/', tabId: 999 },
    { type: 'stop' },
    { type: 'export' },
  ]) {
    const res = await harness.sendMessage(msg, evilTabSender);
    assert.equal(res.ok, false, `SEC-005: control message ${msg.type} from tab sender must be rejected`);
  }
  assert.equal(harness.downloads.length, 0, 'SEC-005: tab sender must not trigger download');
  assert.equal(harness.storage.active, true, 'SEC-005: tab sender must not stop recording');

  const externalExtSender = { id: 'other-extension-id' };
  const extRes = await harness.sendMessage({ type: 'export' }, externalExtSender);
  assert.equal(extRes.ok, false, 'SEC-005: external extension sender must be rejected');
  assert.equal(harness.downloads.length, 0);

  // Event from same tabId=1 but different iframe origin or wrong extension id or navigate kind must be rejected.
  const evilIframeSender = {
    id: EXT_ID,
    tab: { id: 1, url: 'https://good.example.test/' },
    url: 'https://evil-iframe.example.test/frame',
    origin: 'https://evil-iframe.example.test',
  };
  const iframeRes = await harness.sendMessage(
    {
      type: 'event',
      event: { kind: 'click', url: 'https://evil-iframe.example.test/frame', timestamp: 2, selectors: [{ kind: 'css', value: '#x' }] },
    },
    evilIframeSender,
  );
  assert.equal(iframeRes.ok, false, 'SEC-005: event from non-allowed origin must be rejected');

  const forgedNavRes = await harness.sendMessage(
    {
      type: 'event',
      event: { kind: 'navigate', url: 'https://good.example.test/forged', timestamp: 3 },
    },
    {
      id: EXT_ID,
      tab: { id: 1, url: 'https://good.example.test/' },
      url: 'https://good.example.test/',
      origin: 'https://good.example.test',
    },
  );
  assert.equal(forgedNavRes.ok, false, 'SEC-005: content script must not forge navigate events');
  assert.equal(harness.storage.recording.events.length, 1);
}

// 3. SEC-005: content.js must ignore events with isTrusted: false.
{
  const contentScript = await readFile(join(distDir, 'content.js'), 'utf8');
  const docListeners = {};
  const sentMessages = [];
  class FakeElement {
    constructor(tag, attrs = {}) {
      this.localName = tag;
      this.tagName = tag.toUpperCase();
      this.nodeType = 1;
      this.attrs = attrs;
      this.id = attrs.id || '';
      this.name = attrs.name || '';
      this.type = attrs.type || '';
      this.value = attrs.value || '';
      this.innerText = attrs.text || '';
      this.textContent = attrs.text || '';
      this.classList = [];
      this.parentElement = null;
      this.children = [];
    }
    getAttribute(k) { return this.attrs[k] ?? null; }
    closest(sel) {
      if (sel.includes('button') && this.localName === 'button') return this;
      return null;
    }
  }
  class FakeInputElement extends FakeElement {}
  const button = new FakeElement('button', { id: 'btn1', text: 'Save' });
  const input = new FakeInputElement('input', { id: 'cust', name: 'customer', type: 'text', value: 'Acme' });

  const sandbox = {
    globalThis: null,
    location: { href: 'https://good.example.test/form' },
    Element: FakeElement,
    HTMLInputElement: FakeInputElement,
    HTMLTextAreaElement: class extends FakeElement {},
    HTMLSelectElement: class extends FakeElement {},
    CSS: { escape: v => v },
    document: {
      addEventListener: (type, fn) => { docListeners[type] = fn; },
      querySelector: () => null,
      querySelectorAll: sel => (sel === '#btn1' || sel === '#cust' ? [{}] : []),
    },
    chrome: {
      runtime: {
        sendMessage: async msg => {
          sentMessages.push(msg);
          return { ok: true };
        },
      },
    },
    crypto: globalThis.crypto,
  };
  sandbox.globalThis = sandbox;
  vm.runInNewContext(contentScript, sandbox, { filename: 'content.js' });

  docListeners.click({ isTrusted: false, target: button });
  docListeners.input({ isTrusted: false, target: input });
  docListeners.change({ isTrusted: false, target: input });
  assert.equal(sentMessages.length, 0, 'SEC-005: untrusted DOM events must be ignored');

  docListeners.click({ isTrusted: true, target: button });
  docListeners.input({ isTrusted: true, target: input });
  assert.equal(sentMessages.length, 2, 'SEC-005: trusted DOM events must be recorded');
}

// 4. SEC-008: URL credential stripping + sensitive() detection for aria-labelledby, wrapped label, and PCI/OTP autocomplete.
{
  const { RecorderCore, sensitive } = await import(`../dist/core.js?t=sec008-${Date.now()}`);
  const rec = new RecorderCore(new Set(['https://app.example.test']));
  rec.add({
    kind: 'navigate',
    url: 'https://user:pw@app.example.test/cb?token=SYNTH_TOKEN&api_key=SYNTH_KEY#access_token=SYNTH_FRAG',
    timestamp: 1,
  });
  rec.add({
    kind: 'navigate',
    url: 'https://app.example.test/cb?token=SYNTH_TOKEN&api_key=SYNTH_KEY&tab=overview#access_token=SYNTH_FRAG',
    timestamp: 2,
  });
  const exported = rec.export();
  assert.equal(exported.events.length, 1);
  assert.equal(exported.events[0].url, 'https://app.example.test/cb?tab=overview');

  const prevDoc = globalThis.document;
  try {
    globalThis.document = {
      querySelector: () => null,
      getElementById: id => (id === 'lbl-secret' ? { textContent: 'API Secret' } : null),
    };
    const ariaLabelledByEl = {
      type: 'text',
      hidden: false,
      name: 'field1',
      id: 'field1',
      autocomplete: '',
      getAttribute: attr => (attr === 'aria-labelledby' ? 'lbl-secret' : null),
    };
    assert.equal(sensitive(ariaLabelledByEl), true, 'SEC-008: aria-labelledby sensitive label must be detected');
  } finally {
    globalThis.document = prevDoc;
  }

  const ccInput = {
    type: 'text',
    hidden: false,
    name: 'f2',
    id: 'f2',
    autocomplete: 'cc-number',
    getAttribute: () => null,
  };
  assert.equal(sensitive(ccInput), true, 'SEC-008: autocomplete=cc-number must be detected as sensitive');

  const otpInput = {
    type: 'text',
    hidden: false,
    name: 'f3',
    id: 'f3',
    autocomplete: 'one-time-code',
    getAttribute: () => null,
  };
  assert.equal(sensitive(otpInput), true, 'SEC-008: autocomplete=one-time-code must be detected as sensitive');
}

// 5. SEC-012: Storage lifecycle resets allowed_origins on new start and clears on stop.
{
  const harness = createChromeHarness(
    {
      active: true,
      tab_id: 1,
      allowed_origins: ['https://old-app.example.test', 'https://new-app.example.test'],
      recording: {
        version: '1',
        id: 'old-rec-id',
        events: [{ kind: 'navigate', url: 'https://old-app.example.test/', timestamp: 1 }],
      },
    },
    ['https://old-app.example.test/*', 'https://new-app.example.test/*'],
  );
  globalThis.chrome = harness.chromeMock;
  await import(`../dist/background.js?t=sec012-${Date.now()}`);

  const popupSender = { id: EXT_ID, url: `chrome-extension://${EXT_ID}/popup.html` };
  const startRes = await harness.sendMessage(
    { type: 'start', url: 'https://new-app.example.test/home', tabId: 1 },
    popupSender,
  );
  assert.equal(startRes.ok, true);
  assert.deepEqual(
    harness.storage.allowed_origins,
    ['https://new-app.example.test'],
    'SEC-012: start must reset allowed_origins strictly to the started origin',
  );
  assert.notEqual(harness.storage.recording.id, 'old-rec-id', 'SEC-012: start must create a fresh recording session');

  const oldOriginEventRes = await harness.sendMessage(
    {
      type: 'event',
      event: { kind: 'click', url: 'https://old-app.example.test/btn', timestamp: 2, selectors: [{ kind: 'css', value: '#b' }] },
    },
    {
      id: EXT_ID,
      tab: { id: 1, url: 'https://old-app.example.test/btn' },
      url: 'https://old-app.example.test/btn',
      origin: 'https://old-app.example.test',
    },
  );
  assert.equal(oldOriginEventRes.ok, false, 'SEC-012: event from prior session origin must be rejected');
  assert.equal(harness.storage.recording.events.length, 1);

  const stopRes = await harness.sendMessage({ type: 'stop' }, popupSender);
  assert.equal(stopRes.ok, true);
  assert.deepEqual(harness.storage.allowed_origins, [], 'SEC-012: stop must clear allowed_origins');
  assert.ok(harness.unregisteredScripts.length > 0, 'SEC-005/SEC-012: stop must unregister dynamic content script');
  assert.ok(
    harness.registeredScripts.some(s => Array.isArray(s.matches) && s.matches.length === 1 && s.matches[0] === 'https://new-app.example.test/*'),
    'SEC-005: dynamic content script must only match granted origin',
  );
}

// 6. Observe events and same-document navigation_source attribution.
{
  const harness = createChromeHarness(
    {
      active: true,
      tab_id: 1,
      allowed_origins: ['https://spa.example.test'],
      recording: {
        version: '1',
        id: 'rec-spa',
        events: [{ kind: 'navigate', url: 'https://spa.example.test/#Account/list', timestamp: 1, context: { navigation_source: 'existing_tab' } }],
      },
    },
    ['https://spa.example.test/*'],
  );
  globalThis.chrome = harness.chromeMock;
  const listeners = [];
  const origAdd = harness.chromeMock.tabs.onUpdated.addListener;
  harness.chromeMock.tabs.onUpdated.addListener = fn => {
    listeners.push(fn);
    origAdd(fn);
  };
  await import(`../dist/background.js?t=spa-${Date.now()}`);

  const sender = {
    id: EXT_ID,
    tab: { id: 1, url: 'https://spa.example.test/#Account/list' },
    url: 'https://spa.example.test/#Account/list',
    origin: 'https://spa.example.test',
  };

  const clickRes = await harness.sendMessage(
    {
      type: 'event',
      event: { kind: 'click', url: 'https://spa.example.test/#Account/list', timestamp: 2, selectors: [{ kind: 'css', value: '#save-btn' }] },
    },
    sender,
  );
  assert.equal(clickRes.ok, true);

  const observeRes = await harness.sendMessage(
    {
      type: 'event',
      event: { kind: 'observe', url: 'https://spa.example.test/#Account/list', timestamp: 3, selectors: [{ kind: 'css', value: '#saved-name' }], value: 'Acme Corp' },
    },
    sender,
  );
  assert.equal(observeRes.ok, true);

  const badObserveRes = await harness.sendMessage(
    {
      type: 'event',
      event: { kind: 'observe', url: 'https://spa.example.test/#Account/list', timestamp: 4, selectors: [{ kind: 'css', value: '#saved-name' }], value: 'ab' },
    },
    sender,
  );
  assert.equal(badObserveRes.ok, true);

  listeners[0](1, { url: 'https://spa.example.test/#Account/view/42' }, { id: 1, url: 'https://spa.example.test/#Account/view/42' });
  await new Promise(resolve => setTimeout(resolve, 20));

  const events = harness.storage.recording.events;
  assert.equal(events.length, 4);
  assert.equal(events[1].kind, 'click');
  assert.equal(events[2].kind, 'observe');
  assert.equal(events[2].value, 'Acme Corp');
  assert.equal(events[3].kind, 'navigate');
  assert.equal(events[3].url, 'https://spa.example.test/#Account/view/42');
  assert.deepEqual(events[3].context, { navigation_source: 'ui' });
}

console.log('extension security regression tests passed');
