"""Generic asynchronous Playwright workflow executor."""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import Awaitable, Callable, Iterable, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit

from .origins import (
    extract_url_origin,
    is_private_or_local_host,
    is_write_guard_excepted,
    serialize_write_guard_exceptions,
    validate_allowed_origins,
    validate_write_guard_exceptions,
)
from .schema import (
    SENSITIVE_KEY_PATTERN,
    SENSITIVE_KEY_RE,
    SENSITIVE_VALUE_RE,
    Action,
    Condition,
    Selector,
    Workflow,
    match_url_template,
)

_DEFAULT_TIMEOUT_MS = 30_000
_MAX_TIMEOUT_MS = 300_000
_MAX_ALERT_LENGTH = 200
_SAFE_RETRIES = {"navigate", "read_text", "extract", "wait", "assert"}
_SAFE_HTTP_METHODS = {"GET", "HEAD", "OPTIONS"}
_REFERENCE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
_SENSITIVE_ASSIGN_RE = re.compile(
    rf"({SENSITIVE_KEY_PATTERN})\s*[:=]\s*\S+",
    re.IGNORECASE,
)
_ALERT_SELECTOR = (
    '[role="alert"], [role="alertdialog"], [aria-live="assertive"], '
    ".alert-danger, .alert-error, .alert"
)

_FORM_GUARD_SCRIPT = r"""
(() => {
  const cfg = __CFG_JSON__;
  window.__wc_write_guard_cfg = cfg;
  if (window.__wc_write_guard_installed) return;
  window.__wc_write_guard_installed = true;
  const isExcepted = (rawUrl, method) => {
    const active = window.__wc_write_guard_cfg;
    if (!active || !active.enabled) return true;
    try {
      const parsed = new URL(rawUrl || window.location.href, window.location.href);
      if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return false;
      if (parsed.username || parsed.password) return false;
      const m = String(method || 'GET').toUpperCase();
      const origin = parsed.origin;
      const path = parsed.pathname || '/';
      for (const item of active.exceptions || []) {
        if (item.origin !== origin || item.path !== path) continue;
        if (item.method === null && (m === 'GET' || m === 'POST')) return true;
        if (item.method === m) return true;
      }
    } catch (_) {
      return false;
    }
    return false;
  };
  const blockForm = (form, submitter) => {
    const active = window.__wc_write_guard_cfg;
    if (!active || !active.enabled) return false;
    const rawAction =
      (submitter && submitter.getAttribute && submitter.getAttribute('formaction')) ||
      (form && form.getAttribute && form.getAttribute('action')) ||
      window.location.href;
    const rawMethod =
      (submitter && submitter.getAttribute && submitter.getAttribute('formmethod')) ||
      (form && form.getAttribute && form.getAttribute('method')) ||
      'GET';
    if (isExcepted(rawAction, rawMethod)) return false;
    if (window.__workflowcapture_unapproved_write) {
      window.__workflowcapture_unapproved_write({
        kind: 'form_submission',
        method: String(rawMethod).toUpperCase(),
        url: String(rawAction),
      });
    }
    return true;
  };
  document.addEventListener('submit', (event) => {
    if (blockForm(event.target, event.submitter || null)) {
      event.preventDefault();
      event.stopImmediatePropagation();
    }
  }, true);
  const origSubmit = HTMLFormElement.prototype.submit;
  HTMLFormElement.prototype.submit = function() {
    if (blockForm(this, null)) return;
    return origSubmit.apply(this, arguments);
  };
  const origRequestSubmit = HTMLFormElement.prototype.requestSubmit;
  if (origRequestSubmit) {
    HTMLFormElement.prototype.requestSubmit = function(submitter) {
      if (blockForm(this, submitter || null)) return;
      return origRequestSubmit.apply(this, arguments);
    };
  }
})();
"""


class ExecutionResult:
    def __init__(
        self,
        status: str,
        outputs: dict[str, Any],
        events: list[dict[str, Any]],
        error: str | None = None,
    ) -> None:
        self.status = status
        self.outputs = outputs
        self.events = events
        self.error = error


class _ExecutionError(RuntimeError):
    pass


def _origin(url: str) -> str:
    try:
        return extract_url_origin(url)
    except ValueError:
        return ""


def _allowed_origins(values: set[str], *, allow_private_origins: bool = False) -> set[str]:
    return validate_allowed_origins(values, allow_private_origins=allow_private_origins)


def _is_main_frame_navigation(request: Any) -> bool:
    """Blocked images, scripts, and embedded frames are aborted without failing the whole run."""
    if not getattr(request, "is_navigation_request", lambda: False)():
        return False
    try:
        return request.frame.parent_frame is None
    except Exception:
        return True  # The frame of a brand-new page is not available yet; treat it as top level.


async def _check_destination_allowed(
    url: str,
    origins: set[str],
    *,
    allow_private_origins: bool,
    label: str,
) -> str:
    origin = _origin(url)
    if not origin or origin not in origins:
        raise _ExecutionError(f"{label} origin is not allowed")
    if not allow_private_origins:
        hostname = urlsplit(url).hostname or ""
        if await asyncio.to_thread(is_private_or_local_host, hostname):
            raise _ExecutionError(f"{label} targets a blocked private or local address")
    return origin


def _resolve(value: Any, variables: Mapping[str, Any]) -> Any:
    if not isinstance(value, str):
        return value
    match = _REFERENCE.fullmatch(value)
    if match:
        name = match.group(1)
        if name not in variables:
            raise _ExecutionError(f"unknown reference: {name}")
        return variables[name]

    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in variables:
            raise _ExecutionError(f"unknown reference: {name}")
        return str(variables[name])

    return _REFERENCE.sub(replace, value)


async def _one(locator: Any, *, actionable: bool) -> Any:
    count = await locator.count()
    if count != 1:
        raise _ExecutionError(f"selector matched {count} elements; expected exactly one")
    if actionable:
        if not await locator.is_visible():
            raise _ExecutionError("selector matched a hidden element")
        if not await locator.is_enabled():
            raise _ExecutionError("selector matched a disabled element")
    return locator


async def _resolve_selector(page: Any, selectors: list[Selector], variables: Mapping[str, Any], *, actionable: bool) -> Any:
    errors: list[str] = []
    for selector in selectors:
        if selector.kind == "css" and _REFERENCE.search(selector.value):
            raise _ExecutionError("variable references are forbidden in CSS selectors")
        value = str(_resolve(selector.value, variables))
        if selector.kind == "role":
            locator = page.get_by_role(selector.role, name=value, exact=True)
        elif selector.kind == "label":
            locator = page.get_by_label(value, exact=True)
        elif selector.kind == "text":
            locator = page.get_by_text(value, exact=True)
        else:
            locator = page.locator("css=" + value)
        try:
            return await _one(locator, actionable=actionable)
        except Exception as exc:
            errors.append(str(exc))
    raise _ExecutionError("no unique selector match: " + "; ".join(errors))


async def _wait_for_selector(page: Any, selectors: list[Selector], variables: Mapping[str, Any],
                             *, actionable: bool, timeout_ms: int) -> Any:
    deadline = time.monotonic() + timeout_ms / 1000 * 0.9
    while True:
        try:
            return await _resolve_selector(page, selectors, variables, actionable=actionable)
        except _ExecutionError:
            if time.monotonic() >= deadline:
                raise
            await asyncio.sleep(0.05)


async def _condition(condition: Condition, page: Any, variables: Mapping[str, Any]) -> bool:
    value = _resolve(condition.value, variables)
    if condition.kind == "variable_equals":
        return variables.get(condition.variable) == value
    if condition.kind == "url_equals":
        return page.url == str(value)
    if condition.kind == "url_template":
        return match_url_template(page.url, str(value))
    locator = await _resolve_selector(page, condition.selectors or [], variables, actionable=False)
    if not await locator.is_visible():
        return False
    return condition.kind == "visible" or (await locator.inner_text()).split() == str(value).split()


def _scrub_alert_text(
    text: str,
    workflow: Workflow,
    variables: Mapping[str, Any],
) -> str:
    cleaned = " ".join(text.split())
    if not cleaned:
        return ""
    cleaned = SENSITIVE_VALUE_RE.sub("[REDACTED]", cleaned)
    cleaned = _SENSITIVE_ASSIGN_RE.sub(r"\1=[REDACTED]", cleaned)
    for param_name in workflow.parameters:
        if SENSITIVE_KEY_RE.search(param_name):
            raw_val = variables.get(param_name)
            if isinstance(raw_val, str) and raw_val:
                cleaned = cleaned.replace(raw_val, "[REDACTED]")
    if len(cleaned) > _MAX_ALERT_LENGTH:
        return cleaned[: _MAX_ALERT_LENGTH - 3] + "..."
    return cleaned


async def _extract_visible_alert(
    page: Any,
    workflow: Workflow,
    variables: Mapping[str, Any],
) -> str:
    """Return length-limited, scrubbed text from visible page alerts using generic semantics."""
    try:
        locator = page.locator(_ALERT_SELECTOR)
        count = await locator.count()
    except Exception:
        return ""
    messages: list[str] = []
    for idx in range(min(count, 5)):
        try:
            item = locator.nth(idx)
            if not await item.is_visible():
                continue
            raw = (await item.inner_text()).strip()
        except Exception:
            continue
        if not raw:
            continue
        scrubbed = _scrub_alert_text(raw, workflow, variables)
        if scrubbed and scrubbed not in messages:
            messages.append(scrubbed)
    if not messages:
        return ""
    joined = "; ".join(messages)
    if len(joined) > _MAX_ALERT_LENGTH:
        return joined[: _MAX_ALERT_LENGTH - 3] + "..."
    return joined


async def _already_true(
    workflow: Workflow, write: Action, page: Any, variables: Mapping[str, Any]
) -> set[int]:
    """Identify conditions that hold before a write, which therefore cannot confirm it."""
    later = workflow.actions[workflow.actions.index(write) + 1:]
    candidates = [write.postcondition, *workflow.postconditions]
    candidates += [item.condition for item in later if item.kind in {"wait", "assert"}]
    held: set[int] = set()
    for condition in candidates:
        if condition is None:
            continue
        try:
            if await _condition(condition, page, variables):
                held.add(id(condition))
        except Exception:
            continue
    return held


async def _wait_condition(condition: Condition, page: Any, variables: Mapping[str, Any], timeout_ms: int) -> None:
    deadline = time.monotonic() + timeout_ms / 1000
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        try:
            if await _condition(condition, page, variables):
                return
        except Exception as exc:
            last_error = exc
        await asyncio.sleep(min(0.05, max(0.001, deadline - time.monotonic())))
    if last_error:
        raise _ExecutionError(f"condition timed out: {last_error}")
    raise _ExecutionError("condition timed out")


async def execute(
    workflow: Workflow,
    inputs: dict[str, Any],
    page: Any,
    *,
    allowed_origins: set[str],
    approved: bool = False,
    allow_private_origins: bool = False,
    write_guard_exceptions: Iterable[str] | None = None,
    evidence_dir: Path | None = None,
    on_event: Callable[[dict[str, Any]], Any] | None = None,
    recovery_runtime: Any | None = None,
    replay_ledger: Any | None = None,
) -> ExecutionResult:
    """Execute a validated workflow against a Playwright page."""
    events: list[dict[str, Any]] = []
    variables: dict[str, Any] = {}
    try:
        variables.update(workflow.bind_inputs(inputs))
        if workflow.risk == "write" and not approved:
            raise _ExecutionError("write workflow requires approval")
        origins = _allowed_origins(allowed_origins, allow_private_origins=allow_private_origins)
        exceptions = validate_write_guard_exceptions(write_guard_exceptions or (), allowed_origins=origins)
        for condition in workflow.preconditions:
            if not await _condition(condition, page, variables):
                raise _ExecutionError("precondition failed")
    except Exception as exc:
        return ExecutionResult("failed", {}, events, str(exc))

    guard_active = True
    unapproved_write_error: str | None = None
    navigation_blocked_error: str | None = None

    def _record_unapproved(message: str) -> None:
        nonlocal unapproved_write_error
        if guard_active and unapproved_write_error is None:
            unapproved_write_error = message

    def _record_blocked_nav(message: str) -> None:
        nonlocal navigation_blocked_error
        if guard_active and navigation_blocked_error is None:
            navigation_blocked_error = message

    def _check_guard_errors() -> None:
        if unapproved_write_error is not None:
            raise _ExecutionError(unapproved_write_error)
        if navigation_blocked_error is not None:
            raise _ExecutionError(navigation_blocked_error)

    async def route_handler(route: Any) -> None:
        req = route.request
        url = req.url
        origin = _origin(url)
        if not origin or origin not in origins:
            if _is_main_frame_navigation(req):
                _record_blocked_nav("navigation redirected to a disallowed origin")
            await route.abort()
            return
        if not allow_private_origins:
            hostname = urlsplit(url).hostname or ""
            if await asyncio.to_thread(is_private_or_local_host, hostname):
                if _is_main_frame_navigation(req):
                    _record_blocked_nav("destination targets a blocked private or local address")
                await route.abort()
                return
        method = str(getattr(req, "method", "GET") or "GET").upper()
        if guard_active and not approved and method not in _SAFE_HTTP_METHODS:
            if not is_write_guard_excepted(exceptions, method, url):
                path = urlsplit(url).path or "/"
                _record_unapproved(f"unapproved write: blocked {method} request to {origin}{path}")
                await route.abort()
                return
        await route.continue_()

    context = page.context
    await context.route("**/*", route_handler)

    if hasattr(context, "route_web_socket"):
        async def ws_route_handler(ws: Any) -> None:
            http_equiv = re.sub(r"^ws(s?)://", r"http\1://", str(ws.url), count=1, flags=re.IGNORECASE)
            ws_origin = _origin(http_equiv)
            if not ws_origin or ws_origin not in origins:
                await ws.close()
                return
            if not allow_private_origins:
                hostname = urlsplit(http_equiv).hostname or ""
                if await asyncio.to_thread(is_private_or_local_host, hostname):
                    await ws.close()
                    return
            if guard_active and not approved:
                def on_page_message(_message: Any) -> None:
                    path = urlsplit(http_equiv).path or "/"
                    _record_unapproved(f"unapproved write: blocked WebSocket send to {ws_origin}{path}")
                    task = asyncio.create_task(ws.close())
                    task.add_done_callback(lambda t: t.exception() if not t.cancelled() else None)

                ws.on_message(on_page_message)
            ws.connect_to_server()

        await context.route_web_socket("**/*", ws_route_handler)

    def _on_response(response: Any) -> None:
        if not guard_active:
            return
        resp_status = getattr(response, "status", 0)
        if not (300 <= resp_status < 400):
            return
        headers = getattr(response, "headers", None)
        if not isinstance(headers, Mapping):
            return
        location = headers.get("location") or headers.get("Location")
        if not isinstance(location, str) or not location.strip():
            return
        target = urljoin(str(getattr(response, "url", "") or ""), location.strip())
        target_origin = _origin(target)
        if not target_origin or target_origin not in origins:
            if _is_main_frame_navigation(getattr(response, "request", None)):
                _record_blocked_nav("navigation redirected to a disallowed or userinfo origin")
                return
        # Playwright cannot intercept redirected sub-requests, so a redirect to a private
        # address is detected here and fails the run even when it is not a page navigation.
        if not allow_private_origins:
            hostname = urlsplit(target).hostname or ""
            if is_private_or_local_host(hostname):
                _record_blocked_nav("navigation redirected to a blocked private or local address")

    response_listener_attached = False
    if hasattr(page, "on"):
        try:
            page.on("response", _on_response)
            response_listener_attached = True
        except Exception:
            pass

    if not approved and hasattr(context, "expose_binding") and hasattr(context, "add_init_script"):
        def _on_dom_write(_source: Any, payload: Any) -> None:
            if not guard_active:
                return
            if isinstance(payload, Mapping):
                method = str(payload.get("method", "POST")).upper()
                kind = str(payload.get("kind", "form_submission"))
                raw_url = str(payload.get("url", ""))
                url_origin = _origin(raw_url)
                path = urlsplit(raw_url).path or "/"
                target = f"{url_origin}{path}" if url_origin else path
                _record_unapproved(f"unapproved write: blocked {kind} ({method}) to {target}")
            else:
                _record_unapproved("unapproved write: blocked form submission")

        context._wc_write_guard_sink = _on_dom_write
        if not getattr(context, "_wc_write_guard_binding_registered", False):
            def _dispatch_dom_write(source: Any, payload: Any) -> None:
                sink = getattr(context, "_wc_write_guard_sink", None)
                if sink is not None:
                    sink(source, payload)

            try:
                await context.expose_binding("__workflowcapture_unapproved_write", _dispatch_dom_write)
                context._wc_write_guard_binding_registered = True
            except Exception:
                pass
        cfg_json = json.dumps(
            {"enabled": True, "exceptions": serialize_write_guard_exceptions(exceptions)},
            ensure_ascii=False,
        )
        script = _FORM_GUARD_SCRIPT.replace("__CFG_JSON__", cfg_json)
        await context.add_init_script(script=script)
        if getattr(page, "url", "about:blank") != "about:blank" and hasattr(page, "evaluate"):
            try:
                await page.evaluate(script)
            except Exception:
                pass

    side_effect_actions = [action for action in workflow.actions if action.side_effect]
    final_side_effect = side_effect_actions[-1] if side_effect_actions else None
    dispatched_actions: set[str] = set()
    post_write_condition_satisfied = False
    # Conditions that cannot prove the write because they were already true when it was dispatched.
    # After a resumed write the earlier page state is unknown, so only URL evidence counts.
    held_before_write: set[int] | None = None

    def last_write() -> Action | None:
        return next((a for a in reversed(side_effect_actions) if a.id in dispatched_actions), None)

    def confirms_write(condition: Condition | None) -> bool:
        if condition is None or condition.kind == "variable_equals":
            return False
        if held_before_write is None:
            return condition.kind == "url_template"
        return id(condition) not in held_before_write

    try:
        index = 0
        positions = {action.id: number for number, action in enumerate(workflow.actions)}
        while index < len(workflow.actions):
            action = workflow.actions[index]
            timeout_ms = min(action.timeout_ms or _DEFAULT_TIMEOUT_MS, _MAX_TIMEOUT_MS)
            if replay_ledger is not None and not replay_ledger.should_dispatch(action):
                completed = getattr(replay_ledger, "completed_writes", None)
                unresolved = getattr(replay_ledger, "unresolved_writes", None)
                is_completed = (
                    isinstance(completed, (set, frozenset))
                    and action.id in completed
                    and (not isinstance(unresolved, (set, frozenset)) or action.id not in unresolved)
                )
                if is_completed:
                    dispatched_actions.add(action.id)
                    held_before_write = None
                    post_write_condition_satisfied = confirms_write(action.postcondition)
                    events.append({"action_id": action.id, "kind": action.kind, "status": "replay_blocked", "satisfied": True})
                    index += 1
                    continue
                error = f"action {action.id} has an unresolved write and cannot be replayed"
                events.append({"action_id": action.id, "kind": action.kind, "status": "replay_blocked", "reason": "unresolved_write"})
                events.append({"action_id": action.id, "kind": action.kind, "status": "uncertain", "error": error})
                return ExecutionResult(
                    "uncertain",
                    {name: variables.get(name) for name in workflow.outputs if name in variables},
                    events,
                    error,
                )
            if action.depends_on and any(
                not any(
                    event.get("action_id") == dep
                    and (
                        event.get("status") == "succeeded"
                        or (event.get("status") == "replay_blocked" and event.get("satisfied") is True)
                    )
                    for event in events
                )
                for dep in action.depends_on
            ):
                raise _ExecutionError(f"dependencies not satisfied for {action.id}")
            if action.kind not in {"assert", "wait", "branch"} and action.condition and not await _condition(action.condition, page, variables):
                events.append({"action_id": action.id, "kind": action.kind, "status": "skipped"})
                index += 1
                continue

            if action.side_effect:
                held_before_write = await _already_true(workflow, action, page, variables)
                post_write_condition_satisfied = False

            attempts = 1 + (action.retries if action.kind in _SAFE_RETRIES and not action.side_effect else 0)
            for attempt in range(attempts):
                try:
                    event = {"action_id": action.id, "kind": action.kind, "status": "started", "attempt": attempt + 1}
                    events.append(event)
                    await _dispatch_action(
                        action,
                        page,
                        variables,
                        origins,
                        timeout_ms,
                        replay_ledger,
                        dispatched_actions,
                        allow_private_origins=allow_private_origins,
                        approved=approved,
                        check_guards=_check_guard_errors,
                    )
                    break
                except Exception as exc:
                    if replay_ledger is not None and action.side_effect:
                        replay_ledger.record(action, succeeded=False, uncertain=True)
                    _check_guard_errors()
                    if recovery_runtime is not None and not action.side_effect and action.kind in {"click", "fill", "select", "read_text", "extract"}:
                        try:
                            proposal, graph_evidence = await recovery_runtime.propose(workflow, action, str(exc), origin=_origin(page.url))
                            selectors = proposal.selectors if hasattr(proposal, "selectors") else [Selector.model_validate(s) for s in proposal["selectors"]]
                            evidence_refs = proposal.evidence_refs if hasattr(proposal, "evidence_refs") else list(proposal["evidence_refs"])
                            rationale = proposal.rationale if hasattr(proposal, "rationale") else proposal.get("rationale")
                            repaired_action = action.model_copy(update={"selectors": selectors})
                            repaired_event = {
                                "action_id": action.id,
                                "kind": action.kind,
                                "event_type": "recovery",
                                "status": "repaired",
                                "evidence_refs": evidence_refs,
                                "graph_evidence": graph_evidence,
                                "selectors": [s.model_dump(exclude_none=True) for s in selectors],
                                "rationale": rationale,
                            }
                            events.append(repaired_event)
                            if on_event:
                                callback_result = on_event(repaired_event)
                                if isinstance(callback_result, Awaitable):
                                    await callback_result
                            await _dispatch_action(
                                repaired_action,
                                page,
                                variables,
                                origins,
                                timeout_ms,
                                replay_ledger,
                                dispatched_actions,
                                allow_private_origins=allow_private_origins,
                                approved=approved,
                                check_guards=_check_guard_errors,
                            )
                            action = repaired_action
                            break
                        except Exception as repair_exc:
                            _check_guard_errors()
                            repair_failed_event = {
                                "action_id": action.id,
                                "kind": action.kind,
                                "event_type": "recovery",
                                "status": "repair_failed",
                                "error": str(repair_exc),
                            }
                            events.append(repair_failed_event)
                            if on_event:
                                callback_result = on_event(repair_failed_event)
                                if isinstance(callback_result, Awaitable):
                                    await callback_result
                    if attempt + 1 == attempts:
                        reason = str(exc) or (
                            f"timed out after {timeout_ms} ms" if isinstance(exc, asyncio.TimeoutError) else type(exc).__name__
                        )
                        raise _ExecutionError(f"action {action.id} failed: {reason}") from exc
            done = {"action_id": action.id, "kind": action.kind, "status": "succeeded"}
            events.append(done)
            write = last_write()
            if write is not None:
                if action.id == write.id and confirms_write(action.postcondition):
                    post_write_condition_satisfied = True
                elif action.kind in {"wait", "assert"} and confirms_write(action.condition):
                    post_write_condition_satisfied = True
            if on_event:
                callback_result = on_event(done)
                if isinstance(callback_result, Awaitable):
                    await callback_result
            if evidence_dir and (action.evidence or workflow.evidence):
                await _capture_evidence(evidence_dir, action, page, events)
            if action.kind == "branch":
                target = action.then if await _condition(action.condition, page, variables) else action.otherwise
                index = positions[target]
            else:
                index += 1

        _check_guard_errors()
        postcondition_timeout_ms = min(_DEFAULT_TIMEOUT_MS, _MAX_TIMEOUT_MS)
        for condition in workflow.postconditions:
            await _wait_condition(condition, page, variables, postcondition_timeout_ms)
        if any(confirms_write(condition) for condition in workflow.postconditions):
            post_write_condition_satisfied = True

        write = last_write()
        if workflow.risk == "write" and write is not None and not post_write_condition_satisfied:
            if replay_ledger is not None:
                replay_ledger.record(write, succeeded=False, uncertain=True)
            alert = await _extract_visible_alert(page, workflow, variables)
            reason = "write dispatched but not confirmed"
            if alert:
                reason = f"{reason}; page alert: {alert}"
            events.append({"status": "uncertain", "error": reason})
            return ExecutionResult(
                "uncertain",
                {name: variables.get(name) for name in workflow.outputs if name in variables},
                events,
                reason,
            )

        return ExecutionResult("succeeded", {name: variables.get(name) for name in workflow.outputs}, events)
    except Exception as exc:
        write_may_have_happened = (
            approved and final_side_effect is not None and final_side_effect.id in dispatched_actions
        )
        if (unapproved_write_error or navigation_blocked_error) and not write_may_have_happened:
            message = unapproved_write_error or navigation_blocked_error or str(exc)
            events.append({"status": "failed", "error": message})
            return ExecutionResult("failed", {name: variables.get(name) for name in workflow.outputs if name in variables}, events, message)
        final_dispatched = final_side_effect is not None and final_side_effect.id in dispatched_actions
        if workflow.risk == "write" and final_dispatched:
            if replay_ledger is not None:
                replay_ledger.record(final_side_effect, succeeded=False, uncertain=True)
            alert = await _extract_visible_alert(page, workflow, variables)
            reason = f"write dispatched but not confirmed: {exc}"
            if alert:
                reason = f"{reason}; page alert: {alert}"
            events.append({"status": "uncertain", "error": reason})
            return ExecutionResult(
                "uncertain",
                {name: variables.get(name) for name in workflow.outputs if name in variables},
                events,
                reason,
            )
        events.append({"status": "failed", "error": str(exc)})
        return ExecutionResult("failed", {name: variables.get(name) for name in workflow.outputs if name in variables}, events, str(exc))
    finally:
        guard_active = False
        if response_listener_attached and hasattr(page, "remove_listener"):
            try:
                page.remove_listener("response", _on_response)
            except Exception:
                pass
        if not approved and hasattr(page, "evaluate"):
            try:
                await page.evaluate("() => { window.__wc_write_guard_cfg = {enabled: false, exceptions: []}; }")
            except Exception:
                pass
        await context.unroute("**/*", route_handler)


async def _dispatch_action(
    action: Action,
    page: Any,
    variables: dict[str, Any],
    origins: set[str],
    timeout_ms: int,
    replay_ledger: Any | None,
    dispatched_actions: set[str] | None = None,
    *,
    allow_private_origins: bool,
    approved: bool,
    check_guards: Callable[[], None],
) -> None:
    """Execute an action, enforce postcondition and origin allowlist, and update ledger."""
    await asyncio.wait_for(
        _run_action(
            action,
            page,
            variables,
            origins,
            timeout_ms,
            dispatched_actions,
            allow_private_origins=allow_private_origins,
        ),
        timeout_ms / 1000,
    )
    if not approved and action.kind in {"navigate", "click", "fill", "select"}:
        # Allow browser route/binding/WebSocket callbacks queued by the UI event to fire.
        await asyncio.sleep(0.05)
    check_guards()
    if action.postcondition:
        await _wait_condition(action.postcondition, page, variables, timeout_ms)
        check_guards()
    if page.url != "about:blank":
        await _check_destination_allowed(
            page.url,
            origins,
            allow_private_origins=allow_private_origins,
            label="page",
        )
    if replay_ledger is not None:
        replay_ledger.record(action, succeeded=True)


async def _run_action(
    action: Action,
    page: Any,
    variables: dict[str, Any],
    origins: set[str],
    timeout_ms: int,
    dispatched_actions: set[str] | None = None,
    *,
    allow_private_origins: bool,
) -> None:
    if action.kind == "navigate":
        url = str(_resolve(action.url, variables))
        await _check_destination_allowed(url, origins, allow_private_origins=allow_private_origins, label="navigation")
        if dispatched_actions is not None:
            dispatched_actions.add(action.id)
        response = await page.goto(url, timeout=timeout_ms)
        req = getattr(response, "request", None) if response is not None else None
        while req is not None:
            req_url = getattr(req, "url", "")
            if req_url and req_url != "about:blank":
                await _check_destination_allowed(
                    req_url,
                    origins,
                    allow_private_origins=allow_private_origins,
                    label="navigation redirect",
                )
            req = getattr(req, "redirected_from", None)
        if getattr(page, "url", "about:blank") != "about:blank":
            await _check_destination_allowed(
                page.url,
                origins,
                allow_private_origins=allow_private_origins,
                label="navigation redirect",
            )
        return
    if action.kind == "assign":
        variables[action.output] = _resolve(action.value, variables)
        return
    if action.kind == "branch":
        return
    if action.kind in {"click", "fill", "select", "read_text", "extract"}:
        locator = await _wait_for_selector(
            page, action.selectors or [], variables,
            actionable=action.kind in {"click", "fill", "select"}, timeout_ms=timeout_ms,
        )
        if action.kind == "click":
            if dispatched_actions is not None:
                dispatched_actions.add(action.id)
            await locator.click(timeout=timeout_ms)
        elif action.kind == "fill":
            if dispatched_actions is not None:
                dispatched_actions.add(action.id)
            await locator.fill(str(_resolve(action.value, variables)), timeout=timeout_ms)
        elif action.kind == "select":
            if dispatched_actions is not None:
                dispatched_actions.add(action.id)
            await locator.select_option(str(_resolve(action.value, variables)), timeout=timeout_ms)
        elif action.kind == "read_text":
            variables[action.output] = (await locator.inner_text()).strip()
        else:
            if len(action.selectors or []) == 1:
                variables[action.output] = {"text": (await locator.inner_text()).strip()}
            else:
                values: dict[str, str] = {}
                for selector in action.selectors or []:
                    item = await _resolve_selector(page, [selector], variables, actionable=False)
                    values[selector.value] = (await item.inner_text()).strip()
                variables[action.output] = values
        return
    if action.kind == "wait":
        await _wait_condition(action.condition, page, variables, timeout_ms)
        return
    if action.kind == "assert":
        await _wait_condition(action.condition, page, variables, int(timeout_ms * 0.9))
        return
    raise _ExecutionError(f"unsupported action: {action.kind}")


async def _capture_evidence(directory: Path, action: Action, page: Any, events: list[dict[str, Any]]) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    safe_id = re.sub(r"[^A-Za-z0-9_.-]", "_", action.id)
    await page.screenshot(path=str(directory / f"{safe_id}.png"), full_page=False)
    (directory / f"{safe_id}.json").write_text(json.dumps(events[-2:], ensure_ascii=False), encoding="utf-8")
