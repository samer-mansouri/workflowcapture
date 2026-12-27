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
