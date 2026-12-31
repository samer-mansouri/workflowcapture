from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from benchmarks.cross_app import harness
from benchmarks.cross_app.harness import (
    SPECS,
    WORKFLOW_IDS,
    compare_snapshots,
    demo_values,
    execution_parameter_sets,
    invalid_input_for,
    map_parameters,
    normalize_expected,
    read_env,
    record_key,
    rejected_input_for,
    summarize_results,
    validate_loopback_origin,
)
from workflowcapture.executor import ExecutionResult
from workflowcapture.schema import Workflow


def test_workflow_matrix_covers_both_apps_reads_and_writes():
    assert len(WORKFLOW_IDS) == 8
    for app in ("dolibarr", "espocrm"):
        app_specs = [SPECS[wf_id] for wf_id in WORKFLOW_IDS if SPECS[wf_id].app == app]
        assert len(app_specs) >= 3
        assert sum(1 for spec in app_specs if spec.risk == "read") >= 1
        assert sum(1 for spec in app_specs if spec.risk == "write") >= 2


def test_parameter_sets_are_five_distinct_and_disjoint_from_demo():
    for wf_id in WORKFLOW_IDS:
        demo = demo_values(wf_id, "CA99")
        sets = execution_parameter_sets(wf_id, "CA99")
        assert len(sets) == 5
        serialized = [json.dumps(item, sort_keys=True) for item in sets]
        assert len(set(serialized)) == 5
        assert json.dumps(demo, sort_keys=True) not in serialized


def test_read_env_and_loopback_validation(tmp_path: Path):
    env_file = tmp_path / "app.env"
    env_file.write_text("# comment\nKEY_A = val1 \n\nKEY_B=val=2\n", encoding="utf-8")
    assert read_env(env_file) == {"KEY_A": "val1", "KEY_B": "val=2"}
    assert validate_loopback_origin("http://127.0.0.1:18681/") == "http://127.0.0.1:18681"
    with pytest.raises(ValueError):
        validate_loopback_origin("https://example.test")
    with pytest.raises(ValueError):
        validate_loopback_origin("http://127.0.0.1:18681/path")


def test_compare_snapshots_verifies_target_and_unrelated_invariance():
    # Create workflow: target added, preexisting unchanged
    create_diff = compare_snapshots(
        "dolibarr_create_customer",
        before={"Existing": {"name": "Existing", "email": "a@example.test"}},
        after={
            "Existing": {"name": "Existing", "email": "a@example.test"},
            "New Co": {"name": "New Co", "email": "new@example.test"},
        },
        target_key="New Co",
        expected={"name": "New Co", "email": "new@example.test"},
    )
    assert create_diff["changed"] is True
    assert create_diff["matches_expected"] is True
    assert create_diff["unrelated_records_unchanged"] is True

    # Detect unrelated record mutation
    dirty_diff = compare_snapshots(
        "espocrm_update_account",
        before={"A": {"name": "A", "description": "old"}, "B": {"name": "B", "description": "b0"}},
        after={"A": {"name": "A", "description": "new"}, "B": {"name": "B", "description": "tampered"}},
        target_key="A",
        expected={"name": "A", "description": "new"},
    )
    assert dirty_diff["matches_expected"] is True
    assert dirty_diff["unrelated_records_unchanged"] is False
    assert dirty_diff["unrelated_diffs"] == ["B"]

    # Read workflow: all records unchanged
    read_diff = compare_snapshots(
        "espocrm_lookup_account",
        before={"A": {"name": "A", "description": "old"}},
        after={"A": {"name": "A", "description": "old"}},
        target_key="A",
        expected={"name": "A"},
    )
    assert read_diff["changed"] is False
    assert read_diff["matches_expected"] is True
    assert read_diff["unrelated_records_unchanged"] is True


def test_summarize_results_without_manual_corrections(tmp_path: Path):
    wf_dir = tmp_path / "dolibarr_create_customer"
    wf_dir.mkdir()
    raw_wf = {
        "version": "1", "id": "w1", "name": "W1", "objective": "Create",
        "parameters": {"name": {"type": "string", "required": True, "min_length": 1}},
        "outputs": [], "actions": [{"id": "go", "kind": "navigate", "url": "http://127.0.0.1:18681"}],
        "preconditions": [],
        "postconditions": [{"kind": "url_template", "value": "http://127.0.0.1:18681/societe/card.php?id=*"}],
        "evidence": ["event 1"],
        "risk": "write", "review_required": True,
    }
    (wf_dir / "recording.json").write_text(json.dumps({"version": "1", "id": "r1", "events": [{"kind": "navigate"}]}))
    (wf_dir / "compiled.json").write_text(json.dumps({
        "status": "succeeded", "model": "gpt-4.1", "duration_seconds": 5.0,
        "usage": {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
        "usage_records": [
            {"prompt_tokens": 90, "completion_tokens": 40, "total_tokens": 130},
            {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
        ],
        "workflow": raw_wf,
        "warnings": [],
    }))
    (wf_dir / "verification.json").write_text(json.dumps({
        "passed_runs": 5, "total_runs": 5, "success_rate": 1.0,
        "invalid_input_check": {"rejected_before_browser_activity": True},
        "unapproved_write_check": {"refused_before_browser_activity": True},
        "rejected_by_application_check": {"applicable": True, "status": "uncertain", "passed": True},
        "runs": [{"run": i, "duration_seconds": 1.0, "unrelated_records_unchanged": True, "passed": True, "executor_error": None}
                 for i in range(1, 6)],
    }))

    summary = summarize_results(tmp_path, ("dolibarr_create_customer",))
    assert summary["totals"]["total_compile_attempts"] == 2
    assert summary["totals"]["total_compile_tokens"] == 280
    assert summary["totals"]["total_final_attempt_tokens"] == 150
    assert summary["totals"]["total_passed_runs"] == 5
    assert summary["totals"]["all_rejected_by_app_verified"] is True
    assert summary["workflows"][0]["has_url_template_postcondition"] is True


@pytest.mark.parametrize("risk", ("write", "read"))
def test_verify_workflow_rejects_invalid_and_unapproved_before_browser(tmp_path: Path, monkeypatch, risk: str):
    wf_id = "dolibarr_create_customer" if risk == "write" else "dolibarr_lookup_customer"
    wf_dir = tmp_path / wf_id
    wf_dir.mkdir(parents=True)
    wf_dict = {
        "version": "1", "id": wf_id, "name": wf_id, "objective": "Test",
        "parameters": (
            {k: {"type": "string", "required": True, "min_length": 1}
             for k in ("name", "address", "zipcode", "town", "phone", "email")}
            if risk == "write"
            else {"name": {"type": "string", "required": True, "min_length": 1}}
        ),
        "outputs": [],
        "actions": [{"id": "go", "kind": "navigate", "url": "http://127.0.0.1:18681/societe/list.php"}],
        "preconditions": [], "postconditions": [], "evidence": ["event 1"],
        "risk": risk, "review_required": risk == "write",
    }
    (wf_dir / "compiled.json").write_text(json.dumps({"status": "succeeded", "workflow": wf_dict}))

    param_sets = execution_parameter_sets(wf_id, "CA77")
    snapshots = []
    if risk == "write":
        # invalid before/after (2), unapproved before/after (2), rejected-by-app before/after (2), then 5 runs before/after (10)
        snapshots.extend([{}] * 6)
        running: dict[str, dict[str, str]] = {}
        for item in param_sets:
            snapshots.append(dict(running))
            expected = normalize_expected(wf_id, item)
            running[record_key(wf_id, expected)] = expected
            snapshots.append(dict(running))
    else:
        # invalid before/after (2), then 5 runs before/after (10)
        base_map = {item["name"]: {"name": item["name"]} for item in param_sets}
        snapshots.extend([base_map] * 12)

    snap_iter = iter(snapshots)
    monkeypatch.setattr(harness, "fetch_snapshot", AsyncMock(side_effect=lambda *_a, **_k: next(snap_iter)))
    monkeypatch.setattr(harness, "_login_dolibarr", AsyncMock())

    pages = []

    def new_page():
        page = SimpleNamespace(url="about:blank", set_default_timeout=lambda _ms: None)
        pages.append(page)
        return page

    context = SimpleNamespace(new_page=AsyncMock(side_effect=new_page), close=AsyncMock())
    browser = SimpleNamespace(new_context=AsyncMock(return_value=context), close=AsyncMock())
    playwright = SimpleNamespace(chromium=SimpleNamespace(launch=AsyncMock(return_value=browser)))
    manager = AsyncMock()
    manager.__aenter__.return_value = playwright
    monkeypatch.setattr(harness, "async_playwright", lambda: manager)

    real_execute = harness.execute

    async def fake_execute(workflow, inputs, page, **kwargs):
        if inputs == invalid_input_for(workflow) or (workflow.risk == "write" and not kwargs.get("approved")):
            return await real_execute(workflow, inputs, page, **kwargs)
        if workflow.risk == "write" and inputs.get("email") == rejected_input_for(wf_id, "CA77")["email"]:
            page.url = "http://127.0.0.1:18681/societe/card.php"
            return ExecutionResult("uncertain", {}, [], "write dispatched but not confirmed")
        page.url = "http://127.0.0.1:18681/societe/card.php"
        return ExecutionResult("succeeded", {}, [])

    monkeypatch.setattr(harness, "execute", fake_execute)

    report = asyncio.run(harness.verify_workflow(
        wf_id,
        dolibarr_url="http://127.0.0.1:18681",
        espocrm_url="http://127.0.0.1:18682",
        doli_config={"DOLI_ADMIN_LOGIN": "admin", "DOLI_ADMIN_PASSWORD": "unused"},
        doli_key="unused",
        espo_config={"ESPO_ADMIN_LOGIN": "admin", "ESPO_ADMIN_PASSWORD": "unused"},
        run_tag="CA77",
        output_dir=tmp_path,
    ))
    assert report["passed_runs"] == 5
    assert report["invalid_input_check"]["rejected_before_browser_activity"] is True
    if risk == "write":
        assert report["unapproved_write_check"]["refused_before_browser_activity"] is True
        assert report["rejected_by_application_check"]["passed"] is True
        assert report["rejected_by_application_check"]["rest_unchanged"] is True
        assert report["rejected_by_application_check"]["did_not_report_success"] is True
    else:
        assert report["unapproved_write_check"]["applicable"] is False
        assert report["rejected_by_application_check"]["applicable"] is False


def test_observed_cross_app_artifacts_are_valid_and_free_of_credentials():
    observed_root = Path("benchmarks/cross_app/observed")
    summary_path = observed_root / "summary.json"
    if not summary_path.exists():
        pytest.skip("live observed artifacts not present")
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    assert summary["totals"]["workflow_count"] == 8
    assert summary["totals"]["compile_succeeded"] == 8
    assert summary["totals"]["total_passed_runs"] == 40
    assert summary["totals"]["total_runs"] == 40
    assert summary["totals"]["all_invalid_rejected"] is True
    assert summary["totals"]["all_unapproved_refused"] is True
    assert summary["totals"]["all_rejected_by_app_verified"] is True
    assert summary["totals"]["all_unrelated_unchanged"] is True
    for wf_id in WORKFLOW_IDS:
        wf_dir = observed_root / wf_id
        compiled = json.loads((wf_dir / "compiled.json").read_text(encoding="utf-8"))
        wf_data = compiled["workflow"]
        wf = Workflow.model_validate(wf_data)
        mapped = map_parameters(wf, execution_parameter_sets(wf_id, "CB06")[0])
        assert wf.bind_inputs(mapped) == mapped
    raw_text = "\n".join(p.read_text(encoding="utf-8") for p in observed_root.rglob("*.json"))
    for forbidden in ("DOLI_ADMIN_PASSWORD", "ESPO_ADMIN_PASSWORD", "OPENAI_API_KEY", "sk-"):
        assert forbidden not in raw_text


def test_harness_uses_product_openai_provider_without_wrapper():
    assert not hasattr(harness, "SchemaGuidedOpenAI")
    assert not hasattr(harness, "compute_workflow_diff")
    assert harness.OpenAICompatibleProvider.__module__ == "workflowcapture.compiler"
