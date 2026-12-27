from __future__ import annotations

import asyncio
import json

import pytest

from workflowcapture.recovery import (
    RecoveryRuntime,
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


def test_replay_refuses_ambiguous_write_until_verified():
    save = workflow().actions[1]
    ledger = ReplayLedger()
    ledger.record(save, succeeded=False, uncertain=True)
    assert not ledger.should_dispatch(save)
    assert replay_plan(workflow(), ledger) == ["fill"]
    ledger.verify(save, applied=False)
    assert ledger.should_dispatch(save)


def test_replay_excludes_successful_write_but_allows_safe_read():
    save = workflow().actions[1]
    read = Action.model_validate({
        "id": "status", "kind": "read_text",
        "selectors": [{"kind": "label", "value": "Status"}], "output": "status",
    })
    replay_workflow = workflow().model_copy(update={"actions": [save, read]})
    ledger = ReplayLedger()
    ledger.record(save, succeeded=True)
    assert replay_plan(replay_workflow, ledger) == ["status"]


def test_replay_keeps_failed_write_blocked_until_verification():
    save = Action.model_validate({
        "id": "save", "kind": "click", "selectors": [{"kind": "text", "value": "Save"}], "side_effect": True,
    })
    ledger = ReplayLedger()
    ledger.record(save, succeeded=False)
    assert not ledger.should_dispatch(save)
    ledger.verify(save, applied=False)
    assert ledger.should_dispatch(save)
    ledger.record(save, succeeded=True)
    assert not ledger.should_dispatch(save)


def test_openai_provider_uses_strict_structured_output_schema(monkeypatch):
    from workflowcapture import recovery

    captured = {}

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self):
            return b'{"choices":[{"message":{"content":"{}"}}]}'

    def fake_urlopen(request, timeout):
        captured["body"] = json.loads(request.data)
        return Response()

    monkeypatch.setattr(recovery, "urlopen", fake_urlopen)
    asyncio.run(recovery.OpenAIRepairProvider(api_key="test-key").propose("prompt"))
    schema = captured["body"]["response_format"]["json_schema"]["schema"]
    selector = schema["$defs"]["Selector"]
    assert selector["required"] == ["kind", "value", "role"]
    assert selector["additionalProperties"] is False
    assert "default" not in selector["properties"]["role"]
    assert "title" not in selector["properties"]["role"]
    assert schema["additionalProperties"] is False




def test_runtime_uses_project_scoped_persisted_evidence():
    class Retrieval:
        def retrieve(self, project, query, *, limit, origin=None):
            assert project == "tenant-a"
            assert origin == "http://127.0.0.1:18681"
            return {"evidence": [{"key": "revision:fill", "project": project, "depth": 1,
                "seed_keys": ["revision:fill"], "references": ["event-7"],
                "selectors": [{"kind": "label", "value": "Company name", "role": None}]}]}

    class Provider:
        async def propose(self, prompt):
            assert '"project": "tenant-a"' in prompt
            return {"action_id": "fill", "selectors": [{"kind": "label", "value": "Company name"}],
                    "rationale": "Selector is present in persisted tenant evidence.",
                    "evidence_refs": ["revision:fill"]}

    proposal, evidence = __import__("asyncio").run(RecoveryRuntime(
        project="tenant-a", retrieval=Retrieval(), provider=Provider(),
    ).propose(workflow(), workflow().actions[0], "selector failure", origin="http://127.0.0.1:18681"))
    assert proposal.action_id == "fill"
    assert evidence[0]["depth"] == 1


def test_runtime_rejects_cross_project_graph_evidence():
    class Retrieval:
        def retrieve(self, project, query, *, limit, origin=None):
            return {"evidence": [{"key": "foreign", "project": "tenant-b", "selectors": []}]}

    class Provider:
        async def propose(self, prompt):
            raise AssertionError("provider must not receive foreign evidence")

    with pytest.raises(ValueError, match="project scope"):
        __import__("asyncio").run(RecoveryRuntime(
            project="tenant-a", retrieval=Retrieval(), provider=Provider(),
        ).propose(workflow(), workflow().actions[0], "selector failure"))


def test_openai_provider_constrains_allowed_refs_and_selectors_by_enum(monkeypatch):
    from workflowcapture import recovery

    captured = {}

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self):
            return b'{"choices":[{"message":{"content":"{}"}}]}'

    def fake_urlopen(request, timeout):
        captured["body"] = json.loads(request.data)
        return Response()

    monkeypatch.setattr(recovery, "urlopen", fake_urlopen)
    prompt = json.dumps({
        "action_id": "fill",
        "allowed_evidence": [
            {
                "evidence_ref": "rev1:fill",
                "action": "fill",
                "selectors": [{"kind": "label", "value": "Company name", "role": None}],
            },
            {
                "evidence_ref": "rev1:save",
                "action": "save",
                "selectors": [{"kind": "role", "value": "Save", "role": "button"}],
            },
        ],
    })
    asyncio.run(recovery.OpenAIRepairProvider(api_key="test-key").propose(prompt))
    schema = captured["body"]["response_format"]["json_schema"]["schema"]
    assert schema["additionalProperties"] is False
    assert schema["properties"]["action_id"] == {"type": "string", "enum": ["fill"]}
    assert schema["properties"]["evidence_refs"]["items"] == {
        "type": "string",
        "enum": ["rev1:fill", "rev1:save"],
    }
    selector_items = schema["properties"]["selectors"]["items"]["anyOf"]
    assert selector_items == [
        {
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": ["label"]},
                "value": {"type": "string", "enum": ["Company name"]},
                "role": {"type": "null"},
            },
            "required": ["kind", "value", "role"],
            "additionalProperties": False,
        },
        {
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": ["role"]},
                "value": {"type": "string", "enum": ["Save"]},
                "role": {"type": "string", "enum": ["button"]},
            },
            "required": ["kind", "value", "role"],
            "additionalProperties": False,
        },
    ]


def test_runtime_supplies_explicit_allowed_evidence_and_refuses_empty_selectors():
    seen_prompts = []

    class Retrieval:
        def retrieve(self, project, query, *, limit, origin=None):
            return {
                "evidence": [
                    {"key": "rev1:nav", "project": project, "action": "nav", "selectors": []},
                    {
                        "key": "rev1:fill",
                        "project": project,
                        "action": "fill",
                        "selectors": [{"kind": "label", "value": "Company name", "role": None}],
                    },
                ]
            }

    class Provider:
        async def propose(self, prompt):
            seen_prompts.append(json.loads(prompt))
            return {
                "action_id": "fill",
                "selectors": [{"kind": "label", "value": "Company name"}],
                "rationale": "Uses paired allowed evidence.",
                "evidence_refs": ["rev1:fill"],
            }

    proposal, _ = asyncio.run(RecoveryRuntime(
        project="tenant-a", retrieval=Retrieval(), provider=Provider(),
    ).propose(workflow(), workflow().actions[0], "selector failure"))
    assert proposal.evidence_refs == ["rev1:fill"]
    assert seen_prompts[0]["allowed_evidence"] == [{
        "evidence_ref": "rev1:fill",
        "action": "fill",
        "selectors": [{"kind": "label", "value": "Company name", "role": None}],
    }]

    class EmptySelectorRetrieval:
        def retrieve(self, project, query, *, limit, origin=None):
            return {"evidence": [{"key": "rev1:nav", "project": project, "selectors": []}]}

    class FailingProvider:
        async def propose(self, prompt):
            raise AssertionError("provider must not be called when evidence has no selectors")

    with pytest.raises(ValueError, match="persisted selector evidence"):
        asyncio.run(RecoveryRuntime(
            project="tenant-a", retrieval=EmptySelectorRetrieval(), provider=FailingProvider(),
        ).propose(workflow(), workflow().actions[0], "selector failure"))


def test_validate_repair_negative_cases_for_refs_selectors_and_projects():
    scoped_evidence = [
        {
            "key": "rev1:fill",
            "project": "tenant-a",
            "selectors": [{"kind": "label", "value": "Company name", "role": None}],
        },
        {
            "key": "rev1:other",
            "project": "tenant-a",
            "selectors": [{"kind": "css", "value": "#other", "role": None}],
        },
        {
            "key": "rev1:nav",
            "project": "tenant-a",
            "selectors": [],
        },
    ]

    # Invented ref
    invented_ref = RepairProposal.model_validate({
        "action_id": "fill",
        "selectors": [{"kind": "label", "value": "Company name"}],
        "rationale": "invented ref",
        "evidence_refs": ["rev1:invented"],
    })
    with pytest.raises(ValueError, match="not grounded"):
        validate_repair(workflow(), invented_ref, scoped_evidence, failure_action_id="fill", project="tenant-a")

    # Ref without selectors
    empty_selector_ref = RepairProposal.model_validate({
        "action_id": "fill",
        "selectors": [{"kind": "label", "value": "Company name"}],
        "rationale": "empty selector ref",
        "evidence_refs": ["rev1:nav"],
    })
    with pytest.raises(ValueError, match="not grounded"):
        validate_repair(workflow(), empty_selector_ref, scoped_evidence, failure_action_id="fill", project="tenant-a")

    # Invented selector
    invented_selector = RepairProposal.model_validate({
        "action_id": "fill",
        "selectors": [{"kind": "css", "value": "#invented"}],
        "rationale": "invented selector",
        "evidence_refs": ["rev1:fill"],
    })
    with pytest.raises(ValueError, match="present in cited evidence"):
        validate_repair(workflow(), invented_selector, scoped_evidence, failure_action_id="fill", project="tenant-a")

    # Selector from another uncited evidence item
    mismatched_selector = RepairProposal.model_validate({
        "action_id": "fill",
        "selectors": [{"kind": "css", "value": "#other"}],
        "rationale": "uncited item selector",
        "evidence_refs": ["rev1:fill"],
    })
    with pytest.raises(ValueError, match="present in cited evidence"):
        validate_repair(workflow(), mismatched_selector, scoped_evidence, failure_action_id="fill", project="tenant-a")

    # Cross-project evidence rejected by explicit project check and mixed-project check
    valid_proposal = RepairProposal.model_validate({
        "action_id": "fill",
        "selectors": [{"kind": "label", "value": "Company name"}],
        "rationale": "grounded",
        "evidence_refs": ["rev1:fill"],
    })
    with pytest.raises(ValueError, match="project scope"):
        validate_repair(workflow(), valid_proposal, scoped_evidence, failure_action_id="fill", project="tenant-b")

    mixed_evidence = [
        scoped_evidence[0],
        {
            "key": "rev2:other",
            "project": "tenant-b",
            "selectors": [{"kind": "css", "value": "#other", "role": None}],
        },
    ]
    with pytest.raises(ValueError, match="multiple projects"):
        validate_repair(workflow(), valid_proposal, mixed_evidence, failure_action_id="fill")
