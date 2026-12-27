import { originOf } from './core.js';

const sessionStatus = document.querySelector('#status') as HTMLElement;
const startButton = document.querySelector('#start') as HTMLButtonElement;
const stopButton = document.querySelector('#stop') as HTMLButtonElement;
const exportButton = document.querySelector('#export') as HTMLButtonElement;

async function activeTab(): Promise<chrome.tabs.Tab | undefined> {
  return (await chrome.tabs.query({ active: true, currentWindow: true }))[0];
}

async function send(type: string, tab?: chrome.tabs.Tab): Promise<void> {
  const target = tab || (await activeTab());
  const response = await chrome.runtime.sendMessage({ type, url: target?.url, tabId: target?.id });
  if (!response?.ok) throw new Error(response?.error || 'Request failed');
  await refresh();
}

async function start(): Promise<void> {
  const tab = await activeTab();
  const origin = originOf(tab?.url || '');
  if (!origin) throw new Error('Use an HTTP or HTTPS tab');
  const requestPromise = chrome.permissions.request({ origins: [`${origin}/*`] });
  void chrome.runtime.sendMessage({ type: 'arm', url: tab?.url, tabId: tab?.id }).catch(() => undefined);
  const granted = await requestPromise;
  if (!granted) {
    await chrome.runtime.sendMessage({ type: 'disarm' }).catch(() => undefined);
    throw new Error(`Host permission not granted for ${origin}`);
  }
  await send('start', tab);
}

async function refresh(): Promise<void> {
  const response = await chrome.runtime.sendMessage({ type: 'state' });
  sessionStatus.textContent = response?.active ? '● Recording this tab' : '○ Idle';
  stopButton.disabled = !response?.active;
  startButton.disabled = !!response?.active;
}

startButton.onclick = () => void start().catch(error => { sessionStatus.textContent = String(error); });
stopButton.onclick = () => void send('stop').catch(error => { sessionStatus.textContent = String(error); });
exportButton.onclick = () => void send('export').catch(error => { sessionStatus.textContent = String(error); });
void refresh();
