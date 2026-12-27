from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from benchmarks.held_out import harness
from benchmarks.held_out.harness import (
    WORKFLOW_IDS,
    compare_snapshots,
    invalid_input_for,
    load_plan,
    map_parameters,
    normalize_expected,
    record_key,
    specs_from_plan,
    summarize_results,
    validate_loopback_origin,
)
from workflowcapture.executor import ExecutionResult
from workflowcapture.schema import Workflow


def test_plan_fixes_four_workflows_three_param_sets_and_refused_inputs():
    plan = load_plan()
    workflows = plan["workflows"]
    assert [w["id"] for w in workflows] == list(WORKFLOW_IDS)
    specs = specs_from_plan(plan)
    assert len(specs) == 4
    write_count = 0
    read_count = 0
    for wf in workflows:
        demo = json.dumps(wf["demo_parameters"], sort_keys=True)
        sets = wf["parameter_sets"]
        assert len(sets) == 3
        serialized = [json.dumps(item, sort_keys=True) for item in sets]
        assert len(set(serialized)) == 3
        assert demo not in serialized
        if wf["risk"] == "write":
            write_count += 1
            assert wf["application_refused_input"] is not None
            assert wf["application_refused_input"]["parameters"]
        else:
            read_count += 1
            assert wf["application_refused_input"] is None
        assert wf["jsonrpc_success_criteria"]["method"] in {"getAllProjects", "getAllTasks"}
    assert write_count == 3
    assert read_count == 1


def test_loopback_validation_and_parameter_mapping():
    assert validate_loopback_origin("http://127.0.0.1:18683/") == "http://127.0.0.1:18683"
    with pytest.raises(ValueError):
        validate_loopback_origin("https://kanboard.example.test")
    with pytest.raises(ValueError):
        validate_loopback_origin("http://127.0.0.1:18683/jsonrpc.php")

    wf = Workflow.model_validate({
        "version": "1",
        "id": "t1",
        "name": "T1",
        "objective": "Edit",
        "parameters": {
            "task_name": {"type": "string", "required": True, "min_length": 1},
            "description": {"type": "string", "required": True, "min_length": 1},
            "original_estimate": {"type": "string", "required": True, "min_length": 1},
        },
        "outputs": [],
        "actions": [{"id": "go", "kind": "navigate", "url": "http://127.0.0.1:18683/list/1"}],
        "preconditions": [],
        "postconditions": [],
        "evidence": ["event 1"],
        "risk": "write",
        "review_required": True,
    })
    mapped = map_parameters(wf, {"title": "Task A", "description": "Notes", "time_estimated": "5"})
    assert mapped == {"task_name": "Task A", "description": "Notes", "original_estimate": "5"}


def test_compare_snapshots_for_create_edit_and_read():
    create_diff = compare_snapshots(
        "kanboard_create_project",
        before={"Base": {"name": "Base", "identifier": "BASE"}},
        after={
            "Base": {"name": "Base", "identifier": "BASE"},
            "Alpha": {"name": "Alpha", "identifier": "HOPA1"},
        },
        target_key="Alpha",
        expected={"name": "Alpha", "identifier": "HOPA1"},
        risk="write",
    )
    assert create_diff["changed"] is True
    assert create_diff["matches_expected"] is True
    assert create_diff["unrelated_records_unchanged"] is True

    edit_diff = compare_snapshots(
        "kanboard_edit_task",
        before={
            "Seed 1": {"title": "Seed 1", "description": "old", "time_estimated": "1"},
            "Other": {"title": "Other", "description": "keep", "time_estimated": "2"},
        },
        after={
            "Seed 1": {"title": "Seed 1", "description": "new", "time_estimated": "5"},
            "Other": {"title": "Other", "description": "tampered", "time_estimated": "2"},
        },
        target_key="Seed 1",
        expected={"title": "Seed 1", "description": "new", "time_estimated": "5"},
        risk="write",
    )
    assert edit_diff["changed"] is True
    assert edit_diff["matches_expected"] is True
    assert edit_diff["unrelated_records_unchanged"] is False
    assert edit_diff["unrelated_diffs"] == ["Other"]

    read_diff = compare_snapshots(
        "kanboard_find_task",
        before={"Lookup 1": {"title": "Lookup 1", "description": "d", "time_estimated": "2"}},
        after={"Lookup 1": {"title": "Lookup 1", "description": "d", "time_estimated": "2"}},
        target_key="Lookup 1",
        expected={"title": "Lookup 1"},
        risk="read",
    )
    assert read_diff["changed"] is False
    assert read_diff["matches_expected"] is True
    assert read_diff["unrelated_records_unchanged"] is True


def test_verify_workflow_handles_compile_failure_and_valid_write(tmp_path: Path, monkeypatch):
    plan = load_plan()

    # Compile failure case: does not crash and reports 0/3 passed.
    fail_dir = tmp_path / "kanboard_find_task"
    fail_dir.mkdir(parents=True)
    (fail_dir / "compiled.json").write_text(json.dumps({
        "status": "failed",
        "workflow": None,
        "error": "compile failed",
    }))
    fail_report = asyncio.run(harness.verify_workflow(
        "kanboard_find_task",
        plan=plan,
        base_url="http://127.0.0.1:18683",
        username="u",
        password="p",
        output_dir=tmp_path,
    ))
    assert fail_report["compile_status"] == "failed"
    assert fail_report["passed_runs"] == 0
    assert fail_report["total_runs"] == 3

    # Write workflow case: invalid + unapproved + app-refused + 3 positive runs.
    wf_id = "kanboard_create_project"
    wf_dir = tmp_path / wf_id
    wf_dir.mkdir(parents=True)
    wf_dict = {
        "version": "1",
        "id": wf_id,
        "name": wf_id,
        "objective": "Create project",
        "parameters": {
            "name": {"type": "string", "required": True, "min_length": 1},
            "identifier": {"type": "string", "required": True, "min_length": 1},
        },
        "outputs": [],
        "actions": [{"id": "go", "kind": "navigate", "url": "http://127.0.0.1:18683/"}],
        "preconditions": [],
        "postconditions": [{"kind": "url_template", "value": "http://127.0.0.1:18683/project/*"}],
        "evidence": ["event 1"],
        "risk": "write",
        "review_required": True,
    }
    (wf_dir / "compiled.json").write_text(json.dumps({"status": "succeeded", "workflow": wf_dict}))

    wf_plan = next(w for w in plan["workflows"] if w["id"] == wf_id)
    snapshots: list[tuple[dict[str, dict[str, str]], dict[str, int]]] = [({}, {})] * 6
    running: dict[str, dict[str, str]] = {}
    running_ids: dict[str, int] = {}
    for idx, item in enumerate(wf_plan["parameter_sets"], 1):
        snapshots.append((dict(running), dict(running_ids)))
        expected = normalize_expected(wf_id, item)
        key = record_key(wf_id, expected)
        running[key] = expected
        running_ids[key] = idx + 1
        snapshots.append((dict(running), dict(running_ids)))
    snap_iter = iter(snapshots)

    monkeypatch.setattr(harness, "_resolve_base_project_id", AsyncMock(return_value=1))
    monkeypatch.setattr(harness, "fetch_snapshot", AsyncMock(side_effect=lambda *_a, **_k: next(snap_iter)))
    monkeypatch.setattr(harness, "_login_kanboard", AsyncMock())

    def new_page():
        return SimpleNamespace(url="about:blank", set_default_timeout=lambda _ms: None)

    context = SimpleNamespace(new_page=AsyncMock(side_effect=new_page), close=AsyncMock())
    browser = SimpleNamespace(new_context=AsyncMock(return_value=context), close=AsyncMock())
    playwright = SimpleNamespace(chromium=SimpleNamespace(launch=AsyncMock(return_value=browser)))
    manager = AsyncMock()
    manager.__aenter__.return_value = playwright
    monkeypatch.setattr(harness, "async_playwright", lambda: manager)

    real_execute = harness.execute
    refused_ident = wf_plan["application_refused_input"]["parameters"]["identifier"]

    async def fake_execute(workflow, inputs, page, **kwargs):
        if inputs == invalid_input_for(workflow) or not kwargs.get("approved"):
            return await real_execute(workflow, inputs, page, **kwargs)
        if inputs.get("identifier") == refused_ident:
            page.url = "http://127.0.0.1:18683/project/create"
            return ExecutionResult("uncertain", {}, [], "write dispatched but not confirmed")
        page.url = "http://127.0.0.1:18683/project/3"
        return ExecutionResult("succeeded", {}, [])

    monkeypatch.setattr(harness, "execute", fake_execute)

    report = asyncio.run(harness.verify_workflow(
        wf_id,
        plan=plan,
        base_url="http://127.0.0.1:18683",
        username="u",
        password="p",
        output_dir=tmp_path,
    ))
    assert report["passed_runs"] == 3
    assert report["invalid_input_check"]["rejected_before_browser_activity"] is True
    assert report["unapproved_write_check"]["refused_before_browser_activity"] is True
    assert report["rejected_by_application_check"]["passed"] is True


def test_observed_held_out_artifacts_are_valid_and_free_of_credentials():
    observed_root = Path("benchmarks/held_out/observed")
    summary_path = observed_root / "summary.json"
    if not summary_path.exists():
        pytest.skip("live held-out artifacts not present")
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    assert summary["application"] == "Kanboard"
    assert summary["totals"]["workflow_count"] == 4
    assert summary["totals"]["total_runs"] == 12
    assert summary["totals"]["compile_succeeded"] == 3
    assert summary["totals"]["total_passed_runs"] == 3
    assert summary["totals"]["all_rejected_by_app_verified"] is True

    serialized_all = summary_path.read_text(encoding="utf-8")
    for wf_id in WORKFLOW_IDS:
        wf_dir = observed_root / wf_id
        rec_text = (wf_dir / "recording.json").read_text(encoding="utf-8")
        comp_text = (wf_dir / "compiled.json").read_text(encoding="utf-8")
        ver_text = (wf_dir / "verification.json").read_text(encoding="utf-8")
        serialized_all += rec_text + comp_text + ver_text
        comp = json.loads(comp_text)
        if comp["status"] == "succeeded":
            Workflow.model_validate(comp["workflow"])
    assert not re.search(r"\bsk-[A-Za-z0-9_-]{16,}", serialized_all)
    assert "KANBOARD_PASSWORD" not in serialized_all
    assert "OPENAI_API_KEY" not in serialized_all

    # Check summarize_results reproduces persisted summary totals.
    recomputed = summarize_results(observed_root)
    assert recomputed["totals"] == summary["totals"]
