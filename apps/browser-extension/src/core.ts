export type Selector = { kind: 'role' | 'label' | 'text' | 'css'; value: string; role?: string };
export type Event = { kind: 'navigate' | 'click' | 'fill' | 'select'; url: string; timestamp: number; selectors?: Selector[]; value?: string; context?: Record<string, string> };
export type Recording = { version: '1'; id: string; events: Event[] };

const SENSITIVE = /(?:pass(?:word|wd)?|secret|token|csrf|xsrf|auth(?:orization)?|credential|api[_-]?key|credit|card|cvv|cvc|ssn|cc-(?:number|csc|exp|type|name)|one-time-code)/i;
const MAX_SELECTOR_LENGTH = 500;

function cleanText(value: string | null | undefined): string | null {
  if (typeof value !== 'string') return null;
  const trimmed = value.replace(/\s+/g, ' ').trim();
  if (!trimmed || trimmed.length > MAX_SELECTOR_LENGTH || SENSITIVE.test(trimmed)) return null;
  return trimmed;
}

function cssEscape(value: string): string {
  return typeof CSS !== 'undefined' && typeof CSS.escape === 'function'
    ? CSS.escape(value)
    : value.replace(/[^a-zA-Z0-9_-]/g, '\\$&');
}

export function originOf(url: string): string | null {
  try {
    const u = new URL(url);
    if (u.username || u.password) return null;
    return u.protocol === 'http:' || u.protocol === 'https:' ? u.origin : null;
  } catch {
    return null;
  }
}

export function sanitizeUrl(url: string): string | null {
  try {
    const u = new URL(url);
    if ((u.protocol !== 'http:' && u.protocol !== 'https:') || u.username || u.password) return null;
    const kept: Array<[string, string]> = [];
    u.searchParams.forEach((value, key) => {
      if (!SENSITIVE.test(key)) kept.push([key, value]);
    });
    u.search = '';
    for (const [key, value] of kept) u.searchParams.append(key, value);
    u.hash = '';
    return u.toString();
  } catch {
    return null;
  }
}

export function permitted(url: string, allowed: Set<string>): boolean {
  const origin = originOf(url);
  return !!origin && allowed.has(origin);
}

export function sensitive(element: Element | HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement): boolean {
  const input = element as Partial<HTMLInputElement> & {
    getAttribute?: (name: string) => string | null;
    closest?: (selector: string) => Element | null;
    labels?: NodeListOf<HTMLLabelElement> | null;
  };
  const type = (input.type || input.getAttribute?.('type') || '').toLowerCase();
  if (type === 'password' || type === 'hidden' || Boolean(input.hidden) || Boolean(input.closest?.('[hidden]'))) {
    return true;
  }
  const id = input.id || input.getAttribute?.('id') || '';
  const name = input.name || input.getAttribute?.('name') || '';
  const autocomplete = input.autocomplete || input.getAttribute?.('autocomplete') || '';
  const docLabel = id && typeof document !== 'undefined'
    ? document.querySelector?.(`label[for="${cssEscape(id)}"]`)?.textContent || ''
    : '';
  const labelledByIds = (input.getAttribute?.('aria-labelledby') || '').trim().split(/\s+/).filter(Boolean);
  const ariaLabelledByText = typeof document !== 'undefined'
    ? labelledByIds
        .map(refId => document.getElementById?.(refId)?.textContent || document.querySelector?.(`#${cssEscape(refId)}`)?.textContent || '')
        .join(' ')
    : '';
  const wrappedLabels = input.labels
    ? Array.from(input.labels, label => label.textContent || '').join(' ')
    : input.closest?.('label')?.textContent || '';
  const descriptors = [
    name,
    id,
    autocomplete,
    input.placeholder || input.getAttribute?.('placeholder') || '',
    input.getAttribute?.('aria-label') || '',
    docLabel,
    ariaLabelledByText,
    wrappedLabels,
  ].join(' ');
  return SENSITIVE.test(descriptors);
}

function uniqueCss(selector: string): boolean {
  if (typeof document === 'undefined') return false;
  try {
    return document.querySelectorAll(selector).length === 1;
  } catch {
    return false;
  }
}

function cssSelectorFor(element: Element): string | null {
  const htmlEl = element as HTMLElement;
  const tag = (element.localName || element.tagName || '').toLowerCase();
  if (!tag) return null;

  const cleanId = cleanText(htmlEl.id);
  if (cleanId) {
    const idSel = `#${cssEscape(cleanId)}`;
    if (uniqueCss(idSel)) return idSel;
  }

  const nameAttr = cleanText(element.getAttribute('name'));
  if (nameAttr) {
    const nameSel = `${tag}[name="${cssEscape(nameAttr)}"]`;
    if (uniqueCss(nameSel)) return nameSel;
  }

  const parts: string[] = [];
  let current: Element | null = element;
  while (current && current.nodeType === 1 && parts.length < 5) {
    const local = (current.localName || current.tagName || '').toLowerCase();
    if (!local) break;
    const currentId = cleanText((current as HTMLElement).id);
    if (currentId && current !== element) {
      const ancestorIdSel = `#${cssEscape(currentId)}`;
      if (uniqueCss(ancestorIdSel)) {
        parts.unshift(ancestorIdSel);
        break;
      }
    }
    let part = local;
    const classes = Array.from(current.classList || []).map(c => cleanText(c)).filter((c): c is string => !!c).slice(0, 2);
    if (classes.length) part += '.' + classes.map(cssEscape).join('.');
    const parent: Element | null = current.parentElement;
    if (parent) {
      const same = Array.from(parent.children).filter(child => (child.localName || child.tagName || '').toLowerCase() === local);
      if (same.length > 1) part += `:nth-of-type(${same.indexOf(current) + 1})`;
    }
    parts.unshift(part);
    const candidate = parts.join(' > ');
    if (uniqueCss(candidate)) return candidate;
    current = parent;
  }
  return parts.length ? parts.join(' > ') : null;
}

export function selectorFor(element: Element): Selector[] {
  if (sensitive(element)) return [];
  const result: Selector[] = [];
  const add = (kind: Selector['kind'], raw: string | null | undefined, role?: string) => {
    const value = cleanText(raw);
    if (!value) return;
    if (kind === 'role') {
      const cleanRole = cleanText(role);
      if (!cleanRole) return;
      if (result.some(item => item.kind === 'role' && item.role === cleanRole && item.value === value)) return;
      result.push({ kind, value, role: cleanRole });
      return;
    }
    if (result.some(item => item.kind === kind && item.value === value)) return;
    result.push({ kind, value });
  };

  const tag = (element.localName || element.tagName || '').toLowerCase();
  const type = (element.getAttribute('type') || '').toLowerCase();
  const htmlEl = element as HTMLElement;
  const ariaLabel = element.getAttribute('aria-label');
  const id = htmlEl.id || '';
  const forLabel = id && typeof document !== 'undefined'
    ? document.querySelector(`label[for="${cssEscape(id)}"]`)?.textContent
    : null;
  if (ariaLabel || forLabel) add('label', ariaLabel || forLabel);

  const explicitRole = element.getAttribute('role');
  const implicitRole = tag === 'a'
    ? 'link'
    : (tag === 'button' || (tag === 'input' && (type === 'submit' || type === 'button')) ? 'button' : undefined);
  const role = explicitRole || implicitRole;
  const rawText = tag === 'input'
    ? (ariaLabel || (element as HTMLInputElement).value)
    : (ariaLabel || (typeof htmlEl.innerText === 'string' && htmlEl.innerText.trim() ? htmlEl.innerText : element.textContent));

  if (role && !['input', 'textarea', 'select'].includes(tag)) {
    add('role', rawText, role);
  } else if (role === 'button' && tag === 'input') {
    add('role', rawText, 'button');
  }
  if ((tag === 'button' || tag === 'a') && rawText) {
    add('text', rawText);
  }

  const css = cssSelectorFor(element);
  if (css) add('css', css);
  return result;
}

export function redactedValue(element: HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement): string | undefined {
  return sensitive(element) ? undefined : element.value;
}

function cleanSelectors(selectors: Selector[] | undefined): Selector[] {
  if (!Array.isArray(selectors)) return [];
  const cleaned: Selector[] = [];
  for (const item of selectors) {
    if (!item || !['role', 'label', 'text', 'css'].includes(item.kind)) continue;
    const value = cleanText(item.value);
    if (!value) continue;
    if (item.kind === 'role') {
      const role = cleanText(item.role);
      if (!role) continue;
      cleaned.push({ kind: 'role', value, role });
    } else {
      cleaned.push({ kind: item.kind, value });
    }
  }
  return cleaned;
}

export class RecorderCore {
  readonly recording: Recording = { version: '1', id: crypto.randomUUID(), events: [] };
  constructor(private readonly allowed: Set<string>) {}
  add(event: Event): void {
    const cleanUrl = sanitizeUrl(event.url);
    if (!cleanUrl || !permitted(cleanUrl, this.allowed)) return;
    if (event.kind === 'navigate') {
      const next: Event = { kind: 'navigate', url: cleanUrl, timestamp: event.timestamp };
      if (event.context && Object.keys(event.context).length > 0) next.context = { ...event.context };
      this.recording.events.push(next);
      return;
    }
    const selectors = cleanSelectors(event.selectors);
    if (!selectors.length) return;
    if (event.kind === 'fill' || event.kind === 'select') {
      if (typeof event.value !== 'string') return;
    }
    const previous = this.recording.events.at(-1);
    if (
      event.kind === 'fill' &&
      previous?.kind === 'fill' &&
      previous.url === cleanUrl &&
      JSON.stringify(previous.selectors) === JSON.stringify(selectors)
    ) {
      previous.value = event.value;
      previous.timestamp = event.timestamp;
      return;
    }
    const normalized: Event = { kind: event.kind, url: cleanUrl, timestamp: event.timestamp, selectors };
    if (event.kind === 'fill' || event.kind === 'select') normalized.value = event.value;
    if (event.context && Object.keys(event.context).length > 0) normalized.context = { ...event.context };
    this.recording.events.push(normalized);
  }
  export(): Recording { return structuredClone(this.recording); }
}

export function downloadName(recording: Recording): string { return `workflowcapture-${recording.id}.json`; }
