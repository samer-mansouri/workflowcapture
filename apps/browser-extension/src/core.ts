export type Selector = { kind: 'role' | 'label' | 'text' | 'css'; value: string; role?: string };
export type Event = { kind: 'navigate' | 'click' | 'fill' | 'select'; url: string; timestamp: number; selectors?: Selector[]; value?: string; context?: Record<string, string> };
export type Recording = { version: '1'; id: string; events: Event[] };

const SENSITIVE = /password|passwd|token|secret|authorization|credential|cvv|cvc|ssn/i;
export function originOf(url: string): string | null {
  try { const u = new URL(url); return u.protocol === 'http:' || u.protocol === 'https:' ? u.origin : null; } catch { return null; }
}
export function permitted(url: string, allowed: Set<string>): boolean { const origin = originOf(url); return !!origin && allowed.has(origin); }
export function sensitive(element: HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement): boolean {
  const input = element as HTMLInputElement;
  return input.type === 'password' || input.hidden || SENSITIVE.test([input.name, input.id, input.autocomplete, input.getAttribute('aria-label') || ''].join(' '));
}
export function selectorFor(element: Element): Selector[] {
  const label = element.id ? document.querySelector(`label[for="${CSS.escape(element.id)}"]`)?.textContent?.trim() : '';
  if (label) return [{ kind: 'label', value: label }];
  const text = (element.textContent || '').trim();
  if (element instanceof HTMLElement && text && text.length <= 120 && !element.querySelector('*')) return [{ kind: 'text', value: text }];
  const tag = element.tagName.toLowerCase();
  const id = (element as HTMLElement).id;
  return [{ kind: 'css', value: id ? `#${CSS.escape(id)}` : `${tag}:nth-of-type(${Array.from(element.parentElement?.children || []).indexOf(element) + 1})` }];
}
export function redactedValue(element: HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement): string | undefined {
  return sensitive(element) ? undefined : element.value;
}
export class RecorderCore {
  readonly recording: Recording = { version: '1', id: crypto.randomUUID(), events: [] };
  constructor(private readonly allowed: Set<string>) {}
  add(event: Event): void {
    if (!permitted(event.url, this.allowed)) return;
    const previous = this.recording.events.at(-1);
    if (event.kind === 'fill' && previous?.kind === 'fill' && JSON.stringify(previous.selectors) === JSON.stringify(event.selectors)) { previous.value = event.value; previous.timestamp = event.timestamp; return; }
    this.recording.events.push({ ...event });
  }
  export(): Recording { return structuredClone(this.recording); }
}
export function downloadName(recording: Recording): string { return `workflowcapture-${recording.id}.json`; }
