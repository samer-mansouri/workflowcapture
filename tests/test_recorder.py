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


class _InlineEditorFixture(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        if self.path == "/next":
            body = b"<!doctype html><html><body><div>Next page</div></body></html>"
        else:
            body = b"""<!doctype html><html><body>
                <span id="already-visible">Already Shown</span>
                <div id="editor-form">
                  <label for="display-name">Display Name</label>
                  <input id="display-name">
                  <label for="contact-email">Contact Email</label>
                  <input id="contact-email">
                  <label for="short-code">Short Code</label>
                  <input id="short-code">
                  <label for="already-input">Already</label>
                  <input id="already-input">
                  <label for="secret-field">Password</label>
                  <input id="secret-field">
                  <span id="vault-label">Vault password</span><input id="vault" aria-labelledby="vault-label">
                  <div id="ce-box" contenteditable="true">Editable</div>
                  <button id="save-btn" type="button">Save</button>
                  <button id="nav-btn" type="button">Go Next</button>
                  <div id="form-error" role="alert" style="display:none"></div>
                </div>
                <div id="view-panel" style="display:none">
                  <div id="outer-wrap"><span id="view-name"></span></div>
                  <div data-view-cid="view397" data-name="email"><a id="mail-link"><span class="mail"></span></a></div>
                  <span id="view-short"></span>
                  <span id="view-secret"></span>
                  <div id="wrapped-with-input"><input type="hidden" value="x"><span id="nested-ok"></span></div>
                  <div id="deep-non-unique"></div>
                </div>
                <script>
                  document.getElementById('save-btn').addEventListener('click', () => {
                    const name = document.getElementById('display-name').value.trim();
                    const email = document.getElementById('contact-email').value.trim();
                    const shortVal = document.getElementById('short-code').value.trim();
                    const secretVal = document.getElementById('secret-field').value.trim();
                    const err = document.getElementById('form-error');
                    if (name === 'INVALID') {
                      err.innerHTML = 'Refused: <b>INVALID</b>';
                      err.style.display = 'block';
                      return;
                    }
                    err.style.display = 'none';
                    setTimeout(() => {
                      document.getElementById('editor-form').style.display = 'none';
                      document.getElementById('view-name').textContent = name;
                      const link = document.getElementById('mail-link');
                      link.removeAttribute('id');
                      link.setAttribute('data-address', email);
                      link.firstChild.setAttribute('data-address', email);
                      link.firstChild.textContent = email;
                      document.getElementById('view-short').textContent = shortVal;
                      document.getElementById('view-secret').textContent = secretVal;
                      document.getElementById('view-panel').style.display = 'block';
                    }, 30);
                  });
                  document.getElementById('nav-btn').addEventListener('click', () => {
                    location.href = '/next';
                  });
                </script>
            </body></html>"""
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


def test_observe_events_for_inline_save_rejected_save_already_visible_and_sensitive():
    async def exercise(origin: str):
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch()
            try:
                # 1. Rejected save keeps form with error -> emits no observe events.
                c1 = await browser.new_context()
                r1 = Recorder({origin}, allow_private_origins=True)
                await r1.start(c1)
                p1 = await c1.new_page()
                await p1.goto(origin)
                await p1.locator("#display-name").fill("INVALID")
                await p1.locator("#save-btn").click()
                await p1.wait_for_timeout(120)
                rejected_rec = await r1.stop()

                # 2. Valid save emits observe in fill order, skips <3 chars, sensitive, and already-displayed values.
                c2 = await browser.new_context()
                r2 = Recorder({origin}, allow_private_origins=True)
                await r2.start(c2)
                p2 = await c2.new_page()
                await p2.goto(origin)
                await p2.locator("#display-name").fill("  Alder   Labs  ")
                await p2.locator("#already-input").fill("Already Shown")
                await p2.locator("#short-code").fill("AB")
                await p2.locator("#secret-field").fill("SecretVal99")
                await p2.locator("#vault").fill("SecretVal99")
                await p2.locator("#contact-email").fill("ops@alder.test")
                await p2.locator("#save-btn").click()
                await p2.wait_for_timeout(120)
                valid_rec = await r2.stop()

                # 3. Navigation clears observer and keeps navigation_source="ui".
                c3 = await browser.new_context()
                r3 = Recorder({origin}, allow_private_origins=True)
                await r3.start(c3)
                p3 = await c3.new_page()
                await p3.goto(origin)
                await p3.locator("#display-name").fill("Beta Corp")
                await p3.locator("#nav-btn").click()
                await p3.wait_for_url(f"{origin}/next")
                nav_rec = await r3.stop()
                return rejected_rec, valid_rec, nav_rec
            finally:
                await browser.close()

    with ThreadingHTTPServer(("127.0.0.1", 0), _InlineEditorFixture) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            origin = f"http://127.0.0.1:{server.server_port}"
            rejected_rec, valid_rec, nav_rec = asyncio.run(exercise(origin))
        finally:
            server.shutdown()
            thread.join()

    assert [e for e in rejected_rec["events"] if e["kind"] == "observe"] == []

    observes = [e for e in valid_rec["events"] if e["kind"] == "observe"]
    assert [(e["value"], e["selectors"]) for e in observes] == [
        ("Alder Labs", [{"kind": "css", "value": "#view-name"}]),
        # Neither the saved value nor a generated view id may end up in the selector.
        ("ops@alder.test", [{"kind": "css", "value": 'div[data-name="email"]'}]),
    ]
    assert all(e["url"] == f"{origin}/" for e in observes)
    assert "SecretVal99" not in repr(valid_rec)

    assert [e["kind"] for e in nav_rec["events"]] == ["navigate", "fill", "click", "navigate"]
    assert nav_rec["events"][-1]["context"] == {"navigation_source": "ui"}


class _ObserveRulesFixture(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        body = b"""<!doctype html><html><body>
            <label for="f1">F1</label><input id="f1">
            <label for="f2">F2</label><input id="f2">
            <label for="f3">F3</label><input id="f3">
            <label for="f4">F4</label><input id="f4">
            <label for="f5">F5</label><input id="f5">
            <label for="f6">F6</label><input id="f6">
            <label for="f7">F7</label><input id="f7">
            <button id="apply" type="button">Apply</button>
            <div id="out" style="display:none">
              <div id="s1"></div><div id="s2"></div><div id="s3"></div>
              <div id="s4"></div><div id="s5"></div><div id="s6"></div>
              <div id="deep-root"></div>
            </div>
            <script>
              const branch = (txt) => {
                let html = '<span>' + txt + '</span>';
                for (let i = 0; i < 22; i++) html = '<div>' + html + '</div>';
                return html;
              };
              document.getElementById('apply').addEventListener('click', () => {
                for (let i = 1; i <= 6; i++) {
                  document.getElementById('s' + i).textContent = document.getElementById('f' + i).value;
                }
                const v7 = document.getElementById('f7').value;
                document.getElementById('deep-root').innerHTML = branch(v7) + branch(v7);
                document.getElementById('out').style.display = 'block';
              });
            </script>
        </body></html>"""
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


def test_observe_caps_at_five_per_click_and_omits_non_unique_css():
    async def exercise(origin: str):
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch()
            try:
                context = await browser.new_context()
                recorder = Recorder({origin}, allow_private_origins=True)
                await recorder.start(context)
                page = await context.new_page()
                await page.goto(origin)
                for idx in range(1, 8):
                    await page.locator(f"#f{idx}").fill(f"Val{idx}")
                await page.locator("#apply").click()
                await page.wait_for_timeout(100)
                return await recorder.stop()
            finally:
                await browser.close()

    with ThreadingHTTPServer(("127.0.0.1", 0), _ObserveRulesFixture) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            recording = asyncio.run(exercise(f"http://127.0.0.1:{server.server_port}"))
        finally:
            server.shutdown()
            thread.join()

    observes = [e for e in recording["events"] if e["kind"] == "observe"]
    assert [e["value"] for e in observes] == ["Val1", "Val2", "Val3", "Val4", "Val5"]
    assert [e["selectors"][0]["value"] for e in observes] == ["#s1", "#s2", "#s3", "#s4", "#s5"]
