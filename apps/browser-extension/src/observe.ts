import { attrEscape, collapse, cssEscape, cssSelector, hasAttr, tagOf, type Selector } from './selectors.js';
import { isSensitiveText } from './urls.js';

export type ObserveEvent = {
  kind: 'observe';
  url: string;
  timestamp: number;
  selectors: Selector[];
  value: string;
};

const OBSERVE_TIMEOUT_MS = 5000;
const CHECK_DEBOUNCE_MS = 50;
const MAX_OBSERVE_PER_CLICK = 5;
const MIN_OBSERVE_LENGTH = 3;
const MAX_OBSERVE_LENGTH = 500;

const SKIP_TAGS = new Set(['script', 'style', 'noscript', 'template', 'option', 'input', 'textarea', 'select']);
const FORM_CONTROL_TAGS = new Set(['input', 'textarea', 'select', 'option']);

function isEditableElement(el: Element): boolean {
  const attr = el.getAttribute?.('contenteditable');
  if (attr !== null && attr !== undefined) {
    const normalized = attr.toLowerCase();
    if (normalized === '' || normalized === 'true' || normalized === 'plaintext-only') return true;
  }
  return Boolean((el as HTMLElement).isContentEditable);
}

// An error message may repeat the refused value.
const ALERT_SELECTOR = '[role="alert"], [role="alertdialog"], [aria-live="assertive"], .alert, .alert-danger, .alert-error';

function isSkippedElement(el: Element): boolean {
  return SKIP_TAGS.has(tagOf(el)) || isEditableElement(el) || el.matches(ALERT_SELECTOR);
}

/** Text as rendered, which is what the executor compares. */
function shownText(el: Element): string {
  return collapse((el as HTMLElement).innerText ?? el.textContent);
}

function isFormControl(el: Element): boolean {
  return FORM_CONTROL_TAGS.has(tagOf(el)) || isEditableElement(el);
}

function containsFormControl(el: Element): boolean {
  if (isFormControl(el)) return true;
  for (const child of Array.from(el.children || [])) {
    if (containsFormControl(child)) return true;
  }
  return false;
}

function hasHiddenAttr(el: Element): boolean {
  return hasAttr(el, 'hidden') || el.getAttribute?.('aria-hidden') === 'true';
}

function isSubtreeHidden(el: Element): boolean {
  if (hasHiddenAttr(el)) return true;
  if (typeof getComputedStyle === 'function') {
    const st = getComputedStyle(el);
    if (st && st.display === 'none') return true;
  }
  return false;
}

function isElementVisible(el: Element): boolean {
  if (isSubtreeHidden(el)) return false;
  if (typeof getComputedStyle === 'function') {
    const st = getComputedStyle(el);
    if (st && (st.display === 'contents' || st.visibility === 'hidden' || st.visibility === 'collapse')) return false;
  }
  if (typeof el.getClientRects === 'function' && el.getClientRects().length === 0) return false;
  return true;
}

function findDeepestVisibleMatch(el: Element, target: string): Element | null {
  if (isSkippedElement(el) || isSubtreeHidden(el)) return null;
  const rawText = el.textContent || '';
  if (rawText.length < target.length) return null;
  for (const child of Array.from(el.children || [])) {
    const match = findDeepestVisibleMatch(child, target);
    if (match) return match;
  }
  if (shownText(el) !== target) return null;
  if (!isElementVisible(el)) return null;
  if (containsFormControl(el)) return null;
  return el;
}

function findDisplayedElement(value: string): Element | null {
  if (typeof document === 'undefined') return null;
  const root = document.body || document.documentElement;
  if (!root) return null;
  return findDeepestVisibleMatch(root, value);
}

/** Attributes often repeat the displayed value; such a selector would only match this one record. */
function reusableSelector(element: Element, value: string): string | null {
  const literals = [attrEscape(value), cssEscape(value)].map(text => text.toLowerCase());
  for (let el: Element | null = element; el && tagOf(el) !== 'body'; el = el.parentElement) {
    if (shownText(el) !== value || containsFormControl(el)) return null;
    const css = cssSelector(el);
    if (css && !literals.some(text => css.toLowerCase().includes(text))) return css;
  }
  return null;
}

export class FillObserver {
  private readonly tracked = new Map<Element, string>();
  private pageUrl = '';
  private observer: MutationObserver | null = null;
  private deadlineTimer: ReturnType<typeof setTimeout> | null = null;
  private checkTimer: ReturnType<typeof setTimeout> | null = null;
  private activeUrl = '';
  private candidates: string[] = [];
  private emitted = new Set<string>();
  private readonly navListener = () => this.stop();

  constructor(private readonly emit: (event: ObserveEvent) => void) {}

  private syncPageUrl(): void {
    const current = typeof location !== 'undefined' ? location.href : '';
    if (this.pageUrl && current && this.pageUrl !== current) {
      this.stop();
      this.tracked.clear();
    }
    if (current) this.pageUrl = current;
  }

  trackFill(element: Element, rawValue: string): void {
    this.syncPageUrl();
    const value = collapse(rawValue);
    if (value.length < MIN_OBSERVE_LENGTH || value.length > MAX_OBSERVE_LENGTH || isSensitiveText(value)) {
      this.tracked.delete(element);
      return;
    }
    this.tracked.set(element, value);
  }

  onClick(): void {
    this.stop();
    this.syncPageUrl();
    if (!this.tracked.size || typeof MutationObserver !== 'function') return;

    const ordered: string[] = [];
    const seen = new Set<string>();
    for (const value of this.tracked.values()) {
      if (!seen.has(value)) {
        seen.add(value);
        ordered.push(value);
      }
    }

    const candidates = ordered.filter(value => !findDisplayedElement(value));
    if (!candidates.length) return;

    const root = typeof document !== 'undefined' ? (document.body || document.documentElement) : null;
    if (!root) return;

    this.activeUrl = typeof location !== 'undefined' ? location.href : '';
    this.candidates = candidates;
    this.emitted = new Set();

    const scheduleCheck = () => {
      if (this.checkTimer !== null || typeof setTimeout !== 'function') return;
      this.checkTimer = setTimeout(() => {
        this.checkTimer = null;
        this.check();
      }, CHECK_DEBOUNCE_MS);
    };

    this.observer = new MutationObserver(() => {
      if (!this.isSameUrl()) {
        this.stop();
        return;
      }
      scheduleCheck();
    });
    this.observer.observe(root, {
      childList: true,
      subtree: true,
      characterData: true,
      attributes: true,
    });

    if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
      window.addEventListener('hashchange', this.navListener, true);
      window.addEventListener('popstate', this.navListener, true);
      window.addEventListener('pagehide', this.navListener, true);
      window.addEventListener('beforeunload', this.navListener, true);
    }

    if (typeof setTimeout === 'function') {
      this.deadlineTimer = setTimeout(() => {
        this.check();
        this.stop();
      }, OBSERVE_TIMEOUT_MS);
    }
  }

  stop(): void {
    if (this.observer) {
      this.observer.disconnect();
      this.observer = null;
    }
    if (this.checkTimer !== null && typeof clearTimeout === 'function') {
      clearTimeout(this.checkTimer);
      this.checkTimer = null;
    }
    if (this.deadlineTimer !== null && typeof clearTimeout === 'function') {
      clearTimeout(this.deadlineTimer);
      this.deadlineTimer = null;
    }
    if (typeof window !== 'undefined' && typeof window.removeEventListener === 'function') {
      window.removeEventListener('hashchange', this.navListener, true);
      window.removeEventListener('popstate', this.navListener, true);
      window.removeEventListener('pagehide', this.navListener, true);
      window.removeEventListener('beforeunload', this.navListener, true);
    }
    this.activeUrl = '';
    this.candidates = [];
    this.emitted.clear();
  }

  private isSameUrl(): boolean {
    if (!this.activeUrl || typeof location === 'undefined') return true;
    return location.href === this.activeUrl;
  }

  private check(): void {
    if (!this.observer) return;
    if (!this.isSameUrl()) {
      this.stop();
      return;
    }
    for (const value of this.candidates) {
      if (this.emitted.size >= MAX_OBSERVE_PER_CLICK) {
        this.stop();
        return;
      }
      if (this.emitted.has(value)) continue;
      if (isSensitiveText(value)) continue;
      const el = findDisplayedElement(value);
      if (!el) continue;
      const css = reusableSelector(el, value);
      if (!css) continue;
      this.emitted.add(value);
      this.emit({
        kind: 'observe',
        url: this.activeUrl,
        timestamp: Date.now(),
        selectors: [{ kind: 'css', value: css }],
        value,
      });
    }
    if (this.emitted.size >= MAX_OBSERVE_PER_CLICK || this.emitted.size === this.candidates.length) {
      this.stop();
    }
  }
}
