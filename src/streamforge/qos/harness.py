"""Playwright + real hls.js QoS harness.

Drives a real headless Chromium page (`player.html`, with a vendored, committed
`hls.js`) against a real HLS master manifest, throttled via Chrome DevTools
Protocol's `Network.emulateNetworkConditions` -- the same mechanism Lighthouse and
WebPageTest use, chosen over `tc`/netem specifically because it's portable and
doesn't depend on Docker network-namespace plumbing.

Each run pins hls.js to exactly one rendition (ABR disabled) so every row in the
matrix measures one rung of the ladder in isolation, under one throttle profile,
for `min(playlist_duration, 45s)` of real wall-clock time.

**Startup time** = ms from calling `video.play()` to the first `playing` event.
**Rebuffer ratio** = sum of ms between a post-startup `waiting` and the next
`playing`, divided by the total measurement-window wall-clock ms. Startup latency
is deliberately excluded from the rebuffer sum -- otherwise a slow-starting
rendition would show inflated rebuffering for the same underlying cause reported
twice under two different metric names. If the run ends still stalled (a `waiting`
with no following `playing`), that partial stall is counted up to the end of the
measurement window rather than dropped.
**Stall count** = number of post-startup `waiting` events.
"""

from __future__ import annotations

import asyncio
import functools
import http.server
import threading
from dataclasses import dataclass, field
from pathlib import Path

from playwright.async_api import async_playwright

QOS_DIR = Path(__file__).parent
PLAYER_PATH = QOS_DIR / "player.html"

# name -> (download_kbps, latency_ms). None download/latency means "no override".
THROTTLE_PROFILES: dict[str, tuple[float | None, float | None]] = {
    "unconstrained": (None, None),
    "fast": (10_000, 20),
    "slow": (2_500, 100),
    "constrained": (1_000, 200),
}

MAX_PLAY_WINDOW_S = 45
RENDITION_HEIGHTS = {"240p": 240, "480p": 480, "720p": 720, "1080p": 1080}


@dataclass
class RunResult:
    rendition: str
    profile: str
    level_index: int
    duration_s: float
    play_window_s: float
    startup_ms: float | None
    rebuffer_ratio: float
    stall_count: int
    events: list[dict] = field(default_factory=list)
    error: str | None = None


class _StaticServer:
    """A tiny local HTTP server for qos/ (player.html + vendored hls.js), so
    the page has a real http:// origin -- MinIO's packaged bucket reflects
    CORS for any Origin (verified against the running dev stack), so a plain
    ThreadingHTTPServer on an ephemeral port is enough; no need to bundle the
    player page into the same origin as the packaged output.
    """

    def __init__(self, directory: Path):
        handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(directory))
        self._httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)

    @property
    def port(self) -> int:
        return self._httpd.server_address[1]

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()


def _throttle_to_cdp_params(download_kbps: float | None, latency_ms: float | None) -> dict:
    if download_kbps is None:
        return {"offline": False, "latency": 0, "downloadThroughput": -1, "uploadThroughput": -1}
    return {
        "offline": False,
        "latency": latency_ms or 0,
        "downloadThroughput": download_kbps * 1000 / 8,  # kbps -> bytes/sec
        "uploadThroughput": download_kbps * 1000 / 8,
    }


def _compute_metrics(events: list[dict], window_ms: float) -> tuple[float | None, float, int]:
    """From a chronological [{type, t}] event list (t = ms since video.play()),
    compute (startup_ms, rebuffer_ratio, stall_count). See module docstring for
    the exact definitions and the startup-vs-rebuffer exclusion rule.
    """
    if not events:
        return None, 0.0, 0

    first_playing = next((e for e in events if e["type"] == "playing"), None)
    if first_playing is None:
        # Never even started playing within the window -- total loss, not a
        # measurable startup time; report the whole window as unrecovered stall.
        return None, 1.0, 0

    startup_ms = first_playing["t"]
    post = [e for e in events if e["t"] >= first_playing["t"]]
    # Walk events after (and including) the first `playing`, pairing each
    # `waiting` with the next `playing`.
    rebuffer_ms = 0.0
    stall_count = 0
    pending_wait_t: float | None = None
    for e in post[1:]:
        if e["type"] == "waiting" and pending_wait_t is None:
            pending_wait_t = e["t"]
            stall_count += 1
        elif e["type"] == "playing" and pending_wait_t is not None:
            rebuffer_ms += e["t"] - pending_wait_t
            pending_wait_t = None
    if pending_wait_t is not None:
        # Still stalled when the measurement window ended -- right-censor at window end.
        rebuffer_ms += max(0.0, window_ms - pending_wait_t)

    rebuffer_ratio = rebuffer_ms / window_ms if window_ms > 0 else 0.0
    return startup_ms, rebuffer_ratio, stall_count


async def run_one(
    master_url: str,
    rendition: str,
    profile: str,
    browser,
) -> RunResult:
    height = RENDITION_HEIGHTS[rendition]
    download_kbps, latency_ms = THROTTLE_PROFILES[profile]

    server = _StaticServer(QOS_DIR)
    server.start()
    try:
        context = await browser.new_context()
        page = await context.new_page()

        events: list[dict] = []
        await page.expose_function("sfReportEvent", lambda t, ts: events.append({"type": t, "t": ts}))

        await page.goto(f"http://127.0.0.1:{server.port}/player.html")

        cdp = await context.new_cdp_session(page)
        await cdp.send("Network.enable")
        await cdp.send("Network.emulateNetworkConditions", _throttle_to_cdp_params(download_kbps, latency_ms))

        error = None
        level_index = -1
        duration_s = 0.0
        final_events: list[dict] = []
        window_ms = MAX_PLAY_WINDOW_S * 1000
        try:
            load_result = await page.evaluate(
                "([url, h]) => window.sfLoad(url, h)", [master_url, height]
            )
            level_index = load_result["levelIndex"]

            await page.evaluate("() => window.sfPlay()")

            try:
                await page.wait_for_function("() => window.video && !isNaN(video.duration) && video.duration > 0", timeout=10_000)
                duration_s = await page.evaluate("() => window.sfDuration()")
            except Exception:
                duration_s = 0.0

            play_window_s = min(duration_s, MAX_PLAY_WINDOW_S) if duration_s > 0 else MAX_PLAY_WINDOW_S
            await asyncio.sleep(play_window_s)

            # Read the JS-side event log and elapsed time back synchronously,
            # in the same realm `performance.now()` timestamps were taken in --
            # more reliable than trusting the expose_function bridge's async
            # delivery to have caught up with Python's sleep, which under
            # heavy CDP throttling it sometimes hasn't (a late in-flight
            # fragment can fire `waiting`/`playing` after Python's wall-clock
            # window has already elapsed).
            final_events, window_ms = await page.evaluate(
                "() => [window.sfEvents, performance.now() - window.sfPlayStartT]"
            )

            await page.evaluate("() => window.sfPause()")
        except Exception as exc:  # noqa: BLE001 -- a fatal hls.js/page error is a real result, not a crash
            error = str(exc)
            play_window_s = MAX_PLAY_WINDOW_S

        events = final_events or events
        startup_ms, rebuffer_ratio, stall_count = _compute_metrics(events, window_ms)
        # Report the *actual* measured elapsed wall-clock (which can run a bit
        # longer than the nominal target under heavy throttling -- the
        # page.evaluate round-trip itself queues up behind a busy, throttled
        # renderer), not the nominal target, so play_window_s always matches
        # what rebuffer_ratio was actually divided by.
        play_window_s = window_ms / 1000

        await context.close()
    finally:
        server.stop()

    return RunResult(
        rendition=rendition,
        profile=profile,
        level_index=level_index,
        duration_s=duration_s,
        play_window_s=play_window_s,
        startup_ms=startup_ms,
        rebuffer_ratio=rebuffer_ratio,
        stall_count=stall_count,
        events=events,
        error=error,
    )


async def run_matrix(master_url: str, renditions: list[str], profiles: list[str]) -> list[RunResult]:
    results: list[RunResult] = []
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(args=["--autoplay-policy=no-user-gesture-required"])
        try:
            for profile in profiles:
                for rendition in renditions:
                    result = await run_one(master_url, rendition, profile, browser)
                    results.append(result)
        finally:
            await browser.close()
    return results
