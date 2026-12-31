import { RecorderCore, type Event, type Recording, downloadName, originOf, permitted, sanitizeUrl } from './core.js';

type PendingStart = { origin: string; url: string; tabId: number; armedAt: number };

const ARM_TTL_MS = 5 * 60 * 1000;
const UI_NAV_TTL_MS = 5000;
const CONTENT_SCRIPT_ID = 'workflowcapture-content';
const CONTENT_SCRIPT_FILES = ['content.js'];
const CONTROL_MESSAGE_TYPES = new Set(['state', 'arm', 'disarm', 'start', 'stop', 'export']);

let recorder: RecorderCore | null = null;
let hasSession = false;
let allowed = new Set<string>();
let pendingStart: PendingStart | null = null;
let pendingUiNavigationAt = 0;
const state = { active: false, tabId: 0 };
let queue: Promise<void> = Promise.resolve();

function enqueue<T>(fn: () => Promise<T>): Promise<T> {
  const next = queue.then(fn, fn);
  queue = next.then(() => undefined, () => undefined);
  return next;
}

function isExtensionSender(sender: chrome.runtime.MessageSender | undefined): boolean {
  if (!sender || sender.tab) return false;
  if (chrome.runtime?.id && sender.id !== chrome.runtime.id) return false;
  if (sender.url) {
    const baseUrl = chrome.runtime?.getURL?.('');
    if (baseUrl && !sender.url.startsWith(baseUrl)) return false;
  }
  return true;
}

function matchPatternForOrigin(origin: string): string {
  const u = new URL(origin);
  return `${u.protocol}//${u.hostname}/*`;
}

async function load(): Promise<void> {
  const data = await chrome.storage.local.get(['allowed_origins', 'recording', 'active', 'tab_id', 'pending_start', 'ui_nav_at']);
  allowed = new Set(Array.isArray(data.allowed_origins) ? data.allowed_origins : []);
  state.active = !!data.active;
  state.tabId = typeof data.tab_id === 'number' ? data.tab_id : 0;
  pendingStart = data.pending_start && typeof data.pending_start === 'object' ? (data.pending_start as PendingStart) : null;
  pendingUiNavigationAt = typeof data.ui_nav_at === 'number' ? data.ui_nav_at : 0;
  recorder = new RecorderCore(allowed);
  const stored = data.recording as Recording | undefined;
  if (stored && Array.isArray(stored.events)) {
    hasSession = true;
    if (typeof stored.id === 'string' && stored.id) recorder.recording.id = stored.id;
    recorder.recording.events = stored.events;
  } else {
    hasSession = false;
  }
}

async function save(): Promise<void> {
  await chrome.storage.local.set({
    allowed_origins: [...allowed],
    recording: hasSession ? recorder?.export() : null,
    active: state.active,
    tab_id: state.tabId,
    pending_start: pendingStart,
    ui_nav_at: pendingUiNavigationAt,
  });
}

async function syncDynamicContentScript(origin: string | null): Promise<void> {
  if (!chrome.scripting?.unregisterContentScripts || !chrome.scripting?.registerContentScripts) return;
  await chrome.scripting.unregisterContentScripts({ ids: [CONTENT_SCRIPT_ID] }).catch(() => undefined);
  if (!origin) return;
  await chrome.scripting.registerContentScripts([
    {
      id: CONTENT_SCRIPT_ID,
      matches: [matchPatternForOrigin(origin)],
      js: CONTENT_SCRIPT_FILES,
      runAt: 'document_start',
      persistAcrossSessions: false,
    },
  ]);
}

async function injectContentScript(tabId: number): Promise<void> {
  await chrome.scripting.executeScript({ target: { tabId }, files: CONTENT_SCRIPT_FILES });
}

async function activateRecording(url: string, tabId: number): Promise<void> {
  const origin = originOf(url);
  if (!origin) throw new Error('Use an HTTP or HTTPS tab');
  const granted = await chrome.permissions.contains({ origins: [`${origin}/*`] });
  if (!granted) throw new Error(`Host permission not granted for ${origin}`);

  pendingStart = null;
  if (state.active && state.tabId === tabId && allowed.size === 1 && allowed.has(origin) && hasSession && recorder) {
    await syncDynamicContentScript(origin).catch(() => undefined);
    await injectContentScript(tabId).catch(() => undefined);
    await save();
    return;
  }

  allowed = new Set([origin]);
  recorder = new RecorderCore(allowed);
  hasSession = true;
  state.active = true;
  state.tabId = tabId;
  pendingUiNavigationAt = 0;

  const cleanUrl = sanitizeUrl(url);
  if (cleanUrl) {
    recorder.add({ kind: 'navigate', url: cleanUrl, timestamp: Date.now(), context: { navigation_source: 'existing_tab' } });
  }
  await syncDynamicContentScript(origin);
  await injectContentScript(tabId);
  await save();
}

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  void enqueue(async () => {
    if (!message || typeof message !== 'object') throw new Error('Invalid message');
    await load();

    if (CONTROL_MESSAGE_TYPES.has(message.type)) {
      if (!isExtensionSender(sender)) throw new Error('Unauthorized sender');
      if (message.type === 'state') {
        return { ok: true, active: state.active };
      }
      if (message.type === 'arm') {
        const origin = originOf(message.url || '');
        const tabId = message.tabId;
        if (origin && typeof tabId === 'number' && tabId > 0) {
          pendingStart = { origin, url: message.url, tabId, armedAt: Date.now() };
          await save();
        }
        return { ok: true, active: state.active };
      }
      if (message.type === 'disarm') {
        pendingStart = null;
        await save();
        return { ok: true, active: state.active };
      }
      if (message.type === 'start') {
        const tabId = message.tabId;
        if (typeof tabId !== 'number' || tabId <= 0) throw new Error('No active tab');
        await activateRecording(message.url || '', tabId);
        return { ok: true, active: state.active };
      }
      if (message.type === 'stop') {
        pendingStart = null;
        allowed = new Set();
        state.active = false;
        state.tabId = 0;
        pendingUiNavigationAt = 0;
        await syncDynamicContentScript(null).catch(() => undefined);
        await save();
        return { ok: true, active: state.active };
      }
      if (message.type === 'export') {
        const recording = hasSession ? recorder?.export() : null;
        if (!recording) throw new Error('No session');
        await chrome.downloads.download({
          url: `data:application/json;charset=utf-8,${encodeURIComponent(JSON.stringify(recording, null, 2))}`,
          filename: downloadName(recording),
          saveAs: false,
        });
        return { ok: true, active: state.active };
      }
    }

    if (message.type === 'event') {
      if (!sender?.tab || (chrome.runtime?.id && sender.id !== chrome.runtime.id)) {
        throw new Error('Unauthorized event sender');
      }
      const senderUrl = sender.url || sender.tab.url || '';
      const senderOrigin = sender.origin ? originOf(sender.origin) : originOf(senderUrl);
      if (!senderOrigin || !allowed.has(senderOrigin) || (sender.url && !permitted(sender.url, allowed))) {
        throw new Error('Unauthorized event origin');
      }
      if (state.active && sender.tab.id === state.tabId && recorder) {
        const raw = message.event as Event | undefined;
        if (!raw || typeof raw !== 'object') throw new Error('Invalid event');
        if (raw.kind !== 'click' && raw.kind !== 'fill' && raw.kind !== 'select' && raw.kind !== 'observe') {
          throw new Error('Invalid event kind');
        }
        if (typeof raw.url !== 'string' || originOf(raw.url) !== senderOrigin) {
          throw new Error('Event origin mismatch');
        }
        const event: Event = {
          kind: raw.kind,
          url: raw.url,
          timestamp: typeof raw.timestamp === 'number' ? raw.timestamp : Date.now(),
          selectors: raw.selectors,
          ...(raw.kind === 'fill' || raw.kind === 'select' || raw.kind === 'observe' ? { value: raw.value } : {}),
        };
        const recorded = recorder.add(event);
        if (recorded && event.kind === 'click') pendingUiNavigationAt = Date.now();
        await save();
      }
      return { ok: true, active: state.active };
    }

    throw new Error('Unknown message type');
  })
    .then(response => sendResponse(response))
    .catch((error: unknown) => sendResponse({ ok: false, error: String(error) }));
  return true;
});

chrome.permissions.onAdded.addListener(() => {
  void enqueue(async () => {
    await load();
    if (!pendingStart || Date.now() - pendingStart.armedAt > ARM_TTL_MS) {
      pendingStart = null;
      await save();
      return;
    }
    const candidate = pendingStart;
    const granted = await chrome.permissions.contains({ origins: [`${candidate.origin}/*`] });
    if (!granted) return;
    const tab = await chrome.tabs.get(candidate.tabId).catch(() => null);
    const tabUrl = tab?.url || candidate.url;
    if (originOf(tabUrl) !== candidate.origin) return;
    await activateRecording(tabUrl, candidate.tabId);
  });
});

chrome.tabs.onUpdated.addListener((tabId, changeInfo, tab) => {
  if (!changeInfo.url && changeInfo.status !== 'complete') return;
  const nextUrl = changeInfo.url || tab?.url || '';
  void enqueue(async () => {
    await load();
    if (!state.active || tabId !== state.tabId || !recorder) return;
    if (changeInfo.url) {
      const isUi = pendingUiNavigationAt > 0 && Date.now() - pendingUiNavigationAt <= UI_NAV_TTL_MS;
      pendingUiNavigationAt = 0;
      recorder.add({
        kind: 'navigate',
        url: changeInfo.url,
        timestamp: Date.now(),
        context: { navigation_source: isUi ? 'ui' : 'redirect' },
      });
      await save();
    }
    if (nextUrl && permitted(nextUrl, allowed)) {
      await injectContentScript(tabId).catch(() => undefined);
    }
  });
});
