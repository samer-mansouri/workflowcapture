"""Administer projects: ``python -m workflowcapture.api.manage --help``.

Reads the database from ``WORKFLOWCAPTURE_DATABASE_URL`` and, when creating a project,
an optional API key from ``WORKFLOWCAPTURE_PROJECT_KEY`` so that it never appears in the
process list. Without one, a key is generated and shown once.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
from typing import Any

from .app import _configured_store


def _parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="python -m workflowcapture.api.manage", description="Administer projects.")
    commands = root.add_subparsers(dest="command", required=True)

    create = commands.add_parser("create-project", help="create a project and its API key")
    create.add_argument("project_id")
    create.add_argument("--name", help="display name (defaults to the project id)")
    create.add_argument("--origin", action="append", default=[], help="allowed target origin; repeatable")

    origins = commands.add_parser("set-origins", help="replace the origins a project may record and automate")
    origins.add_argument("project_id")
    origins.add_argument("origin", nargs="+")

    for command in (create, origins):
        command.add_argument(
            "--allow-private-origins", action="store_true", help="permit private, loopback and .internal hosts"
        )
    commands.add_parser("list-projects", help="list projects and their allowed origins")
    return root


def _create_project(store: Any, args: argparse.Namespace) -> None:
    if not args.project_id.strip():
        raise ValueError("project id must not be blank")
    if store._execute("SELECT 1 FROM projects WHERE id=?", (args.project_id,)).fetchone():
        raise ValueError(f"project already exists: {args.project_id}")
    supplied = os.getenv("WORKFLOWCAPTURE_PROJECT_KEY")
    key = secrets.token_urlsafe(32) if supplied is None else supplied
    store.add_project(
        args.project_id,
        args.name or args.project_id,
        key,
        allowed_origins=args.origin or None,
        allow_private_origins=args.allow_private_origins,
    )
    print(f"created project {args.project_id}")
    if supplied is None:
        print(f"API key (shown once): {key}")


def _set_origins(store: Any, args: argparse.Namespace) -> None:
    allowed = store.set_project_origins(
        args.project_id, args.origin, allow_private_origins=args.allow_private_origins
    )
    print(f"{args.project_id} may use: {', '.join(sorted(allowed))}")


def _list_projects(store: Any, _args: argparse.Namespace) -> None:
    rows = store._execute(
        "SELECT id, name, allowed_origins, allow_private_origins FROM projects ORDER BY id"
    ).fetchall()
    for project_id, name, origins, private in rows:
        allowed = json.loads(origins) if isinstance(origins, str) else origins or []
        print("\t".join((project_id, name, ",".join(allowed) or "-", "private" if private else "public")))


_COMMANDS = {"create-project": _create_project, "set-origins": _set_origins, "list-projects": _list_projects}


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if not os.getenv("WORKFLOWCAPTURE_DATABASE_URL"):
        print("error: WORKFLOWCAPTURE_DATABASE_URL is not set", file=sys.stderr)
        return 1
    store = _configured_store()
    try:
        _COMMANDS[args.command](store, args)
    except (KeyError, ValueError) as exc:
        print(f"error: {exc.args[0]}", file=sys.stderr)
        return 1
    finally:
        store._conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
