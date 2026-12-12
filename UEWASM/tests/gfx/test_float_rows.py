"""Check synchronous D3D texture reads against real WebGPU copies in Edge."""

from pathlib import Path
import unittest

from playwright.sync_api import sync_playwright


class FloatRowTests(unittest.TestCase):
    def test_upload_copy_and_read(self):
        library = Path(__file__).resolve().parents[2] / "runtime/web/uew_webgpu.js"
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(
                channel="msedge", args=["--enable-unsafe-webgpu", "--ignore-gpu-blocklist"]
            )
            page = browser.new_page()
            page.route("http://localhost/float-rows", lambda route: route.fulfill(
                content_type="text/html", body="<canvas></canvas>"
            ))
            page.goto("http://localhost/float-rows")
            page.add_script_tag(content="var LibraryManager={library:{}}, mergeInto=Object.assign;\n"
                                + library.read_text(encoding="utf-8"))
            page.evaluate(TEST_ROWS)
            browser.close()


TEST_ROWS = """async () => {
    const api = LibraryManager.library;
    window.HEAPU8 = new Uint8Array(8192).fill(99);
    window.Module = { canvas: document.querySelector("canvas") };
    const check = (ok, msg) => { if (!ok) throw new Error(msg); };
    check(await api.uewg_init(300, 150, 0, 4096), "WebGPU device unavailable");
    const g = Module.uewg;
    g.device.pushErrorScope("validation");
    const texture = (rt = 0) => {
        window.UTF8ToString = () => JSON.stringify({
            w: 4, h: 1, d: 1, dim: "2d", mips: 1, format: "rgba32float", rt
        });
        return api.uewg_texture_create(0);
    };
    const copy = (src, dst, width = 4) =>
        api.uewg_copy_texture(src, 0, 0, 0, 0, 0, dst, 0, 0, 0, 0, 0, width, 1, 1);
    const read = (id, ptr) => api.uewg_readback_start(1, id, 0, 0, 4, 1, 1, ptr, 64, 64, 64, 1, 0);
    const finish = async ticket => {
        check(ticket > 0, "expected fallback to GPU");
        const deadline = performance.now() + 5000;
        while (!api.uewg_readback_done(ticket)) {
            check(performance.now() < deadline, "GPU readback timed out");
            await new Promise(resolve => setTimeout(resolve, 1));
        }
        api.uewg_readback_finish(ticket);
    };
    const src = texture(), dst = texture(), target = texture(1);
    check(read(src, 256) === 0 && !HEAPU8.slice(256, 320).some(Boolean), "initial data");
    HEAPU8.fill(55, 1024, 1088);
    api.uewg_texture_write(src, 0, 0, 0, 0, 4, 1, 1, 1024, 64, 1, 64);
    copy(src, dst);
    HEAPU8.fill(77, 1024, 1088);
    api.uewg_texture_copy_ring(1024, src, 0, 1, 0, 0, 1, 1, 1, 256, 1);
    check(read(src, 256) === 0 && HEAPU8[272] === 77 && HEAPU8[288] === 55, "partial upload");
    check(read(dst, 384) === 0 && HEAPU8.slice(384, 448).every(v => v === 55), "snapshot changed");
    g.flush(1088);
    HEAPU8.fill(88, 1024, 1088);
    api.uewg_texture_write(target, 0, 0, 0, 0, 4, 1, 1, 1024, 64, 1, 64);
    copy(target, dst);
    await finish(read(dst, 448));
    check(HEAPU8.slice(448, 512).every(v => v === 88), "GPU-written data");
    copy(src, dst, 2);
    await finish(read(dst, 512));
    check(HEAPU8[512] === 55 && HEAPU8[528] === 77 && HEAPU8[544] === 88, "partial copy");
    copy(src, dst);
    check(read(dst, 640) === 0 && HEAPU8[656] === 77, "full copy did not restore known data");
    api.uewg_release(dst);
    const fresh = texture();
    check(dst === fresh && read(fresh, 704) === 0 && HEAPU8[720] === 0, "reused resource ID");
    g.flush(0);
    const error = await g.device.popErrorScope();
    check(!error && !g.errors, error?.message || "GPU errors");
}"""


if __name__ == "__main__":
    unittest.main()
