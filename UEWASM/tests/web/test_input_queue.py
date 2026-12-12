"""The browser input queue must preserve order across polls and memory growth."""

from pathlib import Path
import unittest

from playwright.sync_api import sync_playwright


class InputQueueTests(unittest.TestCase):
    def test_queued_input(self):
        library = Path(__file__).resolve().parents[2] / "runtime/web/uew_host.js"
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="msedge")
            for threaded in (True, False):
                with self.subTest(threaded=threaded):
                    page = browser.new_page()
                    page.route("http://localhost/input", lambda route: route.fulfill(
                        headers={"Cross-Origin-Opener-Policy": "same-origin",
                                 "Cross-Origin-Embedder-Policy": "require-corp"},
                        content_type="text/html", body="<canvas></canvas>"
                    ))
                    page.goto("http://localhost/input")
                    page.evaluate("""shared => {
                        window.Module = { canvas: document.querySelector("canvas") };
                        window.addToLibrary = value => { window.api = value; };
                        window.memory = new WebAssembly.Memory({initial: 1, maximum: 2, shared});
                        window.HEAP32 = new Int32Array(memory.buffer);
                    }""", threaded)
                    page.add_script_tag(content=library.read_text(encoding="utf-8"))
                    result = page.evaluate("""shared => {
                        const ready = shared ? 4 : 0;
                        const counts = [], events = [];
                        const count = () => counts.push(shared ? Atomics.load(HEAP32, 1) : Module.uewInput.length);
                        const key = type => window.dispatchEvent(new KeyboardEvent(type, {code: "KeyW", key: "w"}));
                        api.web_input_init(ready);
                        count();
                        key("keydown");
                        count();
                        memory.grow(1);
                        window.HEAP32 = new Int32Array(memory.buffer);
                        key("keyup");
                        count();
                        const next = () => {
                            if (!api.web_next_event(64)) return false;
                            events.push(Array.from(HEAP32.subarray(16, 18)));
                            count();
                            return true;
                        };
                        next();
                        Module.canvas.dispatchEvent(new MouseEvent("mousedown", {button: 2}));
                        count();
                        while (next()) {}
                        for (let i = 0; i < 1024; i++) {
                            if (api.web_next_event(64)) throw Error("duplicate event");
                        }
                        window.dispatchEvent(new MouseEvent("mouseup", {button: 2}));
                        count();
                        next();
                        return {events, counts};
                    }""", threaded)
                    self.assertEqual(result["counts"], [0, 2, 3, 2, 3, 2, 1, 0, 1, 0])
                    self.assertEqual(result["events"], [[1, 87], [3, 119], [2, 87], [5, 1], [5, 1]])
                    page.close()
            browser.close()


if __name__ == "__main__":
    unittest.main()
