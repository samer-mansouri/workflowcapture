import {
  accessibleName,
  cleanValue,
  collapse,
  cssSelector,
  redactedValue,
  selectorFor,
  sensitive,
  type Selector,
} from './selectors.js';
import {
  isSensitiveText,
  originOf,
  permitted,
  sanitizeFragment,
  sanitizeUrl,
  SENSITIVE_KEY_PATTERN,
  SENSITIVE_KEY_RE,
  SENSITIVE_QUERY_KEY_RE,
  SENSITIVE_VALUE_RE,
} from './urls.js';

export type { Selector };
export {
  accessibleName,
  cssSelector,
  originOf,
  permitted,
  redactedValue,
  sanitizeFragment,
  sanitizeUrl,
  selectorFor,
  sensitive,
  SENSITIVE_KEY_PATTERN,
  SENSITIVE_KEY_RE,
  SENSITIVE_QUERY_KEY_RE,
  SENSITIVE_VALUE_RE,
};

export type Event = {
  kind: 'navigate' | 'click' | 'fill' | 'select' | 'observe';
  url: string;
  timestamp: number;
  selectors?: Selector[];
  value?: string;
  context?: Record<string, string>;
};

export type Recording = { version: '1'; id: string; events: Event[] };

function cleanSelectors(selectors: Selector[] | undefined): Selector[] {
  if (!Array.isArray(selectors)) return [];
  const cleaned: Selector[] = [];
  for (const item of selectors) {
    if (!item || !['role', 'label', 'text', 'css'].includes(item.kind)) continue;
    const value = cleanValue(item.value);
    if (!value) continue;
    if (item.kind === 'role') {
      const role = cleanValue(item.role);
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

  add(event: Event): boolean {
    const cleanUrl = sanitizeUrl(event.url);
    if (!cleanUrl || !permitted(cleanUrl, this.allowed)) return false;
    if (event.kind === 'navigate') {
      const next: Event = { kind: 'navigate', url: cleanUrl, timestamp: event.timestamp };
      if (event.context && Object.keys(event.context).length > 0) next.context = { ...event.context };
      this.recording.events.push(next);
      return true;
    }
    const selectors = cleanSelectors(event.selectors);
    if (!selectors.length) return false;
    if (event.kind === 'observe') {
      if (typeof event.value !== 'string') return false;
      const value = collapse(event.value);
      if (value.length < 3 || value.length > 500 || isSensitiveText(value)) return false;
      const cssOnly = selectors.filter(item => item.kind === 'css');
      if (!cssOnly.length) return false;
      this.recording.events.push({
        kind: 'observe',
        url: cleanUrl,
        timestamp: event.timestamp,
        selectors: cssOnly,
        value,
      });
      return true;
    }
    if (event.kind === 'fill' || event.kind === 'select') {
      if (typeof event.value !== 'string') return false;
    }
    if (event.kind === 'fill') {
      let previous: Event | undefined;
      for (let i = this.recording.events.length - 1; i >= 0; i--) {
        if (this.recording.events[i].kind !== 'observe') {
          previous = this.recording.events[i];
          break;
        }
      }
      if (
        previous?.kind === 'fill' &&
        previous.url === cleanUrl &&
        JSON.stringify(previous.selectors) === JSON.stringify(selectors)
      ) {
        previous.value = event.value;
        previous.timestamp = event.timestamp;
        return true;
      }
    }
    const normalized: Event = { kind: event.kind, url: cleanUrl, timestamp: event.timestamp, selectors };
    if (event.kind === 'fill' || event.kind === 'select') normalized.value = event.value;
    if (event.context && Object.keys(event.context).length > 0) normalized.context = { ...event.context };
    this.recording.events.push(normalized);
    return true;
  }

  export(): Recording {
    return structuredClone(this.recording);
  }
}

export function downloadName(recording: Recording): string {
  return `workflowcapture-${recording.id}.json`;
}
