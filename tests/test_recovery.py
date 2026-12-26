from __future__ import annotations

import pytest

from workflowcapture.recovery import (
    RepairProposal,
    ReplayLedger,
    capture_failure,
    replay_plan,
    validate_repair,
)
from workflowcapture.schema import Action, Workflow


def workflow() -> Workflow:
    return Workflow.model_validate({
        "version": "1", "id": "recover", "name": "recover", "objective": "update a record",
        "risk": "write", "review_required": True,
        "actions": [
            {"id": "fill", "kind": "fill", "selectors": [{"kind": "label", "value": "Old label"}], "value": "Ada"},
            {"id": "save", "kind": "click", "selectors": [{"kind": "role", "role": "button", "value": "Save"}], "side_effect": True},
        ],
    })


def evidence():
    return [{"key": "revision:fill", "selectors": [
        {"kind": "label", "value": "New label", "role": None},
        {"kind": "label", "value": "New label", "role": None},
    ]}]


def test_repair_requires_grounded_unique_selector_and_failed_action():
    proposal = RepairProposal.model_validate({
        "action_id": "fill", "selectors": [{"kind": "label", "value": "New label"}],
        "rationale": "The persisted workflow graph observed this label.", "evidence_refs": ["revision:fill"],
    })
    assert validate_repair(workflow(), proposal, evidence(), failure_action_id="fill") == proposal
    with pytest.raises(ValueError, match="failed action"):
        validate_repair(workflow(), proposal, evidence(), failure_action_id="save")
    duplicate = proposal.model_copy(update={"selectors": [*proposal.selectors, *proposal.selectors]})
    with pytest.raises(ValueError, match="unique"):
        validate_repair(workflow(), duplicate, evidence(), failure_action_id="fill")


def test_repair_rejects_ungrounded_or_free_form_proposals():
    proposal = RepairProposal.model_validate({
        "action_id": "fill", "selectors": [{"kind": "css", "value": "#guessed"}],
        "rationale": "guess", "evidence_refs": ["revision:fill"],
    })
    with pytest.raises(ValueError, match="present in cited evidence"):
        validate_repair(workflow(), proposal, evidence(), failure_action_id="fill")
    with pytest.raises(ValueError):
        RepairProposal.model_validate({
            "action_id": "fill", "code": "page.locator('#x')", "selectors": [],
            "rationale": "unsupported", "evidence_refs": [],
        })


def test_failure_capture_and_safe_replay_prevent_duplicate_write():
    class Result:
        status = "failed"
        error = "action save failed: connection dropped after click"
        events = [
            {"action_id": "fill", "status": "succeeded"},
            {"action_id": "save", "status": "failed", "error": error},
        ]

    failure = capture_failure(Result())
    assert failure.action_id == "save"
    assert failure.error == Result.error
    ledger = ReplayLedger()
    ledger.record(workflow().actions[0], succeeded=True)
    ledger.record(workflow().actions[1], succeeded=True)
    plan = replay_plan(workflow(), ledger)
    assert plan == ["fill"]
    assert "save" not in plan
    assert ledger.dispatches == ["fill", "save"]
    ledger.assert_safe()


def test_replay_allows_failed_write_once_and_does_not_mark_it_completed():
    save = Action.model_validate({
        "id": "save", "kind": "click", "selectors": [{"kind": "text", "value": "Save"}], "side_effect": True,
    })
    ledger = ReplayLedger()
    ledger.record(save, succeeded=False)
    assert ledger.should_dispatch(save)
    ledger.record(save, succeeded=True)
    assert not ledger.should_dispatch(save)


def test_openai_provider_uses_strict_structured_output_schema():
    from workflowcapture.recovery import _proposal_schema

    schema = _proposal_schema()
    assert schema["additionalProperties"] is False
    assert "selectors" in schema["required"]
    assert "code" not in schema["properties"]



def test_repair_validation_does_not_require_dispatch_or_browser():
    proposal = RepairProposal.model_validate({
        "action_id": "fill", "selectors": [{"kind": "label", "value": "New label"}],
        "rationale": "Persisted observation", "evidence_refs": ["revision:fill"],
    })
    assert validate_repair(workflow(), proposal, evidence(), failure_action_id="fill").action_id == "fill"
