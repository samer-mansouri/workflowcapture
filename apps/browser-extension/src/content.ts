import { selectorFor, redactedValue, sensitive } from './core.js';
const send = (event: unknown) => void chrome.runtime.sendMessage({ type: 'event', event });
const common = (element: Element) => ({ url: location.href, timestamp: Date.now(), selectors: selectorFor(element) });
document.addEventListener('click', event => { const target = (event.target as Element)?.closest('button,a,[role="button"]'); if (target) send({ kind: 'click', ...common(target) }); }, true);
document.addEventListener('change', event => { const target = event.target as HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement; if (!target || !('value' in target) || sensitive(target)) return; send({ kind: target instanceof HTMLSelectElement ? 'select' : 'fill', ...common(target), value: redactedValue(target) }); }, true);
document.addEventListener('input', event => { const target = event.target as HTMLInputElement | HTMLTextAreaElement; if (!target || sensitive(target)) return; send({ kind: 'fill', ...common(target), value: redactedValue(target) }); }, true);
