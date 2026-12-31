import { SENSITIVE_KEY_RE, isSensitiveText } from './urls.js';

export type Selector = { kind: 'role' | 'label' | 'text' | 'css'; value: string; role?: string };

const MAX_SELECTOR_LENGTH = 500;
const PUA_RE = /[\uE000-\uF8FF]|[\uDB80-\uDBFF][\uDC00-\uDFFF]/;
const IGNORED_DESCRIPTOR_TYPES = new Set(['password', 'hidden', 'file', 'checkbox', 'radio']);
const EXTRA_SENSITIVE_AUTOCOMPLETE_RE = /^cc-(?:type|name)$/i;
const SKIP_NAME_CHILDREN = new Set(['script', 'style', 'noscript', 'template']);
const ROLE_MAP: Record<string, string> = {
  button: 'button',
  a: 'link',
  textarea: 'textbox',
  select: 'combobox',
};

export function collapse(value: string | null | undefined): string {
  return typeof value === 'string' ? value.replace(/\s+/g, ' ').trim() : '';
}

export function cleanValue(value: string | null | undefined): string | null {
  return typeof value === 'string' && value.length > 0 && value.length <= MAX_SELECTOR_LENGTH && !isSensitiveText(value)
    ? value
    : null;
}

// Frameworks regenerate these identifiers on every render, so they cannot be replayed.
const GENERATED_VALUE_RE = /^(?:view|ember|react-|radix-|mui-|headlessui-|ui-id-)[\w:-]*\d+$/i;

function stableValue(value: string): string | null {
  return cleanValue(value) && !GENERATED_VALUE_RE.test(value) ? value : null;
}

function stableDataValue(attr: Attr): string | null {
  if (!attr.name.startsWith('data-') || attr.name.endsWith('-cid') || SENSITIVE_KEY_RE.test(attr.name)) return null;
  return stableValue(attr.value);
}

export function cssEscape(value: string): string {
  return typeof CSS !== 'undefined' && typeof CSS.escape === 'function'
    ? CSS.escape(value)
    : String(value).replace(/[^a-zA-Z0-9_-]/g, '\\$&');
}

export function attrEscape(value: string): string {
  return String(value).replace(/\\/g, '\\\\').replace(/"/g, '\\"');
}

export function tagOf(el: Element): string {
  return (el.localName || el.tagName || '').toLowerCase();
}

export function hasAttr(el: Element, name: string): boolean {
  return typeof el.hasAttribute === 'function' ? el.hasAttribute(name) : el.getAttribute(name) !== null;
}

function isUniqueCss(selector: string): boolean {
  if (!selector || typeof document === 'undefined' || typeof document.querySelectorAll !== 'function') return false;
  try {
    return document.querySelectorAll(selector).length === 1;
  } catch {
    return false;
  }
}

function cleanAttrSelector(el: Element): string | null {
  const tag = tagOf(el);
  if (!tag) return null;
  const id = (el as HTMLElement).id || el.getAttribute('id') || '';
  if (id && stableValue(id)) {
    const idSel = `#${cssEscape(id)}`;
    if (isUniqueCss(idSel)) return idSel;
  }
  const nameAttr = el.getAttribute('name');
  if (nameAttr && cleanValue(nameAttr)) {
    const nameSel = `${tag}[name="${attrEscape(nameAttr)}"]`;
    if (isUniqueCss(nameSel)) return nameSel;
  }
  for (const attr of Array.from(el.attributes || [])) {
    const val = stableDataValue(attr);
    if (!val || val.length > 120) continue;
    const dataSel = `${tag}[${attr.name}="${attrEscape(val)}"]`;
    if (isUniqueCss(dataSel)) return dataSel;
  }
  return null;
}

export function cssSelector(element: Element): string | null {
  if (!(element instanceof Element)) return null;
  if (typeof element.getRootNode === 'function' && element.getRootNode() !== document) return null;
  const direct = cleanAttrSelector(element);
  if (direct) return direct;
  const parts: string[] = [];
  let current: Element | null = element;
  while (current && current.nodeType === 1 && parts.length < 20) {
    const local = tagOf(current);
    if (!local) break;
    if (current !== element) {
      const anchor = cleanAttrSelector(current);
      if (anchor) {
        const anchored = [anchor, ...parts].join(' > ');
        if (isUniqueCss(anchored)) return anchored;
      }
    }
    let part = local;
    const nameAttr = current.getAttribute('name');
    if (nameAttr && cleanValue(nameAttr)) {
      part += `[name="${attrEscape(nameAttr)}"]`;
    } else {
      let addedData = false;
      for (const attr of Array.from(current.attributes || [])) {
        const val = stableDataValue(attr);
        if (val && val.length <= 120) {
          part += `[${attr.name}="${attrEscape(val)}"]`;
          addedData = true;
          break;
        }
      }
      if (!addedData) {
        const classes = Array.from(current.classList || []).filter(x => cleanValue(x)).slice(0, 2);
        if (classes.length) part += '.' + classes.map(cssEscape).join('.');
      }
    }
    const parent: Element | null = current.parentElement;
    if (parent) {
      const same = Array.from(parent.children || []).filter(child => tagOf(child) === local);
      if (same.length > 1) part += `:nth-of-type(${same.indexOf(current) + 1})`;
    }
    parts.unshift(part);
    const candidate = parts.join(' > ');
    if (isUniqueCss(candidate)) return candidate;
    current = parent;
  }
  return null;
}

function isHidden(el: Element): boolean {
  if (!(el instanceof Element)) return false;
  if (hasAttr(el, 'hidden') || el.getAttribute('aria-hidden') === 'true') return true;
  if (typeof getComputedStyle === 'function') {
    const st = getComputedStyle(el);
    if (st && (st.display === 'none' || st.visibility === 'hidden' || st.visibility === 'collapse')) return true;
  }
  return false;
}

function parseCssContent(raw: string): string | null {
  if (!raw || raw === 'none' || raw === 'normal') return '';
  const trimmed = raw.trim();
  const quote = trimmed[0];
  if ((quote !== '"' && quote !== "'") || trimmed[trimmed.length - 1] !== quote) return null;
  let out = '';
  for (let i = 1; i < trimmed.length - 1; i++) {
    const ch = trimmed[i];
    if (ch === '\\') {
      i++;
      if (i >= trimmed.length - 1) break;
      if (/[0-9a-fA-F]/.test(trimmed[i])) {
        let hex = trimmed[i];
        while (hex.length < 6 && i + 1 < trimmed.length - 1 && /[0-9a-fA-F]/.test(trimmed[i + 1])) {
          hex += trimmed[++i];
        }
        if (i + 1 < trimmed.length - 1 && trimmed[i + 1] === ' ') i++;
        const cp = parseInt(hex, 16);
        if (!Number.isNaN(cp)) out += String.fromCodePoint(cp);
      } else {
        out += trimmed[i];
      }
    } else {
      out += ch;
    }
  }
  return out;
}

function pseudoText(el: Element, pseudo: string): string | null {
  if (typeof getComputedStyle !== 'function') return '';
  const st = getComputedStyle(el, pseudo);
  if (!st || st.display === 'none' || st.visibility === 'hidden' || st.visibility === 'collapse') return '';
  return parseCssContent(st.content);
}

function computeAccName(el: Element, visited: Set<Element>, allowHidden: boolean, isRoot: boolean): string | null {
  if (!(el instanceof Element)) return '';
  if (el.shadowRoot) return null;
  if (!allowHidden && isHidden(el)) return '';
  if (visited.has(el)) return '';
  visited.add(el);
  if (!allowHidden && hasAttr(el, 'aria-labelledby')) {
    const ids = (el.getAttribute('aria-labelledby') || '').trim().split(/\s+/).filter(Boolean);
    const refParts: string[] = [];
    for (const id of ids) {
      const ref = typeof document !== 'undefined' ? document.getElementById?.(id) : null;
      if (ref) {
        const part = computeAccName(ref, visited, true, false);
        if (part === null) return null;
        const collapsedPart = collapse(part);
        if (collapsedPart) refParts.push(collapsedPart);
      }
    }
    const joined = collapse(refParts.join(' '));
    if (joined) return joined;
  }
  const ariaLabel = collapse(el.getAttribute('aria-label'));
  if (ariaLabel) return ariaLabel;
  const tag = tagOf(el);
  if (tag === 'img' || tag === 'area' || (tag === 'input' && (el.getAttribute('type') || '').toLowerCase() === 'image')) {
    return collapse(el.getAttribute('alt'));
  }
  if (tag === 'input') {
    const t = (el.getAttribute('type') || '').toLowerCase();
    if (t === 'submit' || t === 'button' || t === 'reset') {
      const attrVal = hasAttr(el, 'value') ? el.getAttribute('value') : (el as HTMLInputElement).value;
      const val = collapse(attrVal);
      if (val) return val;
      if (t === 'submit') return 'Submit';
      if (t === 'reset') return 'Reset';
      return '';
    }
  }
  if (tag === 'svg') {
    const titleEl = Array.from(el.children || []).find(child => tagOf(child) === 'title' && !isHidden(child));
    return titleEl ? collapse(titleEl.textContent) : '';
  }
  const before = pseudoText(el, '::before');
  if (before === null) return null;
  const after = pseudoText(el, '::after');
  if (after === null) return null;
  const chunks: string[] = [];
  for (const node of Array.from(el.childNodes || [])) {
    if (node.nodeType === 3) {
      chunks.push(node.nodeValue || '');
    } else if (node.nodeType === 1) {
      const child = node as Element;
      const childTag = tagOf(child);
      if (SKIP_NAME_CHILDREN.has(childTag)) continue;
      if (childTag === 'slot') return null;
      const childName = computeAccName(child, visited, allowHidden, false);
      if (childName === null) return null;
      if (collapse(childName) && typeof getComputedStyle === 'function' && getComputedStyle(child).display !== 'inline') {
        chunks.push(` ${childName} `);
      } else {
        chunks.push(childName);
      }
    }
  }
  const rawContent = before + chunks.join('') + after;
  const fromContent = isRoot ? collapse(rawContent) : rawContent;
  if (collapse(rawContent)) return fromContent;
  if (isRoot) {
    const title = collapse(el.getAttribute('title'));
    if (title) return title;
  }
  return '';
}

export function accessibleName(element: Element): string | null {
  const name = computeAccName(element, new Set(), false, true);
  if (!name || PUA_RE.test(name)) return null;
  return name;
}

export function sensitive(element: Element | HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement): boolean {
  const input = element as Partial<HTMLInputElement> & {
    getAttribute?: (name: string) => string | null;
    closest?: (selector: string) => Element | null;
    labels?: NodeListOf<HTMLLabelElement> | null;
  };
  const type = (input.type || input.getAttribute?.('type') || '').toLowerCase();
  if (IGNORED_DESCRIPTOR_TYPES.has(type) || Boolean(input.hidden) || Boolean(input.closest?.('[hidden]'))) {
    return true;
  }
  const autocomplete = (input.autocomplete || input.getAttribute?.('autocomplete') || '').trim();
  if (autocomplete && autocomplete.split(/\s+/).some(token => EXTRA_SENSITIVE_AUTOCOMPLETE_RE.test(token))) {
    return true;
  }
  const id = input.id || input.getAttribute?.('id') || '';
  const name = input.name || input.getAttribute?.('name') || '';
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
  return SENSITIVE_KEY_RE.test(descriptors);
}

export function selectorFor(element: Element): Selector[] {
  if (!(element instanceof Element)) return [];
  if (sensitive(element)) return [];
  const result: Selector[] = [];
  const add = (kind: Selector['kind'], raw: string | null | undefined, role?: string) => {
    const value = cleanValue(raw);
    if (!value || result.some(item => item.kind === kind && item.value === value && item.role === role)) return;
    const item: Selector = { kind, value };
    if (role) item.role = role;
    result.push(item);
  };

  const tag = tagOf(element);
  const type = (element.getAttribute('type') || '').toLowerCase();
  const labelled = element.getAttribute('aria-label');
  const id = (element as HTMLElement).id || element.getAttribute('id') || '';
  const label = labelled || (id && typeof document !== 'undefined'
    ? document.querySelector?.(`label[for="${cssEscape(id)}"]`)?.textContent
    : null);
  if (label) add('label', collapse(label));

  const isButtonInput = tag === 'input' && (type === 'submit' || type === 'button');
  const implicitRole = tag === 'input' ? (isButtonInput ? 'button' : 'textbox') : ROLE_MAP[tag];
  const role = element.getAttribute('role') || implicitRole;
  if (role && (!['input', 'textarea', 'select'].includes(tag) || isButtonInput)) {
    const accessible = accessibleName(element);
    if (accessible) add('role', accessible, role);
  }
  if (tag === 'button' || tag === 'a' || element.getAttribute('role') === 'button') {
    const htmlEl = element as HTMLElement;
    const txt = typeof htmlEl.innerText === 'string' ? htmlEl.innerText : element.textContent;
    add('text', collapse(txt));
  }
  add('css', cssSelector(element));
  return result;
}

export function redactedValue(element: HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement): string | undefined {
  return sensitive(element) ? undefined : element.value;
}
