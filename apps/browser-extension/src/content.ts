import { FillObserver } from './observe.js';
import { redactedValue, selectorFor, sensitive } from './selectors.js';

const INSTALLED_KEY = '__workflowcapture_installed';
const IGNORED_INPUT_TYPES = new Set(['password', 'hidden', 'file', 'checkbox', 'radio', 'submit', 'button', 'reset', 'image']);

if (!(globalThis as Record<string, unknown>)[INSTALLED_KEY]) {
  (globalThis as Record<string, unknown>)[INSTALLED_KEY] = true;

  const send = (event: unknown) => {
    try {
      void chrome.runtime.sendMessage({ type: 'event', event }).catch(() => undefined);
    } catch {
      // Extension context may be invalidated on reload.
    }
  };

  const fillObserver = new FillObserver(event => send(event));

  const common = (element: Element) => ({
    url: location.href,
    timestamp: Date.now(),
    selectors: selectorFor(element),
  });

  document.addEventListener('click', event => {
    if (!event.isTrusted) return;
    const target = (event.target as Element | null)?.closest('button,a,[role="button"],input[type="submit"],input[type="button"]');
    if (!target) return;
    fillObserver.stop();
    if (sensitive(target)) return;
    const data = common(target);
    if (!data.selectors.length) return;
    send({ kind: 'click', ...data });
    fillObserver.onClick();
  }, true);

  document.addEventListener('change', event => {
    if (!event.isTrusted) return;
    const target = event.target;
    fillObserver.stop();
    if (target instanceof HTMLSelectElement) {
      if (sensitive(target)) return;
      const value = redactedValue(target);
      const data = common(target);
      if (value === undefined || !data.selectors.length) return;
      send({ kind: 'select', ...data, value });
      return;
    }
    if (target instanceof HTMLInputElement || target instanceof HTMLTextAreaElement) {
      if (target instanceof HTMLInputElement && IGNORED_INPUT_TYPES.has((target.type || '').toLowerCase())) return;
      if (sensitive(target)) return;
      const value = redactedValue(target);
      const data = common(target);
      if (value === undefined || !data.selectors.length) return;
      send({ kind: 'fill', ...data, value });
      fillObserver.trackFill(target, value);
    }
  }, true);

  document.addEventListener('input', event => {
    if (!event.isTrusted) return;
    const target = event.target;
    if (!(target instanceof HTMLInputElement || target instanceof HTMLTextAreaElement)) return;
    fillObserver.stop();
    if (target instanceof HTMLInputElement && IGNORED_INPUT_TYPES.has((target.type || '').toLowerCase())) return;
    if (sensitive(target)) return;
    const value = redactedValue(target);
    const data = common(target);
    if (value === undefined || !data.selectors.length) return;
    send({ kind: 'fill', ...data, value });
    fillObserver.trackFill(target, value);
  }, true);
}
