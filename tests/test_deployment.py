from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from unittest import mock

import pytest

from infrastructure.deploy import migrate

ROOT = Path(__file__).resolve().parents[1]
REQUIRED_SECRETS = ("POSTGRES_PASSWORD", "NEO4J_PASSWORD", "QDRANT_API_KEY")


def _clean_env(**overrides: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in REQUIRED_SECRETS}
    env.update(overrides)
    return env


def _docker_compose_available() -> bool:
    if not shutil.which("docker"):
        return False
    probe = subprocess.run(
        ["docker", "compose", "version"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    return probe.returncode == 0


@pytest.mark.skipif(not _docker_compose_available(), reason="docker compose CLI is required")
def test_compose_rejects_missing_required_secrets(tmp_path):
    empty_env = tmp_path / "empty.env"
    empty_env.write_text("", encoding="utf-8")
    for missing in REQUIRED_SECRETS:
        provided = {name: f"val-{name}" for name in REQUIRED_SECRETS if name != missing}
        proc = subprocess.run(
            ["docker", "compose", "--env-file", str(empty_env), "config", "--quiet"],
            cwd=ROOT,
            env=_clean_env(**provided),
            capture_output=True,
            text=True,
        )
        assert proc.returncode != 0
        assert missing in proc.stderr


@pytest.mark.skipif(not _docker_compose_available(), reason="docker compose CLI is required")
def test_compose_config_core_stack_contract(tmp_path):
    empty_env = tmp_path / "empty.env"
    empty_env.write_text("", encoding="utf-8")
    proc = subprocess.run(
        ["docker", "compose", "--env-file", str(empty_env), "config", "--format", "json"],
        cwd=ROOT,
        env=_clean_env(
            POSTGRES_PASSWORD="test-postgres-secret",
            NEO4J_PASSWORD="test-neo4j-secret",
            QDRANT_API_KEY="test-qdrant-secret",
        ),
        capture_output=True,
        text=True,
        check=True,
    )
    config = json.loads(proc.stdout)
    services = config["services"]
    expected = {"postgres", "neo4j", "qdrant", "migrate", "api", "worker", "web"}
    assert set(services) == expected
    assert {"postgres_data", "neo4j_data", "qdrant_data"}.issubset(set(config["volumes"]))

    rendered_lower = proc.stdout.lower()
    assert "dolibarr" not in rendered_lower
    assert "espocrm" not in rendered_lower

    for name in ("postgres", "neo4j", "qdrant"):
        assert "@sha256:" in services[name]["image"]

    for name, svc in services.items():
        user = str(svc.get("user", ""))
        assert user and user not in {"0", "0:0", "root", "root:root"}, f"{name} must run non-root"
        assert svc.get("mem_limit"), f"{name} must declare a memory limit"
        for port in svc.get("ports", []):
            assert port["host_ip"] == "127.0.0.1", f"{name} port must bind to loopback"
        if name != "migrate":
            assert "healthcheck" in svc, f"{name} must declare a healthcheck"

    assert services["migrate"]["restart"] == "no"
    assert services["api"]["depends_on"]["migrate"]["condition"] == "service_completed_successfully"
    assert services["worker"]["depends_on"]["migrate"]["condition"] == "service_completed_successfully"
    assert services["web"]["depends_on"]["api"]["condition"] == "service_healthy"


def test_dockerfiles_pin_digests_and_non_root_user():
    for name in ("Dockerfile.api", "Dockerfile.worker", "Dockerfile.web"):
        text = (ROOT / name).read_text(encoding="utf-8")
        from_lines = [line for line in text.splitlines() if line.startswith("FROM ")]
        assert from_lines, f"{name} missing FROM"
        for line in from_lines:
            assert "@sha256:" in line, f"{name} must pin digest in {line}"
        user_lines = [line for line in text.splitlines() if line.startswith("USER ")]
        assert user_lines, f"{name} missing USER"
        last_user = user_lines[-1].split()[1]
        assert last_user not in {"0", "0:0", "root", "root:root"}
        assert "PASSWORD=" not in text and "API_KEY=" not in text


def test_env_example_has_empty_secret_placeholders():
    lines = (ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
    values = {}
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        key, value = stripped.split("=", 1)
        values[key] = value
    for secret in REQUIRED_SECRETS:
        assert secret in values
        assert values[secret] == ""


def test_migrate_and_worker_fail_without_database_url():
    for script in ("infrastructure/deploy/migrate.py", "infrastructure/deploy/worker.py"):
        env = {k: v for k, v in os.environ.items() if k != "WORKFLOWCAPTURE_DATABASE_URL"}
        env["PYTHONPATH"] = str(ROOT)
        proc = subprocess.run(
            [sys.executable, str(ROOT / script)],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 1
        assert "WORKFLOWCAPTURE_DATABASE_URL" in proc.stderr


def test_migrate_main_invokes_run_migrations(monkeypatch):
    monkeypatch.setenv("WORKFLOWCAPTURE_DATABASE_URL", "postgresql://user:pass@localhost:5432/db")
    fake_conn = mock.MagicMock()
    fake_connect = mock.MagicMock()
    fake_connect.__enter__.return_value = fake_conn
    fake_connect.__exit__.return_value = False
    with mock.patch("infrastructure.deploy.migrate.psycopg.connect", return_value=fake_connect) as connect_mock:
        with mock.patch("infrastructure.deploy.migrate.run_migrations") as run_mock:
            assert migrate.main() == 0
    connect_mock.assert_called_once_with("postgresql://user:pass@localhost:5432/db")
    run_mock.assert_called_once_with(fake_conn)


def test_nginx_conf_proxies_api_and_serves_spa():
    conf = (ROOT / "infrastructure/deploy/nginx.conf").read_text(encoding="utf-8")
    assert "listen 8080;" in conf
    assert re.search(r"location /v1/\s*\{[^}]*proxy_pass http://api:8000;", conf)
    assert "try_files $uri $uri/ /index.html;" in conf


def test_worker_entrypoint_matches_job_worker_signature():
    import ast
    import inspect

    from workflowcapture.api.jobs import JobWorker

    tree = ast.parse((ROOT / "infrastructure/deploy/worker.py").read_text(encoding="utf-8"))
    calls = [
        node for node in ast.walk(tree)
        if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "JobWorker"
    ]
    assert len(calls) == 1
    accepted = set(inspect.signature(JobWorker.__init__).parameters)
    assert {keyword.arg for keyword in calls[0].keywords} <= accepted
    # Approval is recorded per execution and must never be a process-wide switch.
    assert "approved" not in accepted
