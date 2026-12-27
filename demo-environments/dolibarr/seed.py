"""Configure the local Dolibarr demo and seed synthetic third parties via REST."""

import argparse
import asyncio
import json
import secrets
from pathlib import Path
from urllib.parse import urlsplit

from playwright.async_api import async_playwright

CUSTOMERS = (
    "Alder Ridge Labs", "Blue Fern Studio", "Cedar Quay Systems",
    "Dune Harbor Retail", "Elm Grove Materials", "Fox Meadow Works",
    "Granite Vale Supply",
)
MODULES = ("modSociete", "modPropale", "modProduct", "modApi")


async def login(page, base, config):
    await page.goto(base)
    await page.locator("#username").fill(config["DOLI_ADMIN_LOGIN"])
    await page.locator("#password").fill(config["DOLI_ADMIN_PASSWORD"])
    await page.locator('button[type="submit"],input[type="submit"]').first.click()
    await page.locator("#username").wait_for(state="hidden")


async def seed(env_path):
    config = dict(line.split("=", 1) for line in env_path.read_text().splitlines()
                  if line.strip() and not line.startswith("#"))
    base = f"http://127.0.0.1:{int(config.get('DOLI_PORT', '18681'))}"
    key_path = env_path.with_name("dolibarr-api-key")
    if key_path.exists():
        key = key_path.read_text().strip()
    else:
        key = secrets.token_hex(24)
        with open(key_path, "x", opener=private_open) as file:
            file.write(key + "\n")

    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch()
        try:
            page = await browser.new_page()
            await login(page, base, config)
            for module in MODULES:
                await page.goto(base + "/admin/modules.php")
                toggle = page.locator(f'a[href*="action=set"][href*="value={module}&"]').first
                if await toggle.count():
                    await toggle.click()
                    await page.wait_for_load_state()
            profile = page.locator('a[href*="/user/card.php?id="]').first
            if not await profile.count():
                raise RuntimeError("Dolibarr admin profile link is unavailable")
            path = urlsplit(await profile.get_attribute("href"))
            if path.path != "/user/card.php" or not path.query.startswith("id="):
                raise RuntimeError("unexpected admin profile URL")
            await page.goto(base + path.path + "?" + path.query + "&action=edit")
            await page.locator('input[name="api_key"]').fill(key)
            await page.locator('input[name="save"]').click()
            await page.locator('input[name="api_key"]').wait_for(state="hidden")
            api = await playwright.request.new_context(
                base_url=base, extra_http_headers={"DOLAPIKEY": key}, max_redirects=0
            )
            try:
                url = "/api/index.php/thirdparties"
                response = await api.get(url, params={"limit": 100})
                if response.status == 404:
                    existing = []
                elif response.ok:
                    existing = await response.json()
                else:
                    raise RuntimeError(f"Dolibarr third-parties listing failed with HTTP {response.status}")
                companies = {row["name"]: int(row["id"]) for row in existing}
                for name in CUSTOMERS:
                    if name not in companies:
                        result = await api.post(url, data={
                            "name": name, "client": 1, "code_client": "auto",
                            "email": name.lower().replace(" ", ".") + "@example.test",
                        })
                        if not result.ok:
                            raise RuntimeError(f"Dolibarr seed failed with HTTP {result.status}")
                        companies[name] = int(await result.json())
                observed = {}
                for name in CUSTOMERS:
                    response = await api.get(f"{url}/{companies[name]}")
                    if not response.ok or (await response.json())["name"] != name:
                        raise RuntimeError(f"Dolibarr seed verification failed for {name}")
                    observed[name] = companies[name]
                return observed
            finally:
                await api.dispose()
        finally:
            await browser.close()


def private_open(path, flags):
    import os

    return os.open(path, flags, 0o600)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(asyncio.run(seed(args.env_file)), indent=2))
