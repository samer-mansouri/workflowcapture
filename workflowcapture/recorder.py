"""Context-wide Playwright browser workflow recorder."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import Mapping
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .origins import extract_url_origin, validate_allowed_origins
from .schema import (
    SENSITIVE_KEY_PATTERN,
    SENSITIVE_KEY_RE,
    SENSITIVE_QUERY_KEY_RE,
    SENSITIVE_VALUE_RE,
    sanitize_fragment,
)

_SENSITIVE = SENSITIVE_KEY_RE
_SENSITIVE_QUERY = SENSITIVE_QUERY_KEY_RE
_ALLOWED_KINDS = {"navigate", "click", "fill", "select", "observe"}


class Recorder:
    """Record user interactions from every page in a Playwright context."""

    def __init__(self, allowed_origins: set[str], *, allow_private_origins: bool = False):
        self.allowed_origins = validate_allowed_origins(allowed_origins, allow_private_origins=allow_private_origins)
        self.id = str(uuid.uuid4())
        self._context: Any = None
        self._events: list[dict[str, Any]] = []
        self._pages: set[Any] = set()
        self._pending_navigation: dict[Any, str] = {}
        self._observe_open: dict[Any, bool] = {}
        self._started = False
        self._stopped = False

    async def start(self, context: Any) -> None:
        if self._started:
            raise RuntimeError("recorder already started")
        self._context = context
        self._started = True
        await context.expose_binding("__workflowcapture_record", self._binding)
        await context.add_init_script(script=_INIT_SCRIPT)
        context.on("page", self._on_page)
        for page in list(context.pages):
            self._attach_page(page)
            await self._install(page)
            self._record_existing_page(page)

    async def stop(self) -> dict[str, Any]:
        if not self._started:
            raise RuntimeError("recorder has not started")
        if self._stopped:
            return self._export()
        await asyncio.sleep(0)
        self._stopped = True
        return self._export()

    def _export(self) -> dict[str, Any]:
        return {"version": "1", "id": self.id, "events": list(self._events)}

    def _on_page(self, page: Any) -> None:
        self._attach_page(page)
        task = asyncio.create_task(self._install(page))
        task.add_done_callback(lambda done: done.exception() if not done.cancelled() else None)

    def _attach_page(self, page: Any) -> None:
        if page in self._pages:
            return
        self._pages.add(page)
        page.on("framenavigated", lambda frame: self._on_navigation(page, frame))

    async def _install(self, page: Any) -> None:
        try:
            await page.evaluate("() => window.__workflowcapture_install && window.__workflowcapture_install()")
        except Exception:
            # A page can close between the context page event and installation.
            return

    def _record_existing_page(self, page: Any) -> None:
        url = getattr(page, "url", "")
        if callable(url):
            url = url()
        self._append("navigate", url, context={"navigation_source": "existing_tab"})

    def _on_navigation(self, page: Any, frame: Any) -> None:
        if getattr(frame, "parent_frame", None) is not None:
            return
        self._observe_open[page] = False
        url = getattr(page, "url", "")
        if callable(url):
            url = url()
        source = self._pending_navigation.pop(page, "native")
        self._append("navigate", url, context={"navigation_source": source})

    async def _binding(self, source: Any, payload: Any) -> None:
        if self._stopped or not isinstance(payload, Mapping):
            return
        page = source.get("page")
        frame = source.get("frame")
        if not page or frame != page.main_frame or not self._is_allowed(frame.url):
            return
        kind = payload.get("kind")
        if kind not in {"click", "fill", "select", "observe"}:
            return
        url = frame.url
        selectors = self._clean_selectors(payload.get("selectors"))
        if kind == "observe":
            selectors = [sel for sel in selectors if sel["kind"] == "css"]
        if not selectors:
            return
        if kind == "click":
            self._pending_navigation[page] = "ui"
            self._observe_open[page] = True
        elif kind in {"fill", "select"}:
            self._observe_open[page] = False
        elif not self._observe_open.get(page, False):
            return
        value = payload.get("value") if kind in {"fill", "select", "observe"} else None
        if value is not None and not isinstance(value, str):
            return
        if kind == "observe" and (
            not isinstance(value, str)
            or len(value) < 3
            or len(value) > 500
            or _SENSITIVE.search(value)
            or SENSITIVE_VALUE_RE.search(value)
        ):
            return
        self._append(kind, url, selectors=selectors, value=value)

    def _append(
        self,
        kind: str,
        url: Any,
        *,
        selectors: list[dict[str, str]] | None = None,
        value: str | None = None,
        context: dict[str, str] | None = None,
    ) -> None:
        if self._stopped or kind not in _ALLOWED_KINDS or not isinstance(url, str):
            return
        parsed = urlsplit(url)
        if parsed.username or parsed.password or not self._is_allowed(url):
            return
        query = urlencode([
            (key, val)
            for key, val in parse_qsl(parsed.query, keep_blank_values=True)
            if not _SENSITIVE_QUERY.search(key) and not SENSITIVE_VALUE_RE.search(val)
        ])
        fragment = sanitize_fragment(parsed.fragment)
        url = urlunsplit((parsed.scheme, parsed.netloc, parsed.path, query, fragment))
        event: dict[str, Any] = {
            "kind": kind,
            "url": url,
            "timestamp": time.time(),
        }
        if selectors:
            event["selectors"] = selectors
        if value is not None:
            event["value"] = value
        if context:
            event["context"] = context
        if kind == "fill" and self._events:
            previous = self._events[-1]
            if (
                previous["kind"] == "fill"
                and previous.get("url") == url
                and previous.get("selectors") == selectors
            ):
                self._events[-1] = event
                return
        self._events.append(event)

    def _is_allowed(self, url: str) -> bool:
        return self._origin(url) in self.allowed_origins

    @staticmethod
    def _origin(url: str) -> str:
        try:
            return extract_url_origin(url)
        except ValueError:
            return ""

    @staticmethod
    def _clean_selectors(raw: Any) -> list[dict[str, str]]:
        if not isinstance(raw, list):
            return []
        cleaned: list[dict[str, str]] = []
        for item in raw:
            if not isinstance(item, Mapping):
                continue
            kind, value = item.get("kind"), item.get("value")
            if kind not in {"role", "label", "text", "css"} or not isinstance(value, str) or not value:
                continue
            if _SENSITIVE.search(value) or SENSITIVE_VALUE_RE.search(value) or len(value) > 500:
                continue
            result = {"kind": kind, "value": value}
            if kind == "role":
                role = item.get("role")
                if not isinstance(role, str) or not role or _SENSITIVE.search(role):
                    continue
                result["role"] = role
            cleaned.append(result)
        return cleaned


_INIT_SCRIPT = r"""
(() => {
  if (window.__workflowcapture_install) return;
  const sensitive = new RegExp(__SENSITIVE_KEY_PATTERN__, 'i');
  const sensitiveValue = new RegExp(__SENSITIVE_VALUE_PATTERN__, 'i');
  const puaRe = /[\uE000-\uF8FF]|[\uDB80-\uDBFF][\uDC00-\uDFFF]/;
  const cssEscape = (window.CSS && CSS.escape) || (value => String(value).replace(/[^a-zA-Z0-9_-]/g, '\\$&'));
  const attrEscape = value => String(value).replace(/\\/g, '\\\\').replace(/"/g, '\\"');
  const collapse = value => typeof value === 'string' ? value.replace(/\s+/g, ' ').trim() : '';
  const clean = value => typeof value === 'string' && value.length && value.length <= 500 && !sensitive.test(value) && !sensitiveValue.test(value)
    ? value : null;
  // Frameworks regenerate these identifiers on every render, so they cannot be replayed.
  const generatedValue = /^(?:view|ember|react-|radix-|mui-|headlessui-|ui-id-)[\w:-]*\d+$/i;
  const stable = value => clean(value) && !generatedValue.test(value) ? value : null;
  const stableData = attr => attr.name.startsWith('data-') && !attr.name.endsWith('-cid') && !sensitive.test(attr.name)
    ? stable(attr.value) : null;
  const isUnique = sel => {
    if (!sel || typeof document === 'undefined' || typeof document.querySelectorAll !== 'function') return false;
    try {
      return document.querySelectorAll(sel).length === 1;
    } catch {
      return false;
    }
  };
  const cleanAttrSelector = el => {
    const tag = el.localName;
    if (!tag) return null;
    if (el.id && stable(el.id)) {
      const idSel = '#' + cssEscape(el.id);
      if (isUnique(idSel)) return idSel;
    }
    const nameAttr = el.getAttribute('name');
    if (nameAttr && clean(nameAttr)) {
      const nameSel = `${tag}[name="${attrEscape(nameAttr)}"]`;
      if (isUnique(nameSel)) return nameSel;
    }
    for (const attr of Array.from(el.attributes || [])) {
      const val = stableData(attr);
      if (!val || val.length > 120) continue;
      const dataSel = `${tag}[${attr.name}="${attrEscape(val)}"]`;
      if (isUnique(dataSel)) return dataSel;
    }
    return null;
  };
  const css = element => {
    if (!(element instanceof Element)) return null;
    if (typeof element.getRootNode === 'function' && element.getRootNode() !== document) return null;
    const direct = cleanAttrSelector(element);
    if (direct) return direct;
    const parts = [];
    let current = element;
    while (current && current.nodeType === 1 && parts.length < 20) {
      const local = current.localName;
      if (!local) break;
      if (current !== element) {
        const anchor = cleanAttrSelector(current);
        if (anchor) {
          const anchored = [anchor, ...parts].join(' > ');
          if (isUnique(anchored)) return anchored;
        }
      }
      let part = local;
      const nameAttr = current.getAttribute('name');
      if (nameAttr && clean(nameAttr)) {
        part += `[name="${attrEscape(nameAttr)}"]`;
      } else {
        let addedData = false;
        for (const attr of Array.from(current.attributes || [])) {
          const val = stableData(attr);
          if (val && val.length <= 120) {
            part += `[${attr.name}="${attrEscape(val)}"]`;
            addedData = true;
            break;
          }
        }
        if (!addedData) {
          const classes = [...current.classList].filter(x => clean(x)).slice(0, 2);
          if (classes.length) part += '.' + classes.map(cssEscape).join('.');
        }
      }
      const parent = current.parentElement;
      if (parent) {
        const same = [...parent.children].filter(x => x.localName === local);
        if (same.length > 1) part += `:nth-of-type(${same.indexOf(current) + 1})`;
      }
      parts.unshift(part);
      const candidate = parts.join(' > ');
      if (isUnique(candidate)) return candidate;
      current = parent;
    }
    return null;
  };
  const isHidden = el => {
    if (!(el instanceof Element)) return false;
    if (el.hasAttribute('hidden') || el.getAttribute('aria-hidden') === 'true') return true;
    if (typeof getComputedStyle === 'function') {
      const st = getComputedStyle(el);
      if (st && (st.display === 'none' || st.visibility === 'hidden' || st.visibility === 'collapse')) return true;
    }
    return false;
  };
  const parseCssContent = raw => {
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
  };
  const pseudoText = (el, pseudo) => {
    if (typeof getComputedStyle !== 'function') return '';
    const st = getComputedStyle(el, pseudo);
    if (!st || st.display === 'none' || st.visibility === 'hidden' || st.visibility === 'collapse') return '';
    return parseCssContent(st.content);
  };
  const computeAccName = (el, visited, allowHidden, isRoot) => {
    if (!(el instanceof Element)) return '';
    if (el.shadowRoot) return null;
    if (!allowHidden && isHidden(el)) return '';
    if (visited.has(el)) return '';
    visited.add(el);
    if (!allowHidden && el.hasAttribute('aria-labelledby')) {
      const ids = el.getAttribute('aria-labelledby').trim().split(/\s+/).filter(Boolean);
      const refParts = [];
      for (const id of ids) {
        const ref = document.getElementById(id);
        if (ref) {
          const part = computeAccName(ref, visited, true, false);
          if (part === null) return null;
          if (collapse(part)) refParts.push(collapse(part));
        }
      }
      const joined = collapse(refParts.join(' '));
      if (joined) return joined;
    }
    const ariaLabel = collapse(el.getAttribute('aria-label'));
    if (ariaLabel) return ariaLabel;
    const tag = el.localName;
    if (tag === 'img' || tag === 'area' || (tag === 'input' && (el.getAttribute('type') || '').toLowerCase() === 'image')) {
      return collapse(el.getAttribute('alt'));
    }
    if (tag === 'input') {
      const t = (el.getAttribute('type') || '').toLowerCase();
      if (t === 'submit' || t === 'button' || t === 'reset') {
        const attrVal = el.hasAttribute('value') ? el.getAttribute('value') : el.value;
        const val = collapse(attrVal);
        if (val) return val;
        if (t === 'submit') return 'Submit';
        if (t === 'reset') return 'Reset';
        return '';
      }
    }
    if (tag === 'svg') {
      const titleEl = Array.from(el.children || []).find(c => c.localName === 'title' && !isHidden(c));
      return titleEl ? collapse(titleEl.textContent) : '';
    }
    const before = pseudoText(el, '::before');
    if (before === null) return null;
    const after = pseudoText(el, '::after');
    if (after === null) return null;
    const chunks = [];
    for (const node of Array.from(el.childNodes || [])) {
      if (node.nodeType === 3) {
        chunks.push(node.nodeValue || '');
      } else if (node.nodeType === 1) {
        const childTag = node.localName;
        if (['script', 'style', 'noscript', 'template'].includes(childTag)) continue;
        if (childTag === 'slot') return null;
        const childName = computeAccName(node, visited, allowHidden, false);
        if (childName === null) return null;
        if (collapse(childName) && typeof getComputedStyle === 'function' && getComputedStyle(node).display !== 'inline') {
          chunks.push(' ' + childName + ' ');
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
  };
  const accessibleName = element => {
    const name = computeAccName(element, new Set(), false, true);
    if (!name || puaRe.test(name)) return null;
    return name;
  };
  const selectors = element => {
    if (!(element instanceof Element)) return [];
    const result = [];
    const add = (kind, value, role) => {
      value = clean(value);
      if (!value || result.some(x => x.kind === kind && x.value === value && x.role === role)) return;
      const item = {kind, value};
      if (role) item.role = role;
      result.push(item);
    };
    const tag = element.localName;
    const type = (element.getAttribute('type') || '').toLowerCase();
    const name = element.getAttribute('name') || '';
    const descriptors = [name, element.id, element.getAttribute('aria-label'),
                         element.getAttribute('placeholder'), element.getAttribute('autocomplete'),
                         ...(element.getAttribute('aria-labelledby') || '').split(/\s+/)
                           .map(id => id && document.getElementById(id)?.textContent),
                         ...Array.from(element.labels || [], label => label.textContent)].join(' ');
    if (['password', 'hidden', 'file', 'checkbox', 'radio'].includes(type) ||
        element.closest('[hidden]') || sensitive.test(descriptors) ||
        /^cc-(?:type|name)$/i.test(element.getAttribute('autocomplete') || '')) return [];
    const labelled = element.getAttribute('aria-label');
    const label = labelled || (element.id && document.querySelector(`label[for="${CSS.escape(element.id)}"]`)?.textContent);
    if (label) add('label', collapse(label));
    const role = element.getAttribute('role') || ({button:'button', a:'link', input: (type === 'submit' || type === 'button') ? 'button' : 'textbox', textarea:'textbox', select:'combobox'}[tag]);
    const isButtonInput = tag === 'input' && (type === 'submit' || type === 'button');
    if (role && (!['input', 'textarea', 'select'].includes(tag) || isButtonInput)) {
      const accessible = accessibleName(element);
      if (accessible) add('role', accessible, role);
    }
    if (tag === 'button' || tag === 'a' || element.getAttribute('role') === 'button') {
      const txt = typeof element.innerText === 'string' ? element.innerText : element.textContent;
      add('text', collapse(txt));
    }
    add('css', css(element));
    return result;
  };
  // A value that becomes visible after a click is evidence that an in-page save was accepted.
  const SKIP_OBSERVE_TAGS = new Set([
    'script', 'style', 'template', 'option', 'input', 'textarea', 'select', 'noscript',
  ]);
  const FORM_CONTROL_SELECTOR = 'input, textarea, select, [contenteditable]:not([contenteditable="false"])';
  // An error message may repeat the refused value.
  const ALERT_SELECTOR = '[role="alert"], [role="alertdialog"], [aria-live="assertive"], .alert, .alert-danger, .alert-error';
  const trackedFills = new Map();
  let trackedUrl = location.href;
  let activeObserver = null;

  const stopObserver = () => {
    if (!activeObserver) return;
    const obs = activeObserver;
    activeObserver = null;
    obs.observer.disconnect();
    clearTimeout(obs.deadlineTimer);
    if (obs.checkTimer !== null) clearTimeout(obs.checkTimer);
    window.removeEventListener('pagehide', stopObserver, true);
    window.removeEventListener('hashchange', stopObserver, true);
    window.removeEventListener('popstate', stopObserver, true);
  };

  const hasVisibleAncestorChain = el => {
    let cur = el;
    while (cur && cur.nodeType === 1) {
      if (isHidden(cur)) return false;
      cur = cur.parentElement;
    }
    return true;
  };

  const findDisplayedElements = targets => {
    const found = new Map();
    if (!targets.length || !document.body || !hasVisibleAncestorChain(document.body)) return found;
    const targetSet = new Set(targets);
    let minLen = Infinity;
    for (const t of targetSet) {
      if (t.length < minLen) minLen = t.length;
    }
    const visit = el => {
      const subtreeMatched = new Set();
      if (!(el instanceof Element)) return subtreeMatched;
      const tag = el.localName;
      if (!tag || SKIP_OBSERVE_TAGS.has(tag) || el.isContentEditable) return subtreeMatched;
      if (isHidden(el) || el.matches(ALERT_SELECTOR)) return subtreeMatched;
      if ((el.textContent || '').length < minLen) return subtreeMatched;
      for (const child of Array.from(el.children || [])) {
        const childMatched = visit(child);
        for (const m of childMatched) subtreeMatched.add(m);
      }
      if (!el.querySelector(FORM_CONTROL_SELECTOR)) {
        let hasBox = true;
        if (typeof el.getBoundingClientRect === 'function') {
          const rect = el.getBoundingClientRect();
          hasBox = rect.width > 0 || rect.height > 0;
        }
        if (hasBox) {
          const rawText = typeof el.innerText === 'string' ? el.innerText : el.textContent;
          const txt = collapse(rawText);
          if (targetSet.has(txt) && !subtreeMatched.has(txt)) {
            subtreeMatched.add(txt);
            if (!found.has(txt)) found.set(txt, el);
          }
        }
      }
      return subtreeMatched;
    };
    visit(document.body);
    return found;
  };

  // Attributes often repeat the displayed value; such a selector would only match this one record.
  const reusableCss = (element, value) => {
    const literals = [attrEscape(value), cssEscape(value)].map(text => text.toLowerCase());
    for (let el = element; el && el !== document.body && collapse(el.innerText) === value; el = el.parentElement) {
      if (el.querySelector(FORM_CONTROL_SELECTOR)) return null;
      const selector = css(el);
      if (selector && !literals.some(text => selector.toLowerCase().includes(text))) return selector;
    }
    return null;
  };

  const startObserver = () => {
    stopObserver();
    const candidates = [];
    for (const val of trackedFills.values()) {
      if (!candidates.includes(val)) candidates.push(val);
    }
    if (!candidates.length) return;
    const initialMatches = findDisplayedElements(candidates);
    const pending = candidates.filter(val => !initialMatches.has(val));
    if (!pending.length) return;

    const clickUrl = location.href;
    const emitted = new Set();
    let emittedCount = 0;

    const check = () => {
      if (!activeObserver) return;
      if (location.href !== clickUrl) {
        stopObserver();
        return;
      }
      const remaining = pending.filter(val => !emitted.has(val));
      if (!remaining.length || emittedCount >= 5) {
        stopObserver();
        return;
      }
      const matches = findDisplayedElements(remaining);
      for (const val of remaining) {
        if (emittedCount >= 5) break;
        const el = matches.get(val);
        if (!el) continue;
        const cssSel = reusableCss(el, val);
        if (!cssSel) continue;
        emitted.add(val);
        emittedCount += 1;
        window.__workflowcapture_record({
          kind: 'observe',
          selectors: [{kind: 'css', value: cssSel}],
          value: val,
        });
      }
      if (emittedCount >= 5 || emitted.size >= pending.length) {
        stopObserver();
      }
    };

    const scheduleCheck = () => {
      if (!activeObserver || activeObserver.checkTimer !== null) return;
      activeObserver.checkTimer = setTimeout(() => {
        if (!activeObserver) return;
        activeObserver.checkTimer = null;
        check();
      }, 50);
    };
    const observer = new MutationObserver(scheduleCheck);
    observer.observe(document.documentElement, {
      childList: true,
      subtree: true,
      characterData: true,
      attributes: true,
    });
    const deadlineTimer = setTimeout(() => {
      check();
      stopObserver();
    }, 5000);
    activeObserver = {observer, checkTimer: null, deadlineTimer};
    window.addEventListener('pagehide', stopObserver, true);
    window.addEventListener('hashchange', stopObserver, true);
    window.addEventListener('popstate', stopObserver, true);
  };

  const send = (kind, element, value) => {
    if (!element || !window.__workflowcapture_record) return;
    stopObserver();
    if (trackedUrl !== location.href) {
      trackedFills.clear();
      trackedUrl = location.href;
    }
    const sels = selectors(element);
    if (!sels.length) {
      if (kind === 'fill') trackedFills.delete(element);
      return;
    }
    const data = {kind, selectors: sels};
    if (kind !== 'click') {
      const rawValue = value ?? (element.value || '');
      data.value = rawValue;
      if (kind === 'fill') {
        const collapsed = collapse(rawValue);
        if (
          collapsed.length >= 3 &&
          collapsed.length <= 500 &&
          rawValue.length <= 500 &&
          !sensitive.test(rawValue) &&
          !sensitive.test(collapsed) &&
          !sensitiveValue.test(rawValue)
        ) {
          trackedFills.set(element, collapsed);
        } else {
          trackedFills.delete(element);
        }
      }
    }
    window.__workflowcapture_record(data);
    if (kind === 'click') startObserver();
  };
  let installed = false;
  window.__workflowcapture_install = () => {
    if (installed) return;
    installed = true;
    document.addEventListener('click', event => {
      if (!event.isTrusted) return;
      const element = event.target?.closest?.('button,a,[role="button"],input[type="submit"],input[type="button"]');
      if (element) send('click', element);

    }, true);
    document.addEventListener('input', event => {
      if (!event.isTrusted) return;
      const element = event.target;
      if (element?.matches?.('input,textarea') && (element.type || '').toLowerCase() !== 'password') send('fill', element, element.value);
    }, true);
    document.addEventListener('change', event => {
      if (!event.isTrusted) return;
      const element = event.target;
      if (element?.matches?.('select')) send('select', element, [...element.selectedOptions].map(x => x.value).join(','));
      else if (element?.matches?.('input,textarea') && (element.type || '').toLowerCase() !== 'password') send('fill', element, element.value);
    }, true);
  };
  window.__workflowcapture_install();
})();
""".replace("__SENSITIVE_KEY_PATTERN__", json.dumps(SENSITIVE_KEY_PATTERN)).replace(
    "__SENSITIVE_VALUE_PATTERN__", json.dumps(SENSITIVE_VALUE_RE.pattern)
)
