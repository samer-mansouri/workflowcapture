"""Evidence grounded selector repair and safe workflow replay helpers."""

from __future__ import annotations

import asyncio
import json
import os
from dataclasses import dataclass, field
from typing import Any, Mapping, Protocol
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from pydantic import BaseModel, ConfigDict, Field

from ..schema import Action, Selector, Workflow


class RepairProposal(BaseModel):
    """A bounded selector replacement returned by a reviewed model."""

    model_config = ConfigDict(extra="forbid")

    action_id: str = Field(min_length=1, max_length=128)
    selectors: list[Selector] = Field(min_length=1, max_length=10)
    rationale: str = Field(min_length=1, max_length=2000)
    evidence_refs: list[str] = Field(min_length=1, max_length=20)


class RepairProvider(Protocol):
    async def propose(self, prompt: str) -> Any: ...


class EvidenceRetrieval(Protocol):
    def retrieve(self, project: str, query: str, *, limit: int = 5, origin: str | None = None) -> Mapping[str, Any]: ...


class RecoveryRuntime:
    """Runtime repair coordinator backed by project-scoped persisted evidence."""

    def __init__(self, *, project: str, retrieval: EvidenceRetrieval, provider: RepairProvider, limit: int = 5):
        if not project or len(project) > 128:
            raise ValueError("recovery project must be a nonempty identifier of at most 128 characters")
        if not 1 <= limit <= 10:
            raise ValueError("recovery evidence limit must be between 1 and 10")
        self.project = project
        self.retrieval = retrieval
        self.provider = provider
        self.limit = limit

    async def propose(self, workflow: Workflow, action: Action, error: str, *, origin: str | None = None) -> tuple[RepairProposal, list[dict[str, Any]]]:
        query = f"{workflow.objective} {action.id} {action.kind} {error[:1000]}"
        result = self.retrieval.retrieve(self.project, query, limit=self.limit, origin=origin)
        raw_evidence = result.get("evidence") if isinstance(result, Mapping) else None
        if not isinstance(raw_evidence, list):
            raise ValueError("recovery retrieval returned no persisted graph evidence")
        evidence = [dict(item) for item in raw_evidence if isinstance(item, Mapping)]
        if not evidence or any(item.get("project") != self.project for item in evidence):
            raise ValueError("recovery evidence is outside the project scope")
        prompt = json.dumps({
            "workflow_id": workflow.id, "project": self.project, "action_id": action.id,
            "action_kind": action.kind, "failure": error[:2000], "evidence": evidence,
        }, ensure_ascii=False, sort_keys=True)
        raw = await self.provider.propose(prompt)
        proposal = raw if isinstance(raw, RepairProposal) else RepairProposal.model_validate(raw)
        return validate_repair(workflow, proposal, evidence, failure_action_id=action.id), evidence


class OpenAIRepairProvider:
    """Use OpenAI structured outputs for selector repair proposals."""

    def __init__(
        self,
        *,
        base_url: str = "https://api.openai.com/v1",
        api_key: str | None = None,
        model: str = "gpt-4o-mini",
        timeout: float = 60.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key if api_key is not None else os.environ.get("OPENAI_API_KEY", "")
        self.model = model
        self.timeout = timeout

    async def propose(self, prompt: str) -> Any:
        if not self.api_key:
            raise ValueError("an OpenAI API key is required for selector repair")
        body = json.dumps({
            "model": self.model,
            "temperature": 0,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "selector_repair", "strict": True, "schema": _proposal_schema()},
            },
            "messages": [
                {"role": "system", "content": (
                    "Return a selector repair proposal only. Use selectors and evidence supplied in the prompt. "
                    "Never return code, CSS generated from guesses, or an unsupported selector."
                )},
                {"role": "user", "content": prompt},
            ],
        }).encode()
        request = Request(
            f"{self.base_url}/chat/completions", data=body,
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.api_key}"},
            method="POST",
        )

        def call() -> Any:
            try:
                with urlopen(request, timeout=self.timeout) as response:
                    return json.loads(response.read().decode("utf-8"))
            except (HTTPError, URLError) as exc:
                raise RuntimeError(f"repair provider request failed: {exc}") from exc

        response = await asyncio.to_thread(call)
        try:
            content = response["choices"][0]["message"]["content"]
            return json.loads(content) if isinstance(content, str) else content
        except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
            raise ValueError("repair provider returned invalid structured output") from exc


def _proposal_schema() -> dict[str, Any]:
    """Return the strict subset of the proposal schema accepted by OpenAI."""
    schema = RepairProposal.model_json_schema()

    def sanitize(node: Any) -> Any:
        if isinstance(node, list):
            return [sanitize(item) for item in node]
        if not isinstance(node, dict):
            return node
        result = {
            key: sanitize(value)
            for key, value in node.items()
            if key not in {"default", "title", "description", "minLength", "maxLength", "minItems", "maxItems"}
        }
        if result.get("type") == "object":
            properties = result.get("properties", {})
            result["properties"] = properties
            result["required"] = list(properties)
            result["additionalProperties"] = False
        return result

    return sanitize(schema)


def _selector_key(selector: Selector) -> tuple[str, str | None, str]:
    return selector.kind, selector.role, selector.value


def _evidence_selectors(evidence: list[Mapping[str, Any]]) -> dict[tuple[str, str | None, str], set[str]]:
    found: dict[tuple[str, str | None, str], set[str]] = {}
    for item in evidence:
        reference = item.get("key")
        if not isinstance(reference, str) or not reference:
            continue
        for raw in item.get("selectors", []):
            if not isinstance(raw, Mapping):
                continue
            try:
                selector = Selector.model_validate({
                    "kind": raw.get("kind"), "value": raw.get("value"), "role": raw.get("role"),
                })
            except Exception:
                continue
            found.setdefault(_selector_key(selector), set()).add(reference)
    return found


def validate_repair(
    workflow: Workflow,
    proposal: RepairProposal,
    evidence: list[Mapping[str, Any]],
    *,
    failure_action_id: str,
) -> RepairProposal:
    """Validate a proposal statically, without opening a page or dispatching an action."""
    actions = {action.id: action for action in workflow.actions}
    action = actions.get(proposal.action_id)
    if action is None or proposal.action_id != failure_action_id:
        raise ValueError("repair must target the failed action")
    if action.kind not in {"click", "fill", "select", "read_text", "extract"}:
        raise ValueError("only selector based actions can be repaired")
    if len({_selector_key(selector) for selector in proposal.selectors}) != len(proposal.selectors):
        raise ValueError("repair selectors must be unique")
    grounded = _evidence_selectors(evidence)
    if not grounded:
        raise ValueError("repair requires persisted selector evidence")
    refs = set(proposal.evidence_refs)
    if not refs or not refs.issubset({ref for values in grounded.values() for ref in values}):
        raise ValueError("repair evidence references are not grounded")
    for selector in proposal.selectors:
        if not (grounded.get(_selector_key(selector), set()) & refs):
            raise ValueError("every repair selector must be present in cited evidence")
    return proposal


@dataclass(frozen=True)
class RecoveryFailure:
    action_id: str | None
    error: str
    events: list[dict[str, Any]]


def capture_failure(result: Any) -> RecoveryFailure:
    """Capture the executor's concrete failure and event history for review."""
    events = [dict(event) for event in getattr(result, "events", []) if isinstance(event, Mapping)]
    failure = next((event for event in reversed(events) if event.get("status") == "failed"), {})
    action_id = failure.get("action_id")
    error = getattr(result, "error", None) or failure.get("error")
    if not isinstance(error, str) or not error:
        error = "workflow execution failed"
    return RecoveryFailure(action_id if isinstance(action_id, str) else None, error, events)


@dataclass
class ReplayLedger:
    """Track replay safety for actions whose dispatch outcome is known."""

    completed_writes: set[str] = field(default_factory=set)
    unresolved_writes: set[str] = field(default_factory=set)
    dispatches: list[str] = field(default_factory=list)

    def should_dispatch(self, action: Action) -> bool:
        if action.side_effect and (
            action.id in self.completed_writes or action.id in self.unresolved_writes
        ):
            return False
        return True

    def record(self, action: Action, *, succeeded: bool, uncertain: bool = False) -> None:
        """Record an attempted dispatch; unresolved writes require verification.

        ``uncertain`` documents an outcome such as a connection loss after the
        request may have reached the target. Both failed and uncertain writes
        are held out of replay until :meth:`verify` establishes their result.
        """
        if action.side_effect and (not succeeded or uncertain):
            self.unresolved_writes.add(action.id)
            return
        self.dispatches.append(action.id)
        if action.side_effect:
            self.completed_writes.discard(action.id)
            self.completed_writes.add(action.id)

    def verify(self, action: Action, *, applied: bool) -> None:
        """Resolve an uncertain or failed side-effect dispatch independently."""
        if not action.side_effect:
            return
        self.unresolved_writes.discard(action.id)
        if applied:
            self.completed_writes.add(action.id)
        else:
            self.completed_writes.discard(action.id)

    def assert_safe(self) -> None:
        writes = [item for item in self.dispatches if item in self.completed_writes]
        if len(writes) != len(set(writes)):
            raise ValueError("replay ledger detected a duplicate write dispatch")


def replay_plan(workflow: Workflow, ledger: ReplayLedger) -> list[str]:
    """Return actions eligible for replay after a failure.

    Completed, failed, and uncertain side effects are excluded. An unresolved
    side effect becomes eligible only after ``ledger.verify(..., applied=False)``.
    """
    plan = [action.id for action in workflow.actions if ledger.should_dispatch(action)]
    ledger.assert_safe()
    return plan


__all__ = [
    "OpenAIRepairProvider", "RepairProposal", "RecoveryRuntime", "ReplayLedger", "RecoveryFailure",
    "capture_failure", "replay_plan", "validate_repair",
]
