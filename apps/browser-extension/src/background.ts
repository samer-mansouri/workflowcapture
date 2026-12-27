import { RecorderCore, type Event, type Recording, downloadName, originOf, sanitizeUrl } from './core.js';

type PendingStart = { origin: string; url: string; tabId: number; armedAt: number };

const ARM_TTL_MS = 5 * 60 * 1000;
const UI_NAV_TTL_MS = 5000;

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

async function injectContentScript(tabId: number): Promise<void> {
  const files = chrome.runtime.getManifest().content_scripts?.[0]?.js || ['content.js'];
  await chrome.scripting.executeScript({ target: { tabId }, files });
}

async function activateRecording(url: string, tabId: number): Promise<void> {
  const origin = originOf(url);
  if (!origin) throw new Error('Use an HTTP or HTTPS tab');
  const granted = await chrome.permissions.contains({ origins: [`${origin}/*`] });
  if (!granted) throw new Error(`Host permission not granted for ${origin}`);

  pendingStart = null;
  if (state.active && state.tabId === tabId && allowed.has(origin) && hasSession && recorder) {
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
  await injectContentScript(tabId);
  await save();
}

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  void enqueue(async () => {
    await load();
    if (message.type === 'state') {
      return { ok: true, active: state.active };
    }
    if (message.type === 'arm') {
      const origin = originOf(message.url || '');
      const tabId = sender.tab?.id || message.tabId;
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
      const tabId = sender.tab?.id || message.tabId;
      if (typeof tabId !== 'number' || tabId <= 0) throw new Error('No active tab');
      await activateRecording(message.url || '', tabId);
      return { ok: true, active: state.active };
    }
    if (message.type === 'stop') {
      pendingStart = null;
      state.active = false;
      pendingUiNavigationAt = 0;
      await save();
      return { ok: true, active: state.active };
    }
    if (message.type === 'event') {
      if (state.active && sender.tab?.id === state.tabId && recorder) {
        const event = message.event as Event;
        if (event?.kind === 'click') pendingUiNavigationAt = Date.now();
        recorder.add(event);
        await save();
      }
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

chrome.tabs.onUpdated.addListener((tabId, changeInfo) => {
  if (!changeInfo.url) return;
  const nextUrl = changeInfo.url;
  void enqueue(async () => {
    await load();
    if (state.active && tabId === state.tabId && recorder) {
      const isUi = pendingUiNavigationAt > 0 && Date.now() - pendingUiNavigationAt <= UI_NAV_TTL_MS;
      pendingUiNavigationAt = 0;
      recorder.add({
        kind: 'navigate',
        url: nextUrl,
        timestamp: Date.now(),
        context: { navigation_source: isUi ? 'ui' : 'redirect' },
      });
      await save();
    }
  });
});
