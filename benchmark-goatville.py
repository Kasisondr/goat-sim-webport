"""Measure the full-resolution High preset in a local Goatville session."""

import argparse
import base64
import json
import math
import sys
import time
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from playwright.sync_api import sync_playwright


FRAME_COUNTERS = """() => ({
    time: performance.now(), frames: Module.uewPresents, draws: Module.uewg.draws,
    width: Module.canvas.width, height: Module.canvas.height
})"""


REGIONS = {
    'title': (480, 516, 320, 54),  # White prompt
    'menu': (10, 76, 120, 19),    # Play row
    'map': (444, 651, 134, 30),   # Green map confirmation button
    'score': (12, 10, 85, 36),
}


def visible(page, region):
    """Read a small part of the composited frame without modifying the game."""
    x, y, width, height = REGIONS[region]
    image = page.screenshot(clip={"x": x, "y": y, "width": width, "height": height})
    return page.evaluate("""async ([png, region]) => {
        const bytes = Uint8Array.from(atob(png), c => c.charCodeAt(0));
        const bitmap = await createImageBitmap(new Blob([bytes], {type: "image/png"}));
        const ctx = new OffscreenCanvas(bitmap.width, bitmap.height).getContext("2d");
        ctx.drawImage(bitmap, 0, 0);
        bitmap.close();
        const pixels = ctx.getImageData(0, 0, ctx.canvas.width, ctx.canvas.height).data;
        let green = 0, white = 0, button = 0;
        for (let i = 0; i < pixels.length; i += 4) {
            const r = pixels[i], g = pixels[i+1], b = pixels[i+2];
            if (g >= 190 && g - r >= 45 && g - b >= 55 && r > 90) green++;
            if (r >= 241 && g >= 241 && b >= 241) white++;
            if (r >= 70 && r <= 130 && g >= 140 && g <= 205 && b >= 45 && b <= 100 && g-r > 38) button++;
        }
        if (region === "title") return white > 2300;
        if (region === "menu") return button > 2000;
        if (region === "map") return button > 3000;
        return green >= 180;
    }""", [base64.b64encode(image).decode('ascii'), region])


def wait_for_control(page, region, timeout=90):
    deadline = time.monotonic() + timeout
    while not visible(page, region):
        if time.monotonic() >= deadline:
            raise TimeoutError(f"Could not confirm the {region} screen at 1280×720.")
        page.wait_for_timeout(500)
    print(f'Confirmed {region} screen.', file=sys.stderr, flush=True)


def press_in_menu(page, key, duration):
    page.keyboard.down(key)
    try:
        first = page.evaluate("Module.uewPresents")
        page.wait_for_timeout(duration)
        page.wait_for_function("n => Module.uewPresents > n", arg=first, timeout=30_000)
    finally:
        page.keyboard.up(key)


def wait_for_spawn(page, timeout=240):
    # Fetching the level and drawing the loading screen can precede spawn by
    # tens of seconds on a cold cache. Require the HUD across actual frames.
    deadline = time.monotonic() + timeout
    first = None
    while time.monotonic() < deadline:
        if visible(page, 'score'):
            frames = page.evaluate("Module.uewPresents")
            if first is None:
                first = frames
            elif frames - first >= 30:
                return
        else:
            first = None
        page.wait_for_timeout(1000)
    raise TimeoutError("Goatville's score display did not appear and stay visible for 30 frames.")


def run_benchmark(args):
    parts = urlsplit(args.url)
    query = dict(parse_qsl(parts.query))
    query['graphics'] = 'high'
    url = urlunsplit(parts._replace(query=urlencode(query)))
    faults = []
    asset_responses = set()

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel='msedge', args=['--enable-unsafe-webgpu', '--ignore-gpu-blocklist'])
        page = browser.new_page(viewport={'width': 1280, 'height': 720})
        page.on('pageerror', lambda error: faults.append(str(error)))
        page.on('console', lambda message: faults.append(message.text) if message.text.startswith('[trap]') else None)
        page.on('response', lambda response: asset_responses.add(urlsplit(response.url).path) if response.ok else None)
        print('Waiting for the High preset title screen in Edge...', file=sys.stderr, flush=True)
        page.goto(url, wait_until='domcontentloaded', timeout=120_000)
        page.wait_for_function('window.Module?.uewPresents >= 431 && Module.uewg?.renderPipelines?.size >= 100', timeout=180_000)
        wait_for_control(page, 'title', timeout=180)
        press_in_menu(page, 'Enter', 450)
        wait_for_control(page, 'menu')
        page.wait_for_timeout(1000)
        press_in_menu(page, 'Enter', 250)
        wait_for_control(page, 'map')
        page.wait_for_timeout(1000)
        for _ in range(3):
            press_in_menu(page, 'Tab', 130)
            page.wait_for_timeout(160)
        page.keyboard.press('Enter', delay=200)
        print('Waiting for Goatville to settle after the menu sequence...', file=sys.stderr, flush=True)
        page.wait_for_timeout(12_000)
        wait_for_spawn(page)
        print('Goatville HUD verified. Walking and jumping...', file=sys.stderr, flush=True)
        page.keyboard.press('w', delay=400)
        page.keyboard.press('Space', delay=180)
        page.wait_for_timeout(150)
        if args.screenshot:
            page.screenshot(path=args.screenshot)
        page.wait_for_timeout(3000)

        first = page.evaluate(FRAME_COUNTERS)
        previous = first
        samples = []
        for seconds in range(0, args.seconds, 5):
            page.wait_for_timeout(min(5, args.seconds - seconds) * 1000)
            current = page.evaluate(FRAME_COUNTERS)
            samples.append(1000 * (current['frames'] - previous['frames']) / (current['time'] - previous['time']))
            previous = current

        hud_at_end = visible(page, 'score')
        state = page.evaluate("""() => ({
            gpu_errors: Module.uewg.errors, errors: [...Module.uewg.errKinds],
            audio: Module.uewAudio?.ctx.state,
            high: Module.arguments.some(arg => arg.includes('GoatHighSystemSettings.ini')),
            file_cache_mib: Module.uewFiles.cacheBytes / 1048576,
            file_cache_limit_mib: Module.uewFiles.cacheMax / 1048576,
            map: new URL(Module.uewFiles.base + Module.uewFiles.lookup('/game/GoatGame/CookedPC/Maps/Level_01.goat').id, location.href).pathname
        })""")
        browser.close()

    frames = current['frames'] - first['frames']
    map_path = state.pop('map')
    return {
        'fps': 1000 * frames / (current['time'] - first['time']),
        'window_fps': samples,
        'draws_per_frame': (current['draws'] - first['draws']) / max(frames, 1),
        'width': current['width'], 'height': current['height'],
        'gameplay_hud': hud_at_end,
        'goatville_fetched': any(path == map_path or path.startswith(f'{map_path}.') for path in asset_responses),
        'faults': faults, **state,
    }


def check_result(results, min_fps):
    if (results['faults'] or results['gpu_errors'] or results['errors'] or results['audio'] != 'running' or not results['high']
        or (results['width'], results['height']) != (1280, 720) or not results['goatville_fetched'] or not results['gameplay_hud']
        or results['draws_per_frame'] <= 0):
        sys.exit('The run did not verify a full-resolution High gameplay sample with working audio.')
    if results['fps'] < min_fps:
        sys.exit(f"Measured {results['fps']:.2f} FPS, below the {min_fps:g} FPS target.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default='http://localhost:8081/')
    parser.add_argument('--seconds', type=int, default=30)
    parser.add_argument('--min-fps', type=float, default=60)
    parser.add_argument('--screenshot', type=Path)
    args = parser.parse_args()
    if args.seconds < 5 or not math.isfinite(args.min_fps) or args.min_fps < 0:
        parser.error('Use at least five seconds and a nonnegative FPS threshold.')
    results = run_benchmark(args)
    print(json.dumps(results, indent=2))
    check_result(results, args.min_fps)


if __name__ == '__main__':
    main()
