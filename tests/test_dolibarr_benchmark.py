import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from benchmarks.dolibarr import dolibarr_benchmark as benchmark
from benchmarks.dolibarr.dolibarr_benchmark import (
    CUSTOMERS,
    benchmark_values,
    observed_customer,
    parser,
    read_env,
    verification_report,
)
from workflowcapture.executor import ExecutionResult


def test_read_env_ignores_comments_and_blank_lines(tmp_path):
    path = tmp_path / "demo.env"
    path.write_text("# private\nDOLI_PORT=18681\n\nDOLI_ADMIN_LOGIN=admin=local\n")
    assert read_env(path) == {"DOLI_PORT": "18681", "DOLI_ADMIN_LOGIN": "admin=local"}


def test_seeded_values_are_deterministic_and_complete():
    assert len(CUSTOMERS) == 7
    assert benchmark_values("Blue Fern Studio", 2) == {
        "customer_name": "Blue Fern Studio",
        "address": "202 Sample Avenue",
        "zip": "12342",
        "town": "Example City 2",
        "phone": "+12025550142",
        "email": "demo2@example.test",
    }


def test_observed_customer_projects_only_contract_fields():
    assert observed_customer({"id": "2", "name": "Blue Fern Studio", "zip": "12342", "extra": "ignored"}) == {
        "name": "Blue Fern Studio", "address": None, "zip": "12342", "town": None,
        "phone": None, "email": None,
    }


def test_verification_report_distinguishes_state_change_and_expected_match():
    report = verification_report(
        customer="Blue Fern Studio", expected={"name": "Blue Fern Studio", "zip": "12342"},
        before={"name": "Blue Fern Studio", "zip": ""},
        after={"name": "Blue Fern Studio", "zip": "12342"}, status="succeeded",
        error=None, duration_seconds=1.2349,
    )
    assert report["changed"] is True
    assert report["matches_expected"] is True
    assert report["duration_seconds"] == 1.235
    json.dumps(report)


def test_cli_has_separate_reproducible_stages():
    args = parser().parse_args(["compile", "--env-file", "private.env", "--recording", "capture.json", "--output", "workflow.json"])
    assert args.command == "compile"
    assert args.model == "mirai/gpt-5.6-luna"


def _verify_argv(tmp_path, *flags, risk="write"):
    workflow = {
        "version": "1", "id": "update_contact", "name": "Update contact", "objective": "Update a customer",
        "risk": risk, "review_required": risk == "write",
        "parameters": {name: {"type": "string", "required": True} for name in
                       ("company_name", "address", "zipcode", "town", "phone", "email")},
        "actions": [{"id": "open_list", "kind": "navigate", "url": "http://127.0.0.1:18681/societe/list.php"}],
    }
    workflow_path = tmp_path / "workflow.json"
    workflow_path.write_text(json.dumps({"workflow": workflow}))
    return ["verify", "--env-file", str(tmp_path / "unused.env"),
            "--api-key-file", str(tmp_path / "unused-key"), "--workflow", str(workflow_path),
            "--customer", "Blue Fern Studio", "--variant", "6",
            "--output-dir", str(tmp_path / "artifacts"), "--output", str(tmp_path / "report.json"), *flags]


def test_cli_requires_explicit_write_approval_before_private_settings_or_network(tmp_path, monkeypatch, capsys):
    argv = _verify_argv(tmp_path)

    def forbidden(*_args, **_kwargs):
        pytest.fail("unapproved verification accessed private settings or the browser/network")

    monkeypatch.setattr(benchmark, "read_env", forbidden)
    monkeypatch.setattr(benchmark, "_api_key", forbidden)
    monkeypatch.setattr(benchmark, "async_playwright", forbidden)
    with pytest.raises(SystemExit) as exc:
        benchmark.main(argv)
    assert exc.value.code == 2
    captured = capsys.readouterr()
    assert "write workflow requires approval" in captured.err
    assert "--approved" in captured.err
    assert captured.out == ""
    assert not (tmp_path / "report.json").exists()


@pytest.mark.parametrize(("risk", "flags", "invalid"), [
    ("write", ("--approved",), False),
    ("read", (), False),
    ("write", ("--invalid",), True),
    ("write", ("--invalid", "--approved"), True),
])
def test_live_verification_preserves_approval_inputs_and_independent_rest_control(tmp_path, monkeypatch, risk, flags, invalid):
    argv = _verify_argv(tmp_path, *flags, risk=risk)
    args = parser().parse_args(argv)
    values = benchmark_values("Blue Fern Studio", 2)
    expected = {"name": values.pop("customer_name"), **values}
    expected["town"] += " 6"
    before = {**expected, "town": "Example City 2 3"}
    other = {"name": "Cedar Quay Systems", "town": "untouched"}
    after = before if invalid else expected
    api = SimpleNamespace(
        get=AsyncMock(side_effect=[
            SimpleNamespace(ok=True, json=AsyncMock(return_value=[before, other])),
            SimpleNamespace(ok=True, json=AsyncMock(return_value=[after, other])),
        ]), dispose=AsyncMock(),
    )
    page = SimpleNamespace(url="about:blank")
    context = SimpleNamespace(new_page=AsyncMock(return_value=page), close=AsyncMock())
    browser = SimpleNamespace(new_context=AsyncMock(return_value=context), close=AsyncMock())
    playwright = SimpleNamespace(
        request=SimpleNamespace(new_context=AsyncMock(return_value=api)),
        chromium=SimpleNamespace(launch=AsyncMock(return_value=browser)),
    )
    manager = AsyncMock()
    manager.__aenter__.return_value = playwright
    login = AsyncMock()
    real_execute = benchmark.execute
    execute_calls = []

    async def run_workflow(workflow, inputs, execution_page, **kwargs):
        execute_calls.append((inputs, kwargs))
        if invalid:
            return await real_execute(workflow, inputs, execution_page, **kwargs)
        assert inputs == {
            "company_name": "Blue Fern Studio", "address": "202 Sample Avenue", "zipcode": "12342",
            "town": "Example City 2 6", "phone": "+12025550142", "email": "demo2@example.test",
        }
        assert kwargs["approved"] is args.approved
        assert kwargs["allowed_origins"] == {args.base_url}
        page.url = args.base_url + "/societe/card.php"
        return ExecutionResult("succeeded", {}, [])

    monkeypatch.setattr(benchmark, "read_env", lambda _path: {})
    monkeypatch.setattr(benchmark, "_api_key", lambda _args: "synthetic-test-key")
    monkeypatch.setattr(benchmark, "async_playwright", lambda: manager)
    monkeypatch.setattr(benchmark, "_login", login)
    monkeypatch.setattr(benchmark, "execute", run_workflow)
    report = asyncio.run(benchmark.verify(args))
    assert json.loads(args.output.read_text()) == report
    assert report["expected"] == expected
    assert report["other_customers_unchanged"] is True
    assert api.get.await_count == 2
    assert all(call.args[0] == "/api/index.php/thirdparties" for call in api.get.await_args_list)
    assert len(execute_calls) == 1
    if invalid:
        assert execute_calls[0][0] == {}
        assert execute_calls[0][1]["approved"] is args.approved
        assert report["error"] == "missing required input: company_name"
        assert report["invalid_rejected_without_browser_activity"] is True
        assert report["changed"] is False
        login.assert_not_awaited()
    else:
        assert report["status"] == "succeeded"
        assert report["changed"] is True
        assert report["matches_expected"] is True
        login.assert_awaited_once()
