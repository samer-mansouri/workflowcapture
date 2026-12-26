"""Seed synthetic EspoCRM accounts through the native REST API."""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
from pathlib import Path

from playwright.async_api import async_playwright

ACCOUNTS = (
    "Alder Ridge Labs", "Blue Fern Studio", "Cedar Quay Systems",
    "Dune Harbor Retail", "Elm Grove Materials", "Fox Meadow Works",
    "Granite Vale Supply",
)


def read_env(path: Path) -> dict[str, str]:
    values = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            key, separator, value = line.partition("=")
            if separator:
                values[key.strip()] = value
    return values


async def seed(env_path: Path) -> dict[str, str]:
    config = read_env(env_path)
    port = config.get("ESPO_PORT", "18682")
    base = f"http://127.0.0.1:{int(port)}"
    async with async_playwright() as playwright:
        credentials = f"{config.get('ESPO_ADMIN_LOGIN', 'admin')}:{config['ESPO_ADMIN_PASSWORD']}".encode()
        api = await playwright.request.new_context(
            base_url=base,
            extra_http_headers={"Authorization": "Basic " + base64.b64encode(credentials).decode()},
            max_redirects=0,
        )
        try:
            login = await api.get("/api/v1/App/user")
            if not login.ok:
                raise RuntimeError(f"EspoCRM login failed with HTTP {login.status}")
            listed = await api.get("/api/v1/Account", params={"maxSize": 100})
            if not listed.ok:
                raise RuntimeError(f"EspoCRM account listing failed with HTTP {listed.status}")
            existing = {row["name"]: row["id"] for row in (await listed.json())["list"]}
            for name in ACCOUNTS:
                if name not in existing:
                    response = await api.post("/api/v1/Account", data={"name": name})
                    if not response.ok:
                        raise RuntimeError(f"EspoCRM account seed failed with HTTP {response.status}")
                    existing[name] = (await response.json())["id"]
            verified = {}
            for name in ACCOUNTS:
                response = await api.get(f"/api/v1/Account/{existing[name]}")
                if not response.ok or (await response.json()).get("name") != name:
                    raise RuntimeError(f"EspoCRM seed verification failed for {name}")
                verified[name] = existing[name]
            return verified
        finally:
            await api.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(asyncio.run(seed(args.env_file)), indent=2))
