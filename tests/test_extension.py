import asyncio
import json
import shutil
import subprocess
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from playwright.async_api import async_playwright

from workflowcapture.compiler import compile_recording
from workflowcapture.executor import _resolve_selector
from workflowcapture.schema import Selector

ROOT = Path(__file__).resolve().parent.parent
EXT_DIR = ROOT / "apps" / "browser-extension"
DIST_DIR = EXT_DIR / "dist"


def _ensure_built() -> None:
    if (DIST_DIR / "manifest.json").exists():
        return
    npm = shutil.which("npm")
    assert npm is not None, "npm is required to build apps/browser-extension"
    if not (EXT_DIR / "node_modules").exists():
        subprocess.run([npm, "ci", "--no-audit", "--no-fund"], cwd=EXT_DIR, check=True)
    subprocess.run([npm, "run", "build"], cwd=EXT_DIR, check=True)


class _FixtureHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(
            b"""<!doctype html>
            <html><body>
              <form action="/done" method="get">
                <label for="customer">Customer</label>
                <input id="customer" name="customer">
                <input id="password" type="password" name="password">
                <label for="credential">Password</label>
                <input id="credential" name="credential">
                <input id="api_key" placeholder="Enter API key">
                <input type="hidden" name="csrf_token" value="hidden-csrf-value">
                <select id="tier" name="tier">
                  <option value="A">Tier A</option>
                  <option value="B">Tier B</option>
                </select>
                <input type="submit" name="save" value="Create customer">
              </form>
              <a href="/next?token=url-token-secret&amp;state=active"><span>Continue</span></a>
            </body></html>"""
        )

    def log_message(self, *args: object) -> None:
        return


class _CompilerFixtureProvider:
    def __init__(self, payload: dict) -> None:
        self.payload = payload

    async def complete(self, prompt: str) -> dict:
        assert "Acme" in prompt
        assert "pw-secret" not in prompt
        assert "cred-secret" not in prompt
        assert "key-secret" not in prompt
        return self.payload


def test_extension_npm_build_and_unit_tests() -> None:
    _ensure_built()
    npm = shutil.which("npm")
    if npm and (EXT_DIR / "node_modules").exists():
        result = subprocess.run([npm, "test"], cwd=EXT_DIR, capture_output=True, text=True)
        assert result.returncode == 0, result.stdout + result.stderr


def test_extension_content_script_redaction_and_selectors() -> None:
    _ensure_built()
    content_js = (DIST_DIR / "content.js").read_text(encoding="utf-8")

    async def exercise(origin: str) -> None:
        captured: list[dict] = []
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch()
            context = await browser.new_context()
            await context.expose_binding("__ext_send", lambda _src, msg: captured.append(msg))
            await context.add_init_script(
                """(() => {
                    window.chrome = {
                        runtime: {
                            sendMessage: (msg) => {
                                window.__ext_send(msg);
                                return Promise.resolve({ ok: true });
                            }
                        }
                    };
                })();"""
            )
            await context.add_init_script(script=content_js)
            page = await context.new_page()
            await page.goto(origin)
            await page.locator("#customer").fill("Acme")
            await page.locator("#password").fill("pw-secret")
            await page.locator("#credential").fill("cred-secret")
            await page.locator("#api_key").fill("key-secret")
            await page.locator("#tier").focus()
            await page.keyboard.press("ArrowDown")
            await page.get_by_role("button", name="Create customer", exact=True).click()
            await page.wait_for_load_state("domcontentloaded")

            # Verify every captured selector resolves uniquely on the source form
            await page.goto(origin)
            for msg in captured:
                event = msg["event"]
                sels = [Selector.model_validate(item) for item in event["selectors"]]
                loc = await _resolve_selector(page, sels, {}, actionable=True)
                assert await loc.count() == 1
            await browser.close()

        serialized = json.dumps(captured)
        assert "pw-secret" not in serialized
        assert "cred-secret" not in serialized
        assert "key-secret" not in serialized
        assert "hidden-csrf-value" not in serialized

        coalesced: list[dict] = []
        for msg in captured:
            ev = msg["event"]
            if (
                ev["kind"] == "fill"
                and coalesced
                and coalesced[-1]["kind"] == "fill"
                and coalesced[-1]["selectors"] == ev["selectors"]
            ):
                coalesced[-1] = ev
            else:
                coalesced.append(ev)

        kinds = [ev["kind"] for ev in coalesced]
        assert kinds == ["fill", "select", "click"]
        assert coalesced[0]["value"] == "Acme"
        assert coalesced[1]["value"] == "B"
        assert coalesced[2]["selectors"][0] == {"kind": "role", "value": "Create customer", "role": "button"}

        recording = {
            "version": "1",
            "id": "ext-test-1",
            "events": [
                {"kind": "navigate", "url": origin, "timestamp": 1, "context": {"navigation_source": "existing_tab"}},
                *coalesced,
            ],
        }
        compiled_payload = {
            "workflow": {
                "version": "1",
                "id": "ext-compiled",
                "name": "Create Customer",
                "objective": "Create a customer record",
                "parameters": {"customer": {"type": "string", "required": True, "min_length": 1}},
                "outputs": [],
                "preconditions": [],
                "postconditions": [],
                "evidence": ["extension capture"],
                "risk": "write",
                "review_required": True,
                "actions": [
                    {"id": "open_form", "kind": "navigate", "url": origin},
                    {
                        "id": "fill_customer",
                        "kind": "fill",
                        "selectors": coalesced[0]["selectors"],
                        "value": "${customer}",
                        "depends_on": ["open_form"],
                        "side_effect": False,
                    },
                    {
                        "id": "select_tier",
                        "kind": "select",
                        "selectors": coalesced[1]["selectors"],
                        "value": "B",
                        "depends_on": ["fill_customer"],
                        "side_effect": False,
                    },
                    {
                        "id": "submit_form",
                        "kind": "click",
                        "selectors": coalesced[2]["selectors"],
                        "depends_on": ["select_tier"],
                        "side_effect": True,
                    },
                ],
            },
            "decisions": [{"action_id": "fill_customer", "explanation": "Parameterize customer name."}],
            "warnings": [],
        }
        compilation = await compile_recording(recording, _CompilerFixtureProvider(compiled_payload))
        assert compilation.workflow.id == "ext-compiled"

    with ThreadingHTTPServer(("127.0.0.1", 0), _FixtureHandler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            asyncio.run(exercise(f"http://127.0.0.1:{server.server_port}"))
        finally:
            server.shutdown()
            thread.join(timeout=2)


def test_extension_does_not_record_without_host_permission() -> None:
    _ensure_built()

    async def exercise(origin: str) -> None:
        with tempfile.TemporaryDirectory() as profile_dir:
            async with async_playwright() as playwright:
                context = await playwright.chromium.launch_persistent_context(
                    profile_dir,
                    headless=False,
                    ignore_default_args=["--disable-extensions"],
                    args=[
                        "--headless=new",
                        f"--disable-extensions-except={DIST_DIR}",
                        f"--load-extension={DIST_DIR}",
                        "--no-sandbox",
                    ],
                )
                try:
                    sw = context.service_workers[0] if context.service_workers else await context.wait_for_event("serviceworker")
                    page = context.pages[0] if context.pages else await context.new_page()
                    await page.goto(origin)
                    tab_info = None
                    for _ in range(40):
                        tab_info = await sw.evaluate(
                            """async (url) => {
                                if (!chrome || !chrome.tabs) return null;
                                const tabs = await chrome.tabs.query({ active: true, currentWindow: true });
                                const tab = tabs.find(t => t.url === url) || tabs[0];
                                try {
                                    const res = await chrome.runtime.sendMessage({ type: 'start', url: tab.url, tabId: tab.id });
                                    return { res };
                                } catch (e) {
                                    return { error: String(e) };
                                }
                            }""",
                            origin,
                        )
                        if tab_info is not None:
                            break
                        await asyncio.sleep(0.05)
                    # Calling chrome.permissions.contains in background refuses start when ungranted.
                    has_perm = await sw.evaluate(
                        f"async () => await chrome.permissions.contains({{ origins: ['{origin}/*'] }})"
                    )
                    assert has_perm is False
                    await page.locator("#customer").fill("Unpermitted")
                    storage = await sw.evaluate("async () => await chrome.storage.local.get(null)")
                    assert not storage.get("active")
                    assert not storage.get("recording")
                    assert tab_info is not None
                finally:
                    await context.close()

    with ThreadingHTTPServer(("127.0.0.1", 0), _FixtureHandler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            asyncio.run(exercise(f"http://127.0.0.1:{server.server_port}"))
        finally:
            server.shutdown()
            thread.join(timeout=2)
