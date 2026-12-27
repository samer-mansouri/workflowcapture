"""Generic asynchronous Playwright workflow executor."""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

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
_REFERENCE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
_SENSITIVE_ASSIGN_RE = re.compile(
    rf"({SENSITIVE_KEY_PATTERN})\s*[:=]\s*\S+",
    re.IGNORECASE,
)
_ALERT_SELECTOR = (
    '[role="alert"], [role="alertdialog"], [aria-live="assertive"], '
    ".alert-danger, .alert-error, .alert"
)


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
        parts = urlsplit(url)
        if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username or parts.password:
            return ""
        host = parts.hostname.lower()
        port = parts.port
        if ":" in host:
            host = f"[{host}]"
        if port and not ((parts.scheme == "http" and port == 80) or (parts.scheme == "https" and port == 443)):
            host = f"{host}:{port}"
        return f"{parts.scheme}://{host}"
    except ValueError:
        return ""


def _allowed_origins(values: set[str]) -> set[str]:
    result = set()
    for value in values:
        parts = urlsplit(value)
        origin = _origin(value)
        if not origin or parts.path not in ("", "/") or parts.query or parts.fragment:
            raise ValueError("allowed entries must be exact HTTP origins")
        result.add(origin)
    if not result:
        raise ValueError("at least one HTTP origin is required")
    return result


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
    if condition.kind == "visible":
        return await locator.is_visible()
    return (await locator.inner_text()).strip() == str(value)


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
    """Identify conditions that hold before the final write, which therefore cannot confirm it."""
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
        origins = _allowed_origins(allowed_origins)
        for condition in workflow.preconditions:
            if not await _condition(condition, page, variables):
                raise _ExecutionError("precondition failed")
    except Exception as exc:
        return ExecutionResult("failed", {}, events, str(exc))

    async def route_handler(route: Any) -> None:
        if _origin(route.request.url) in origins:
            await route.continue_()
        else:
            await route.abort()

    context = page.context
    await context.route("**/*", route_handler)
    side_effect_actions = [action for action in workflow.actions if action.side_effect]
    final_side_effect = side_effect_actions[-1] if side_effect_actions else None
    dispatched_actions: set[str] = set()
    post_write_condition_satisfied = False
    # Conditions that cannot prove the write because they were already true when it was dispatched.
    # After a resumed write the earlier page state is unknown, so only URL evidence counts.
    held_before_write: set[int] | None = None

    def confirms_write(condition: Condition | None) -> bool:
        if condition is None:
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
                    if final_side_effect is not None and action.id == final_side_effect.id and confirms_write(action.postcondition):
                        post_write_condition_satisfied = True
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

            if final_side_effect is not None and action.id == final_side_effect.id:
                held_before_write = await _already_true(workflow, action, page, variables)

            attempts = 1 + (action.retries if action.kind in _SAFE_RETRIES and not action.side_effect else 0)
            for attempt in range(attempts):
                try:
                    event = {"action_id": action.id, "kind": action.kind, "status": "started", "attempt": attempt + 1}
                    events.append(event)
                    await _dispatch_action(action, page, variables, origins, timeout_ms, replay_ledger, dispatched_actions)
                    break
                except Exception as exc:
                    if replay_ledger is not None and action.side_effect:
                        replay_ledger.record(action, succeeded=False, uncertain=True)
                    if recovery_runtime is not None and not action.side_effect and action.kind in {"click", "fill", "select", "read_text", "extract"}:
                        try:
                            proposal, graph_evidence = await recovery_runtime.propose(workflow, action, str(exc), origin=_origin(page.url))
                            repaired_action = action.model_copy(update={"selectors": proposal.selectors})
                            events.append({"action_id": action.id, "kind": action.kind, "status": "repaired", "evidence_refs": proposal.evidence_refs, "graph_evidence": graph_evidence})
                            await _dispatch_action(repaired_action, page, variables, origins, timeout_ms, replay_ledger, dispatched_actions)
                            action = repaired_action
                            break
                        except Exception as repair_exc:
                            events.append({"action_id": action.id, "status": "repair_failed", "error": str(repair_exc)})
                    if attempt + 1 == attempts:
                        raise _ExecutionError(f"action {action.id} failed: {exc}") from exc
            done = {"action_id": action.id, "kind": action.kind, "status": "succeeded"}
            events.append(done)
            if final_side_effect is not None and final_side_effect.id in dispatched_actions:
                if action.id == final_side_effect.id and confirms_write(action.postcondition):
                    post_write_condition_satisfied = True
                elif action.kind in {"wait", "assert"} and action.id != final_side_effect.id and confirms_write(action.condition):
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

        postcondition_timeout_ms = min(_DEFAULT_TIMEOUT_MS, _MAX_TIMEOUT_MS)
        for condition in workflow.postconditions:
            await _wait_condition(condition, page, variables, postcondition_timeout_ms)
        if any(confirms_write(condition) for condition in workflow.postconditions):
            post_write_condition_satisfied = True

        final_dispatched = final_side_effect is not None and final_side_effect.id in dispatched_actions
        if workflow.risk == "write" and final_dispatched and not post_write_condition_satisfied:
            if replay_ledger is not None:
                replay_ledger.record(final_side_effect, succeeded=False, uncertain=True)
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
        await context.unroute("**/*", route_handler)


async def _dispatch_action(
    action: Action,
    page: Any,
    variables: dict[str, Any],
    origins: set[str],
    timeout_ms: int,
    replay_ledger: Any | None,
    dispatched_actions: set[str] | None = None,
) -> None:
    """Execute an action, enforce postcondition and origin allowlist, and update ledger."""
    await asyncio.wait_for(_run_action(action, page, variables, origins, timeout_ms, dispatched_actions), timeout_ms / 1000)
    if action.postcondition:
        await _wait_condition(action.postcondition, page, variables, timeout_ms)
    if _origin(page.url) not in origins and page.url != "about:blank":
        raise _ExecutionError("page origin is outside the allowlist")
    if replay_ledger is not None:
        replay_ledger.record(action, succeeded=True)


async def _run_action(
    action: Action,
    page: Any,
    variables: dict[str, Any],
    origins: set[str],
    timeout_ms: int,
    dispatched_actions: set[str] | None = None,
) -> None:
    if action.kind == "navigate":
        url = str(_resolve(action.url, variables))
        if _origin(url) not in origins:
            raise _ExecutionError("navigation origin is not allowed")
        if dispatched_actions is not None:
            dispatched_actions.add(action.id)
        await page.goto(url, timeout=timeout_ms)
        if _origin(page.url) not in origins:
            raise _ExecutionError("navigation redirected to a disallowed origin")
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
