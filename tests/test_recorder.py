import asyncio
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from playwright.async_api import async_playwright

from workflowcapture.recorder import Recorder


class Fixture(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(b"""
            <label for="customer">Customer</label><input id="customer">
            <label for="credential">Password</label><input id="credential">
            <select id="tier"><option value="A">A</option><option value="B">B</option></select>
            <a href="/next?token=private-marker&amp;state=active">Continue</a>
        """)


def test_capture_and_redaction():
    async def exercise(origin):
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch()
            context = await browser.new_context()
            recorder = Recorder({origin}, allow_private_origins=True)
            await recorder.start(context)
            page = await context.new_page()
            await page.goto(origin)
            await page.locator("#customer").press_sequentially("Acme")
            await page.locator("#credential").fill("private-marker")
            await page.locator("#tier").focus()
            await page.keyboard.press("ArrowDown")
            await page.get_by_role("link", name="Continue").click()
            recording = await recorder.stop()
            second = await recorder.stop()
            await page.goto(origin)
            assert recording == second == await recorder.stop()
            await browser.close()
        assert [event["kind"] for event in recording["events"]] == [
            "navigate", "fill", "select", "click", "navigate"
        ]
        assert recording["events"][1]["value"] == "Acme"
        assert recording["events"][-1]["url"].endswith("/next?state=active")
        assert "private-marker" not in repr(recording)

    with ThreadingHTTPServer(("127.0.0.1", 0), Fixture) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            asyncio.run(exercise(f"http://127.0.0.1:{server.server_port}"))
        finally:
            server.shutdown()
            thread.join()


class _ReliabilityFixture(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(b"""<!doctype html><html><body>
            <style>
              .hidden { display: none; }
              .plus::before { content: "+ "; }
              .counter-css::before { content: counter(step); }
              .pua-icon { display: inline-block; }
              .pua-icon::before { content: "\\f1ad"; }
            </style>
            <span id="lbl-confirm">Confirm Save</span>
            <button id="btn-hidden" type="button"><span class="hidden">Secret</span>Save</button>
            <a id="link-plus" href="#Account/create"><span class="plus"></span><span>Create   Account</span></a>
            <button id="btn-labelledby" type="button" aria-labelledby="lbl-confirm">Ignored Text</button>
            <button id="btn-counter" type="button" class="counter-css">Proceed</button>
            <a id="link-pua" href="#Accounts"><span class="pua-icon"></span><span>Accounts</span></a>
            <div data-name="colA"><input class="fld" value=""></div>
            <div data-name="colB"><input class="fld" value=""></div>
            <div class="dup"><span><button class="same">Same</button></span></div>
            <div class="dup"><span><button class="same">Same</button></span></div>
            <div id="deep-dup-root"></div>
            <script>
              document.getElementById('link-plus').addEventListener('click', e => {
                e.preventDefault();
                location.hash = '#Account/create?token=SECRET_FRAG_TOK&tab=details';
              });
              const deepRoot = document.getElementById('deep-dup-root');
              const branch = () => {
                let html = '<button id="non-unique-id" class="deep-btn" type="button">DeepDup</button>';
                for (let i = 0; i < 22; i++) html = '<div>' + html + '</div>';
                return html;
              };
              deepRoot.innerHTML = branch() + branch();
            </script>
        </body></html>""")

    def log_message(self, *_args):
        pass


def test_recorder_accessible_names_unique_css_and_sanitized_fragments():
    async def exercise(origin: str):
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch()
            context = await browser.new_context()
            recorder = Recorder({origin}, allow_private_origins=True)
            await recorder.start(context)
            page = await context.new_page()
            await page.goto(f"{origin}/#Account?access_token=STRIP_HASH_TOK&state=ok")
            await page.locator("#btn-hidden").click()
            await page.locator("#btn-labelledby").click()
            await page.locator("#btn-counter").click()
            await page.locator("#link-pua").click()
            await page.locator('[data-name="colB"] input.fld').fill("ValB")
            await page.locator(".dup button.same").first.click()
            assert await page.get_by_role("link", name="+ Create Account", exact=True).count() == 1
            await page.locator("#link-plus").click()
            await page.wait_for_timeout(50)
            await page.locator("button.deep-btn").first.click()
            recording = await recorder.stop()
            await browser.close()
            return recording

    with ThreadingHTTPServer(("127.0.0.1", 0), _ReliabilityFixture) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            origin = f"http://127.0.0.1:{server.server_port}"
            recording = asyncio.run(exercise(origin))
        finally:
            server.shutdown()
            thread.join()

    events = recording["events"]
    # Hash-routed fragments kept with sensitive content stripped.
    assert events[0]["url"] == f"{origin}/#Account?state=ok"
    assert "STRIP_HASH_TOK" not in repr(recording)
    assert "SECRET_FRAG_TOK" not in repr(recording)
    nav_events = [e for e in events if e["kind"] == "navigate"]
    assert any(e["url"] == f"{origin}/#Account/create?tab=details" for e in nav_events)

    clicks = [e for e in events if e["kind"] == "click"]
    # Hidden span excluded from role accessible name.
    btn_hidden_roles = [s for s in clicks[0]["selectors"] if s["kind"] == "role"]
    assert btn_hidden_roles == [{"kind": "role", "role": "button", "value": "Save"}]
    # aria-labelledby honored.
    btn_lbl_roles = [s for s in clicks[1]["selectors"] if s["kind"] == "role"]
    assert btn_lbl_roles == [{"kind": "role", "role": "button", "value": "Confirm Save"}]
    # Non-literal CSS content (counter()) omits role rather than emitting a mismatched name.
    assert not any(s["kind"] == "role" for s in clicks[2]["selectors"])
    # Private-use icon glyph in AccName omits role while keeping clean text and unique css.
    assert not any(s["kind"] == "role" for s in clicks[3]["selectors"])
    assert any(s == {"kind": "text", "value": "Accounts"} for s in clicks[3]["selectors"])
    # Plus pseudo-element + collapsed whitespace matches Playwright AccName.
    link_plus_roles = [s for s in clicks[5]["selectors"] if s["kind"] == "role"]
    assert link_plus_roles == [{"kind": "role", "role": "link", "value": "+ Create Account"}]

    # Deep duplicate subtree (>20 levels) cannot produce a unique CSS selector, so css is omitted.
    deep_css = [s for s in clicks[6]["selectors"] if s["kind"] == "css"]
    assert deep_css == []
    assert any(s["kind"] == "role" and s["value"] == "DeepDup" for s in clicks[6]["selectors"])

    # Multi-column data-name CSS selector is verified unique.
    fills = [e for e in events if e["kind"] == "fill"]
    css_fills = [s["value"] for s in fills[0]["selectors"] if s["kind"] == "css"]
    assert len(css_fills) == 1 and "colB" in css_fills[0]

    # Duplicate sibling path gets disambiguated via :nth-of-type and verified unique.
    dup_css = [s["value"] for s in clicks[4]["selectors"] if s["kind"] == "css"]
    assert len(dup_css) == 1 and ":nth-of-type(" in dup_css[0]

    # Also verify Python-side fragment sanitization for implicit token hashes and path segments.
    rec = Recorder({"https://example.test"})
    rec._append("navigate", "https://example.test/#access_token=SECRET&state=ok")
    assert rec._events[-1]["url"] == "https://example.test/#state=ok"
    rec._append("navigate", "https://example.test/#/reset/token/SECRET_VAL")
    assert rec._events[-1]["url"] == "https://example.test/#/reset"
