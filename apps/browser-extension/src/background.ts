import { RecorderCore, type Event, originOf } from './core.js';
let recorder: RecorderCore | null = null;
let allowed = new Set<string>();
const state = { active: false, tabId: 0 };
async function load(): Promise<void> {
  const data = await chrome.storage.local.get(['allowed_origins', 'recording', 'active', 'tab_id']);
  allowed = new Set(data.allowed_origins || []);
  state.active = !!data.active;
  state.tabId = data.tab_id || 0;
  recorder = new RecorderCore(allowed);
  if (data.recording) recorder.recording.events = data.recording.events;
}
async function save(): Promise<void> {
  await chrome.storage.local.set({ allowed_origins: [...allowed], recording: recorder?.export(), active: state.active, tab_id: state.tabId });
}
chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (message.type === 'state') { sendResponse({ ok: true, active: state.active }); return true; }
  void (async () => {
    await load();
    if (message.type === 'start') {
      const origin = originOf(message.url || '');
      if (!origin) throw new Error('Use an HTTP or HTTPS tab');
      const granted = await chrome.permissions.contains({ origins: [`${origin}/*`] });
      if (!granted) throw new Error(`Host permission not granted for ${origin}`);
      allowed.add(origin);
      recorder = new RecorderCore(allowed);
      state.active = true;
      state.tabId = sender.tab?.id || message.tabId;
      await save();
    } else if (message.type === 'stop') {
      state.active = false;
      await save();
    } else if (message.type === 'event' && state.active && sender.tab?.id === state.tabId) {
      recorder?.add(message.event as Event);
      await save();
    } else if (message.type === 'export') {
      const recording = recorder?.export();
      if (!recording) throw new Error('No session');
      await chrome.downloads.download({ url: `data:application/json;charset=utf-8,${encodeURIComponent(JSON.stringify(recording, null, 2))}`, filename: `workflowcapture-${recording.id}.json`, saveAs: true });
    }
    sendResponse({ ok: true, active: state.active });
  })().catch((error: unknown) => sendResponse({ ok: false, error: String(error) }));
  return true;
});
chrome.tabs.onUpdated.addListener((tabId, changeInfo) => {
  if (state.active && tabId === state.tabId && changeInfo.url && recorder) {
    recorder.add({ kind: 'navigate', url: changeInfo.url, timestamp: Date.now(), context: { navigation_source: 'redirect' } });
    void save();
  }
});
void load();
