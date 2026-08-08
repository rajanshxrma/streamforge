"""End-to-end test: real docker-compose stack, real upload, real MinIO event
notification, real webhook-triggered transcode, real HTTP fetch of the packaged
output, plus a reduced 1-rendition x 1-profile QoS smoke run.

Needs `docker compose up -d` already running (see .github/workflows/ci.yml and
README Quickstart) -- this test doesn't start the stack itself, it drives it.
Skips itself entirely if MinIO isn't reachable, so a plain `uv run pytest`
without docker running still collects cleanly; CI's e2e job explicitly starts
docker compose first.

The FULL 16-row QoS matrix (results/report.json) is generated locally/manually
against the real 52s trailer, not in CI -- see README Limitations. This test's
QoS check is a single reduced run just to prove the harness works against a
live, webhook-packaged stream, the same lean-CI-layer-vs-full-local-run split
`tensorlower` uses for its own validate.py.
"""

from __future__ import annotations

import asyncio
import socket
import time
import uuid
from pathlib import Path

import httpx
import pytest

from streamforge.storage import PACKAGED_BUCKET, UPLOADS_BUCKET, get_s3_client, upload_file

FIXTURE = Path(__file__).parent.parent / "fixtures" / "sintel_trailer_5s.mp4"
ENDPOINT = "http://localhost:9000"


def _minio_reachable() -> bool:
    try:
        with socket.create_connection(("localhost", 9000), timeout=1):
            return True
    except OSError:
        return False


pytestmark = pytest.mark.skipif(
    not _minio_reachable(),
    reason="MinIO not reachable on localhost:9000 -- run `docker compose up -d` first",
)


def _existing_packaged_prefixes(client) -> set[str]:
    resp = client.list_objects_v2(Bucket=PACKAGED_BUCKET, Delimiter="/")
    return {p["Prefix"] for p in resp.get("CommonPrefixes", [])}


def _wait_for_new_job(client, before: set[str], timeout_s: float = 60.0) -> str:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        after = _existing_packaged_prefixes(client)
        new = after - before
        if new:
            return next(iter(new)).rstrip("/")
        time.sleep(1)
    raise TimeoutError("worker did not produce a new packaged/{job_id}/ prefix in time")


def _wait_for_object(url: str, timeout_s: float = 60.0) -> httpx.Response:
    """upload_dir() uploads objects one at a time in filename-sorted order, so a
    job's prefix can appear in MinIO's listing (the moment its first object
    lands) well before master.m3u8 itself -- master.m3u8 sorts after every
    rendition dir and dash/, but before thumbs/, in that walk. Poll the object
    itself rather than trusting prefix-appeared to mean "job done".
    """
    deadline = time.monotonic() + timeout_s
    last_resp = None
    while time.monotonic() < deadline:
        last_resp = httpx.get(url, timeout=10)
        if last_resp.status_code == 200:
            return last_resp
        time.sleep(1)
    raise TimeoutError(f"{url} never returned 200 (last: {last_resp.status_code if last_resp else 'no response'})")


def test_upload_triggers_webhook_and_produces_fetchable_packaged_output():
    client = get_s3_client(endpoint_url=ENDPOINT)
    before = _existing_packaged_prefixes(client)

    key = f"e2e-{uuid.uuid4().hex[:8]}.mp4"
    upload_file(FIXTURE, UPLOADS_BUCKET, key, client=client)

    job_id = _wait_for_new_job(client, before)

    master_url = f"{ENDPOINT}/packaged/{job_id}/master.m3u8"
    resp = _wait_for_object(master_url)
    assert resp.text.startswith("#EXTM3U")
    assert resp.text.count("#EXT-X-STREAM-INF:") == 4

    dash_resp = httpx.get(f"{ENDPOINT}/packaged/{job_id}/dash/master.mpd", timeout=10)
    assert dash_resp.status_code == 200
    assert b"MPD" in dash_resp.content

    vtt_resp = httpx.get(f"{ENDPOINT}/packaged/{job_id}/thumbs/thumbnails.vtt", timeout=10)
    assert vtt_resp.status_code == 200
    assert vtt_resp.text.startswith("WEBVTT")

    sprite_resp = httpx.get(f"{ENDPOINT}/packaged/{job_id}/thumbs/sprite.jpg", timeout=10)
    assert sprite_resp.status_code == 200
    assert sprite_resp.headers["content-type"].startswith("image/")

    # Reduced QoS smoke run: one rendition, one throttle profile, against the
    # real webhook-packaged live stream -- proves the harness works end to end
    # without paying for the full 16-row matrix in CI.
    from streamforge.qos.harness import run_matrix

    rows = asyncio.run(run_matrix(master_url, ["480p"], ["unconstrained"]))
    assert len(rows) == 1
    row = rows[0]
    assert row.error is None
    assert row.startup_ms is not None
    assert row.startup_ms >= 0
    assert row.stall_count >= 0
