import json

from benchmarks.dolibarr.dolibarr_benchmark import (
    CUSTOMERS,
    benchmark_values,
    observed_customer,
    parser,
    read_env,
    verification_report,
)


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
