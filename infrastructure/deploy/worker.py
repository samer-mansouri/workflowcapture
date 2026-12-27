"""Standalone durable execution worker entrypoint with Playwright Chromium."""
from __future__ import annotations

import asyncio
import os
import signal
import sys
from pathlib import Path

from playwright.async_api import async_playwright

from workflowcapture.api.jobs import JobWorker, StoreJobRepository
from workflowcapture.api.postgres import PostgresStore
from workflowcapture.api.services import build_neo4j_knowledge_from_env, build_recovery_hook_from_env

HEARTBEAT_PATH = Path(os.environ.get("WORKFLOWCAPTURE_WORKER_HEARTBEAT_PATH", "/tmp/worker-heartbeat"))


async def _heartbeat(stop: asyncio.Event, store: PostgresStore, interval: float = 5.0) -> None:
    while not stop.is_set():
        store._conn.execute("SELECT 1").fetchone()
        store._conn.commit()
        HEARTBEAT_PATH.write_text("ok\n", encoding="utf-8")
        try:
            await asyncio.wait_for(stop.wait(), timeout=interval)
        except asyncio.TimeoutError:
            pass


async def _run() -> int:
    url = os.environ.get("WORKFLOWCAPTURE_DATABASE_URL", "").strip()
    if not url:
        print("WORKFLOWCAPTURE_DATABASE_URL is required", file=sys.stderr)
        return 1

    store = PostgresStore(url)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)

    playwright = None
    try:
        playwright = await async_playwright().start()
        launch_args = [arg for arg in os.environ.get("WORKFLOWCAPTURE_CHROMIUM_ARGS", "").split() if arg]

        async def browser_factory():
            return await playwright.chromium.launch(headless=True, args=launch_args)

        worker = JobWorker(
            StoreJobRepository(store),
            browser_factory,
            recovery_hook=build_recovery_hook_from_env(),
            knowledge=build_neo4j_knowledge_from_env(),
        )
        await asyncio.gather(
            worker.consume(stop),
            _heartbeat(stop, store),
        )
    finally:
        if playwright is not None:
            await playwright.stop()
        store.close()
    return 0


def main() -> int:
    return asyncio.run(_run())


if __name__ == "__main__":
    raise SystemExit(main())
