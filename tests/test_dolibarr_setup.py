import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_dolibarr_compose_configuration():
    env = dict(os.environ, DOLI_DB_PASSWORD="fixture", DOLI_ADMIN_PASSWORD="fixture")
    subprocess.run(
        ["docker", "compose", "-f", str(ROOT / "demo-environments/dolibarr/compose.yml"), "config", "--quiet"],
        env=env,
        check=True,
        capture_output=True,
    )
