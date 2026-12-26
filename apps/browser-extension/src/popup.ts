const sessionStatus = document.querySelector('#status') as HTMLElement;
const startButton = document.querySelector('#start') as HTMLButtonElement;
const stopButton = document.querySelector('#stop') as HTMLButtonElement;
const exportButton = document.querySelector('#export') as HTMLButtonElement;
async function send(type: string): Promise<void> { const tab = (await chrome.tabs.query({ active: true, currentWindow: true }))[0]; const response = await chrome.runtime.sendMessage({ type, url: tab?.url, tabId: tab?.id }); if (!response?.ok) throw new Error(response?.error || 'Request failed'); await refresh(); }
async function refresh(): Promise<void> { const response = await chrome.runtime.sendMessage({ type: 'state' }); sessionStatus.textContent = response?.active ? '● Recording this tab' : '○ Idle'; stopButton.disabled = !response?.active; startButton.disabled = !!response?.active; }
startButton.onclick = () => void send('start').catch(error => { sessionStatus.textContent = String(error); });
stopButton.onclick = () => void send('stop').catch(error => { sessionStatus.textContent = String(error); });
exportButton.onclick = () => void send('export').catch(error => { sessionStatus.textContent = String(error); });
void refresh();
