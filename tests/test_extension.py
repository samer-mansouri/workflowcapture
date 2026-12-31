import asyncio
import json
import re
import shutil
import subprocess
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from playwright.async_api import async_playwright

from workflowcapture.compiler import compile_recording
from workflowcapture.executor import _resolve_selector
from workflowcapture.recorder import _INIT_SCRIPT, Recorder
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


def _ext_module_bundle(*module_names: str, exports: str) -> str:
    parts: list[str] = []
    for name in module_names:
        src = (DIST_DIR / name).read_text(encoding="utf-8")
        src = re.sub(r"^import\s+[\s\S]*?from\s+['\"][^'\"]+['\"];\r?\n?", "", src, flags=re.MULTILINE)
        src = re.sub(r"^export\s*\{[^}]*\};\r?\n?", "", src, flags=re.MULTILINE)
        src = re.sub(r"^export\s+", "", src, flags=re.MULTILINE)
        parts.append(src)
    return f"(() => {{\n'use strict';\n{chr(10).join(parts)}\n{exports}\n}})();"


def test_extension_selector_and_url_parity_with_recorder() -> None:
    _ensure_built()
    ext_bundle = _ext_module_bundle(
        "urls.js",
        "selectors.js",
        exports="window.__ext_selectorFor = selectorFor; window.__ext_sanitizeUrl = sanitizeUrl;",
    )
    rec_script = _INIT_SCRIPT.replace(
        "const send =",
        "window.__rec_selectors = selectors;\n  const send =",
        1,
    )
    html = """<!doctype html>
    <html>
      <head>
        <style>
          .pua-before::before { content: "\\e001"; }
        </style>
      </head>
      <body>
        <button id="icon-pua" class="pua-before" aria-hidden="false"></button>
        <button id="icon-labelled" aria-label="Delete item"><svg><path d="M0 0"></path></svg></button>
        <a id="nested-link" href="#Account/view/123"><span>Open</span> <span>Account</span></a>
        <label for="customer_name">Customer name</label>
        <input id="customer_name" name="customer_name" type="text">
        <button id="aria-btn" aria-label="Close dialog">&times;</button>
        <button data-testid="row-action-only">Perform action</button>
        <input id="submit-btn" type="submit" value="Save changes">
        <div class="dup-group">
          <button>Duplicate</button>
          <button>Duplicate</button>
        </div>
        <div class="l1"><div class="l2"><div class="l3"><div class="l4"><div class="l5"><div class="l6"><button>Deep button</button></div></div></div></div></div></div>
        <input id="author" name="author" type="text">
        <input id="business_card" name="business_card" type="text">
        <input id="customer_code" name="customer_code" type="text">
        <input id="totp" name="totp" type="text">
        <input id="session_id" name="session_id" type="text">
        <input id="api_key" name="api_key" type="text">
      </body>
    </html>"""

    test_targets = [
        "#icon-pua",
        "#icon-labelled",
        "#nested-link",
        "#customer_name",
        "#aria-btn",
        '[data-testid="row-action-only"]',
        "#submit-btn",
        ".dup-group > button:nth-of-type(1)",
        ".dup-group > button:nth-of-type(2)",
        ".l6 > button",
        "#author",
        "#business_card",
        "#customer_code",
        "#totp",
        "#session_id",
        "#api_key",
    ]

    shared_urls = [
        "https://example.test/app#Account/view/123",
        "https://example.test/app#Account/token/secret-val/view",
        "https://example.test/app#Account/view?tab=1&token=secret",
        "https://example.test/app#access_token=abc&tab=info",
        "https://example.test/app#?code=oauth123&view=list",
        "https://example.test/app?code=oauth123&state=ok#home",
        "https://example.test/app?note=bearer%20abc.def&tab=1#sec",
        "https://example.test/app?note=-----BEGIN%20RSA%20PRIVATE%20KEY-----&tab=1",
        "https://example.test/app?customer_code=C100&session_date=2026-01-01#cards",
        "https://example.test/app?session_id=s123&totp=123456&pin=1234&otp=5678&sid=999&tab=1",
        "https://example.test/app#token/abc",
        "https://user:pass@example.test/app",
    ]

    async def exercise() -> None:
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch()
            page = await browser.new_page()
            await page.set_content(html)
            await page.add_script_tag(content=rec_script)
            await page.add_script_tag(content=ext_bundle)

            for target in test_targets:
                rec_sels, ext_sels = await page.evaluate(
                    """(sel) => {
                        const el = document.querySelector(sel);
                        return [window.__rec_selectors(el), window.__ext_selectorFor(el)];
                    }""",
                    target,
                )
                assert ext_sels == rec_sels, f"Selector mismatch for {target}: ext={ext_sels!r} rec={rec_sels!r}"
                if rec_sels:
                    css_sels = [s["value"] for s in ext_sels if s["kind"] == "css"]
                    for css in css_sels:
                        assert await page.locator(css).count() == 1, f"Non-unique CSS selector {css!r} for {target}"

            # Confirm role selector omitted for PUA glyph button
            pua_sels = await page.evaluate("() => window.__ext_selectorFor(document.querySelector('#icon-pua'))")
            assert not any(s["kind"] == "role" for s in pua_sels)

            # Confirm data-attribute-only element uses data-testid CSS selector
            data_sels = await page.evaluate(
                """() => window.__ext_selectorFor(document.querySelector('[data-testid="row-action-only"]'))"""
            )
            assert any(s["kind"] == "css" and "data-testid=" in s["value"] for s in data_sels)

            # Confirm URL sanitization matches the Python recorder
            recorder = Recorder({"https://example.test"})
            for raw_url in shared_urls:
                ext_url = await page.evaluate("(u) => window.__ext_sanitizeUrl(u)", raw_url)
                before_len = len(recorder._events)
                recorder._append("navigate", raw_url)
                rec_url = recorder._events[-1]["url"] if len(recorder._events) > before_len else None
                assert ext_url == rec_url, f"URL mismatch for {raw_url!r}: ext={ext_url!r} rec={rec_url!r}"

            await browser.close()

    asyncio.run(exercise())


def test_extension_observe_events() -> None:
    _ensure_built()
    content_js = (DIST_DIR / "content.js").read_text(encoding="utf-8")

    class _ObserveHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(
                b"""<!doctype html>
                <html><body>
                  <input id="f1" name="f1" type="text">
                  <input id="f2" name="f2" type="text">
                  <input id="f3" name="f3" type="text">
                  <input id="f4" name="f4" type="text">
                  <input id="f5" name="f5" type="text">
                  <input id="f6" name="f6" type="text">
                  <input id="short" name="short" type="text">
                  <input id="preexisting" name="preexisting" type="text">
                  <input id="token_field" name="token_field" type="text">
                  <div id="already-visible">Already Shown</div>
                  <div id="display-area"></div>
                  <div id="excluded">
                    <script type="text/plain" id="ex-script"></script>
                    <textarea id="ex-textarea"></textarea>
                    <select id="ex-select"><option id="ex-option"></option></select>
                    <div contenteditable="true" id="ex-edit"></div>
                    <div id="ex-with-input"><input type="hidden"></div>
                  </div>
                  <button id="save-inline" type="button">Save inline</button>
                  <button id="other-btn" type="button">Other</button>
                  <script>
                    document.getElementById('save-inline').addEventListener('click', () => {
                      const area = document.getElementById('display-area');
                      for (let i = 1; i <= 6; i++) {
                        const val = document.getElementById('f' + i).value;
                        if (!val) continue;
                        const wrap = document.createElement('div');
                        const inner = document.createElement('span');
                        if (i === 2) {
                          wrap.setAttribute('data-view-cid', 'view397');
                          wrap.className = 'saved-val-2';
                          inner.setAttribute('data-value', val);
                        } else {
                          inner.className = 'saved-val-' + i;
                        }
                        inner.textContent = val;
                        wrap.appendChild(inner);
                        area.appendChild(wrap);
                      }
                      const sh = document.getElementById('short').value;
                      if (sh) {
                        const el = document.createElement('span');
                        el.id = 'saved-short';
                        el.textContent = sh;
                        area.appendChild(el);
                      }
                      const tk = document.getElementById('token_field').value;
                      if (tk) {
                        const el = document.createElement('span');
                        el.id = 'saved-token';
                        el.textContent = tk;
                        area.appendChild(el);
                      }
                    });
                  </script>
                </body></html>"""
            )

        def log_message(self, *args: object) -> None:
            return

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

            # Fill 6 valid fields, 1 short, 1 preexisting, 1 sensitive.
            await page.locator("#f1").fill("First   Value")
            await page.locator("#f2").fill("Second Value")
            await page.locator("#f3").fill("Third Value")
            await page.locator("#f4").fill("Fourth Value")
            await page.locator("#f5").fill("Fifth Value")
            await page.locator("#f6").fill("Sixth Value")
            await page.locator("#short").fill("ab")
            await page.locator("#preexisting").fill("Already Shown")
            await page.locator("#token_field").fill("bearer secret-token")

            await page.locator("#save-inline").click()
            await page.wait_for_timeout(200)

            observes = [m["event"] for m in captured if m["event"]["kind"] == "observe"]
            # At most 5, in field-fill order, deepest element (span.saved-val-i), collapsed text.
            assert len(observes) == 5, observes
            assert [o["value"] for o in observes] == [
                "First Value",
                "Second Value",
                "Third Value",
                "Fourth Value",
                "Fifth Value",
            ]
            for i, obs in enumerate(observes, start=1):
                # The second value sits in an element whose own attributes repeat it, inside a generated view id.
                css = "div.saved-val-2:nth-of-type(2)" if i == 2 else f"span.saved-val-{i}"
                assert obs["selectors"] == [{"kind": "css", "value": css}]
                assert await page.locator(obs["selectors"][0]["value"]).count() == 1

            # An error message that repeats the value is not evidence of a save.
            captured.clear()
            await page.locator("#f1").fill("Only In Alert")
            await page.locator("#other-btn").click()
            await page.evaluate("""() => {
                const alert = document.createElement('div');
                alert.setAttribute('role', 'alert');
                alert.innerHTML = 'Refused: <b>Only In Alert</b>';
                document.body.appendChild(alert);
            }""")
            await page.wait_for_timeout(200)
            assert not any(m["event"]["kind"] == "observe" for m in captured)

            # Excluded containers must never produce observe events.
            captured.clear()
            await page.locator("#f1").fill("Excluded Val")
            await page.locator("#other-btn").click()
            await page.evaluate(
                """() => {
                    document.getElementById('ex-script').textContent = 'Excluded Val';
                    document.getElementById('ex-textarea').value = 'Excluded Val';
                    document.getElementById('ex-option').textContent = 'Excluded Val';
                    document.getElementById('ex-edit').textContent = 'Excluded Val';
                    document.getElementById('ex-with-input').appendChild(document.createTextNode('Excluded Val'));
                }"""
            )
            await page.wait_for_timeout(200)
            assert not any(m["event"]["kind"] == "observe" for m in captured)

            # Next recorded interaction stops pending observer.
            captured.clear()
            await page.locator("#f1").fill("Late Value")
            await page.locator("#other-btn").click()
            await page.evaluate(
                """() => {
                    setTimeout(() => {
                        const s = document.createElement('span');
                        s.id = 'late-span';
                        s.textContent = 'Late Value';
                        document.body.appendChild(s);
                    }, 120);
                }"""
            )
            await page.wait_for_timeout(30)
            await page.locator("#f2").fill("Cancels Observer")
            await page.wait_for_timeout(250)
            late_observes = [m["event"] for m in captured if m["event"]["kind"] == "observe"]
            assert not any(o["value"] == "Late Value" for o in late_observes)

            # Navigation cancels pending observer.
            captured.clear()
            await page.locator("#f1").fill("Nav Cancelled")
            await page.locator("#other-btn").click()
            await page.evaluate(
                """() => {
                    location.hash = '#moved';
                    const s = document.createElement('span');
                    s.id = 'nav-span';
                    s.textContent = 'Nav Cancelled';
                    document.body.appendChild(s);
                }"""
            )
            await page.wait_for_timeout(200)
            nav_observes = [m["event"] for m in captured if m["event"]["kind"] == "observe"]
            assert not nav_observes

            await browser.close()

    with ThreadingHTTPServer(("127.0.0.1", 0), _ObserveHandler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            asyncio.run(exercise(f"http://127.0.0.1:{server.server_port}"))
        finally:
            server.shutdown()
            thread.join(timeout=2)
