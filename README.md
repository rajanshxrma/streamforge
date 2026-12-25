# streamforge

Streamforge packages an MP4 into a four-rendition HLS and DASH ladder with seek thumbnails. Uploading to MinIO triggers the worker. A Chromium player measures startup and stalls against the artifacts it publishes.

## Playback at 1 Mbps

In the [recorded run](results/report.json), 240p played without stalls at 1 Mbps and 200 ms latency. At the same throttle, 480p had six stalls and spent 24.5% of the measurement window rebuffering. Its target video bitrate alone was 1 Mbps, before audio and segment bitrate variation.

| Rendition | Target video | Startup at 1 Mbps | Rebuffering | Stalls |
|---|---:|---:|---:|---:|
| 240p | 400 kbps | 2.61 s | 0% | 0 |
| 480p | 1,000 kbps | 7.86 s | 24.5% | 6 |
| 720p | 2,500 kbps | 7.07 s | 55.7% | 6 |
| 1080p | 5,000 kbps | 11.78 s | 65.8% | 4 |

At 2.5 Mbps and 100 ms, 480p played without stalls and 720p rebuffered for 9.5% of the window across five stalls. All four renditions played without stalls at 10 Mbps and 20 ms and under the unconstrained profile. The full report has 16 HLS sessions and raw player events for the 52-second *Sintel* trailer. All sessions pinned the requested rendition and completed without a fatal player error.

The harness pins a single rendition for each session and applies a fixed throttle via Chrome DevTools Protocol. Adaptive switching is outside this experiment. Startup ends at the first `playing` event. The rebuffer metric uses subsequent `waiting`-to-`playing` gaps and excludes startup. [Measurement code](src/streamforge/qos/harness.py)

## Package a clip and play it

From the repository root, with Python 3.11+, `uv` and Docker Compose available:

```bash
uv sync
uv run playwright install chromium
docker compose up -d --build
docker compose logs minio-init
```

Once `minio-init` logs `minio-init: done`, upload the committed clip or a source MP4 with the same 16:9, 24 fps assumptions.

```bash
uv run streamforge upload tests/fixtures/sintel_trailer_5s.mp4
docker compose logs -f worker
```

Copy the job ID from the worker's “uploaded … objects” log line. Replace `JOB_ID` below with that ID.

```bash
master_url=http://localhost:9000/packaged/JOB_ID/master.m3u8
curl "$master_url"
uv run streamforge qos run --master-url "$master_url" \
  --renditions 240p --profiles unconstrained --out /tmp/streamforge-smoke.json
```

For the full matrix, upload the 52-second trailer at `data/raw/sintel_trailer-1080p.mp4` and omit `--renditions` and `--profiles` from the QoS command. The full trailer and the committed five-second trim come from the Blender Foundation's *Sintel* project (CC BY 3.0). [Download and fixture provenance](data/README.md)

## What the worker publishes

An MP4 PUT in `uploads` calls the worker's `/webhook` through MinIO bucket notifications. The worker encodes each rendition once with FFmpeg/libx264, then stream-copies the encoded audio and video into HLS and DASH. The 48-frame GOP aligns keyframes with two-second segments on the 24 fps source. The encoder sets sample aspect ratios so all four renditions display at 16:9 and can share a DASH adaptation set. The HLS master uses FFprobe’s file-level achieved bitrate for `BANDWIDTH`, which is an approximation of peak segment bitrate. A sprite and WebVTT cues use the frame count emitted by FFmpeg so every cue points to an actual tile. [Architecture](docs/architecture.md) · [Worker](src/streamforge/worker.py)

The [packaging test](tests/integration/test_manifests_valid.py) compares the demuxed audio and video from the first HLS and DASH segment at every rendition. With FFmpeg and FFprobe on the host, run `uv run pytest tests/unit tests/integration -v`. With the Compose stack initialized and Playwright Chromium installed, run `uv run pytest tests/e2e -v` for the webhook, object retrieval and playback smoke test. [CI](.github/workflows/ci.yml)

<a id="limitations--roadmap"></a>

## Local deployment limits

The worker handles jobs synchronously, uses a fixed ladder for all sources, and publishes directly from a public-read local MinIO bucket. The QoS harness measures HLS playback. CI uses the committed five-second fixture, and the 16-session report comes from a local run against the full trailer.

[MIT license](LICENSE) · [Vendored hls.js attribution](src/streamforge/qos/vendor/NOTICE.md)

Found this useful? A star helps other people find the project.
