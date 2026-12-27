"""One-shot PostgreSQL migration runner for WorkflowCapture."""
from __future__ import annotations

import os
import sys

import psycopg

from workflowcapture.api.postgres import run_migrations


def main() -> int:
    url = os.environ.get("WORKFLOWCAPTURE_DATABASE_URL", "").strip()
    if not url:
        print("WORKFLOWCAPTURE_DATABASE_URL is required", file=sys.stderr)
        return 1
    with psycopg.connect(url) as conn:
        run_migrations(conn)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
