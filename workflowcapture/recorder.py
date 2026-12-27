"""Context-wide Playwright browser workflow recorder."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import Mapping
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .schema import SENSITIVE_KEY_PATTERN, SENSITIVE_KEY_RE, SENSITIVE_QUERY_KEY_RE

_SENSITIVE = SENSITIVE_KEY_RE
_SENSITIVE_QUERY = SENSITIVE_QUERY_KEY_RE
_ALLOWED_KINDS = {"navigate", "click", "fill", "select"}


class Recorder:
    """Record user interactions from every page in a Playwright context."""

    def __init__(self, allowed_origins: set[str]):
        self.allowed_origins = {self._origin(value) for value in allowed_origins} - {""}
        if not self.allowed_origins:
            raise ValueError("at least one HTTP origin is required")
        self.id = str(uuid.uuid4())
        self._context: Any = None
        self._events: list[dict[str, Any]] = []
        self._pages: set[Any] = set()
        self._pending_navigation: dict[Any, str] = {}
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
        if kind not in {"click", "fill", "select"}:
            return
        url = frame.url
        selectors = self._clean_selectors(payload.get("selectors"))
        if not selectors:
            return
        if kind == "click" and page is not None:
            self._pending_navigation[page] = "ui"
        value = payload.get("value") if kind in {"fill", "select"} else None
        if value is not None and not isinstance(value, str):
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
        query = urlencode([(key, value) for key, value in parse_qsl(parsed.query, keep_blank_values=True)
                           if not _SENSITIVE_QUERY.search(key)])
        url = urlunsplit((parsed.scheme, parsed.netloc, parsed.path, query, ""))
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
            if previous["kind"] == "fill" and previous.get("selectors") == selectors:
                self._events[-1] = event
                return
        self._events.append(event)

    def _is_allowed(self, url: str) -> bool:
        return self._origin(url) in self.allowed_origins

    @staticmethod
    def _origin(url: str) -> str:
        parts = urlsplit(url)
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            return ""
        host = parts.hostname.lower()
        try:
            port = parts.port
        except ValueError:
            return ""
        if ":" in host:
            host = f"[{host}]"
        if port and not ((parts.scheme == "http" and port == 80) or (parts.scheme == "https" and port == 443)):
            host = f"{host}:{port}"
        return f"{parts.scheme}://{host}"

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
            if _SENSITIVE.search(value) or len(value) > 500:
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
  const cssEscape = (window.CSS && CSS.escape) || (value => String(value).replace(/[^a-zA-Z0-9_-]/g, '\\$&'));
  const clean = value => typeof value === 'string' && value.length && value.length <= 500 && !sensitive.test(value) ? value : null;
  const css = element => {
    if (!(element instanceof Element)) return null;
    if (element.id && clean(element.id)) return '#' + cssEscape(element.id);
    const parts = [];
    let current = element;
    while (current && current.nodeType === 1 && parts.length < 4) {
      let part = current.localName;
      if (!part) break;
      const classes = [...current.classList].filter(x => clean(x)).slice(0, 2);
      if (classes.length) part += '.' + classes.map(cssEscape).join('.');
      const parent = current.parentElement;
      if (parent) {
        const same = [...parent.children].filter(x => x.localName === current.localName);
        if (same.length > 1) part += `:nth-of-type(${same.indexOf(current) + 1})`;
      }
      parts.unshift(part);
      current = parent;
    }
    return parts.join(' > ');
  };
  const selectors = element => {
    if (!(element instanceof Element)) return [];
    const result = [];
    const add = (kind, value, role) => {
      value = clean(value);
      if (!value || result.some(x => x.kind === kind && x.value === value)) return;
      const item = {kind, value};
      if (role) item.role = role;
      result.push(item);
    };
    const tag = element.localName;
    const type = (element.getAttribute('type') || '').toLowerCase();
    const name = element.getAttribute('name') || '';
    const descriptors = [name, element.id, element.getAttribute('aria-label'),
                         element.getAttribute('placeholder'), element.getAttribute('autocomplete'),
                         ...Array.from(element.labels || [], label => label.textContent)].join(' ');
    if (['password', 'hidden', 'file', 'checkbox', 'radio'].includes(type) ||
        element.closest('[hidden]') || sensitive.test(descriptors)) return [];
    const labelled = element.getAttribute('aria-label');
    const label = labelled || (element.id && document.querySelector(`label[for="${CSS.escape(element.id)}"]`)?.textContent);
    if (label) add('label', label.trim());
    const role = element.getAttribute('role') || ({button:'button', a:'link', input: type === 'submit' ? 'button' : 'textbox', textarea:'textbox', select:'combobox'}[tag]);
    const accessible = labelled || element.textContent?.trim();
    if (role && accessible && !['input','textarea','select'].includes(tag)) add('role', accessible.trim(), role);
    if (tag === 'button' || tag === 'a') add('text', element.textContent?.trim());
    add('css', css(element));
    return result;
  };
  const send = (kind, element, value) => {
    if (!element || !window.__workflowcapture_record) return;
    const data = {kind, selectors: selectors(element)};
    if (kind !== 'click') data.value = value ?? (element.value || '');
    window.__workflowcapture_record(data);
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
""".replace("__SENSITIVE_KEY_PATTERN__", json.dumps(SENSITIVE_KEY_PATTERN))
