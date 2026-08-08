# streamforge

[![ci](https://github.com/rajanshxrma/streamforge/actions/workflows/ci.yml/badge.svg)](https://github.com/rajanshxrma/streamforge/actions/workflows/ci.yml)

A VOD transcode pipeline -- a real 4-rendition ffmpeg ladder packaged into both HLS
and DASH from the same encoded essence, served through MinIO's S3-compatible API,
triggered by a real bucket-notification webhook -- measured end to end with a real
Playwright-driven hls.js player under CDP network throttling.

## Why This Exists

A video-on-demand pipeline has two halves that are easy to build separately and
easy to get subtly wrong together: the encode/package side (take one source file,
produce a bitrate ladder, wrap it in the segment/manifest formats real players
speak) and the delivery/measurement side (prove that ladder actually behaves
correctly under real network conditions, not just that the files exist).
`streamforge` builds both, end to end, on a real source clip: a real multi-bitrate
ffmpeg ladder encoded once per rendition, packaged into both HLS and DASH from
that same essence with cheap `-c copy` remuxes (not two separate encodes), pushed
through a real S3-event-notification-triggers-a-worker chain, and then actually
played back -- a real headless Chromium running a real, vendored hls.js, network-
throttled via Chrome DevTools Protocol -- to measure startup time, rebuffering,
and stall counts per rendition per throttle profile, rather than assuming the
ladder works because the encode step didn't error out.

## Data

The source clip is the official trailer for *Sintel*, the Blender
Foundation/Durian Open Movie Project's short film (CC BY 3.0) --
`sintel_trailer-1080p.mp4`, 52.2s, 1920x1080, H.264 ~2108kbps + AAC ~127kbps,
13.9 MiB. This is the standard real test asset the streaming-encoding world
actually reaches for (Mux, Bitmovin, and Wowza's own tutorials all use it), which
is exactly why it's used here instead of a synthetic stand-in.

It isn't committed to git (13.9 MiB binary) -- `data/README.md` documents the
exact download URL, sha256, and a real fetch complication worth naming plainly:
`download.blender.org` now sits behind a Cloudflare bot challenge that blocks
plain `curl`/`wget` regardless of `User-Agent`, so the file had to be fetched
through an actual browser session. **CI never attempts this download** -- see
[Limitations](#limitations--roadmap) for what CI runs against instead.

A real 5-second trim, stream-copied (not re-encoded) from the full trailer, is
committed at `tests/fixtures/sintel_trailer_5s.mp4` so unit/integration/CI tests
exercise real H.264+AAC footage without the full download.

## Quickstart

```bash
git clone https://github.com/rajanshxrma/streamforge.git
cd streamforge
uv sync
uv run playwright install chromium

# real source clip -- see Data section for the download URL/sha256
# place it at data/raw/sintel_trailer-1080p.mp4

docker compose up -d --build      # minio + minio-init + worker
uv run streamforge upload data/raw/sintel_trailer-1080p.mp4

# the upload fires MinIO's bucket-notification webhook -> worker transcodes,
# packages HLS + DASH, generates thumbnails, and uploads to packaged/{job_id}/.
# watch it happen:
docker compose logs -f worker

# once it's done (check `docker compose logs worker` for "uploaded N objects"),
# the packaged output is public-read straight off MinIO:
curl http://localhost:9000/packaged/{job_id}/master.m3u8

# run the full rendition x throttle-profile QoS matrix against it (~10-20 min):
uv run streamforge qos run \
    --master-url http://localhost:9000/packaged/{job_id}/master.m3u8 \
    --out results/report.json
```

## Results

All numbers below are exactly what's in the committed
[`results/report.json`](results/report.json) -- the full 4-rendition x
4-throttle-profile matrix (16 real Playwright + hls.js runs), measured against
the real 52.2s Sintel trailer packaged by this project's own worker.

| Rendition | Target kbps | unconstrained | fast (10Mbps/20ms) | slow (2.5Mbps/100ms) | constrained (1Mbps/200ms) |
|---|---:|---|---|---|---|
| 240p | 400 | startup 1028ms, 0% rebuffer, 0 stalls | startup 1014ms, 0% rebuffer, 0 stalls | startup 1063ms, 0% rebuffer, 0 stalls | startup 2613ms, 0% rebuffer, 0 stalls |
| 480p | 1000 | startup 315ms, 0% rebuffer, 0 stalls | startup 478ms, 0% rebuffer, 0 stalls | startup 1623ms, 0% rebuffer, 0 stalls | startup 7858ms, **24.5% rebuffer, 6 stalls** |
| 720p | 2500 | startup 340ms, 0% rebuffer, 0 stalls | startup 3070ms, 0% rebuffer, 0 stalls | startup 3092ms, **9.5% rebuffer, 5 stalls** | startup 7065ms, **55.7% rebuffer, 6 stalls** |
| 1080p | 5000 | startup 356ms, 0% rebuffer, 0 stalls | startup 1991ms, 0% rebuffer, 0 stalls | startup 6619ms, **48.4% rebuffer, 7 stalls** | startup 11784ms, **65.8% rebuffer, 4 stalls** |

The expected trend is there and real: every rendition's startup time and
rebuffer ratio get worse as available bandwidth drops, and under
`unconstrained`/`fast` all four renditions converge toward a near-zero-stall
floor regardless of bitrate.

**The honest finding: the stepwise hypothesis held, and the data shows exactly
where the step lands.** Line up each throttle profile's available bandwidth
against each rendition's target bitrate and the rebuffer ratio doesn't ramp up
smoothly with bitrate -- it stays at flat 0% for every rendition comfortably
under budget, then jumps sharply to a large non-zero value at the rendition
whose target bitrate is closest to (or just over) the available bandwidth, not
gradually across the ladder. Under `slow` (2.5Mbps), 480p (1000kbps, 40%
utilization) shows **zero** rebuffering while 720p (2500kbps, ~100%
utilization -- almost exactly the throttle ceiling) already shows real
rebuffering (9.5%, 5 stalls) even though its target bitrate technically still
"fits." Under `constrained` (1Mbps), the same shape repeats one rung down: 240p
(400kbps, 40% utilization) is clean at 0%, but 480p (1000kbps, exactly 100%
utilization) jumps straight to 24.5% with 6 stalls -- there's no rendition in
this fixed 4-point ladder that shows a small, partial rebuffer ratio at the
threshold; it's either ~0% comfortably under budget or a real double-digit
percentage right at/over it. That matches the buffer-headroom-absorbs-small-
overages mechanism the design doc predicted: hls.js's 2-second segments give
enough buffer slack to fully hide a rendition that fits, and no slack at all
once one doesn't. (With only 4 fixed rungs per profile this can't fully rule
out a steep-but-continuous curve in between -- there's no rendition sitting at,
say, 70% utilization to interpolate with -- but the two 40%-to-100% comparisons
above show a real, sharp discontinuity, not a gradual ramp.) Past that
threshold, growth slows down rather than continuing linearly: constrained's
720p-to-1080p step (250%->500% utilization) only adds 10 points of rebuffer
(55.7%->65.8%) versus the 480p-to-720p step's 31 points (100%->250%
utilization) -- consistent with rebuffer ratio saturating as it approaches its
1.0 ceiling rather than climbing indefinitely with utilization.

Every one of the 16 runs completed with no fatal hls.js error and the correct
rendition pinned (`level_index` 0-3 matching 240p-1080p in every row) --
confirmed directly in the committed report, not just assumed from the harness
not crashing.

Full report, all 16 rows including every raw `playing`/`waiting` event: [`results/report.json`](results/report.json).

**Encode once, package twice -- proven, not just claimed.**
`tests/integration/test_manifests_valid.py::test_hls_and_dash_essence_bytes_match`
demuxes HLS's and DASH's first segment for every rendition back to raw
elementary-stream bytes (Annex B H.264, ADTS AAC) and hashes them: identical
SHA-256 on both video and audio, for all four renditions, every run.

## How It Works

**Transcode ladder** (`src/streamforge/transcode.py`). Four renditions -- 240p
(400kbps), 480p (1000kbps), 720p (2500kbps), 1080p (5000kbps), each with tier-
matched AAC audio (64/96/128/128kbps) -- encoded once each with `libx264`
(software, not VideoToolbox: VideoToolbox is macOS-only and CI runs
`ubuntu-latest`, so this project standardizes on the encoder that actually runs
in both places). GOP is pinned to 48 frames -- exactly 2.0s at the source's 24fps
-- via `-g 48 -keyint_min 48 -sc_threshold 0`, matched precisely to the 2-second
HLS/DASH segment duration below: HLS and DASH can only cut a new segment at an
IDR frame, so segment duration and GOP size have to agree or segment boundaries
stop landing on keyframes.

**A real bug this exact ladder hits.** 426x240 and 854x480 are the universal
"240p"/"480p" pixel dimensions (same ones YouTube uses) but neither is *exactly*
16:9 -- 426x240's true ratio is 71:40. ffmpeg's `-f dash` muxer refuses to build
one adaptation set out of representations that disagree on display aspect ratio,
which this ladder hits immediately against the source's exact 1280x720/1920x1080
renditions. The fix (`Rendition.sar` in `transcode.py`) declares a corrective
sample aspect ratio per rendition so `width*sar/height` evaluates to exactly 16:9
everywhere, without touching a single encoded pixel -- the same mechanism
anamorphic/broadcast content has always used. (And `setsar`'s ratio parser
defaults to `max=100` for numerator/denominator, silently collapsing a ratio like
`640/639` back to `1:1` with no error -- `max=10000` fixes that too, a second real
gotcha found by actually running this pipeline rather than reading the docs.)

**HLS packaging** (`package_hls.py`). Each rendition's essence is remuxed with
`-c copy` into 2-second fMP4 segments. `master.m3u8` is hand-assembled with one
`#EXT-X-STREAM-INF` per rendition, and `BANDWIDTH` is set from the
ffprobe-measured *actual* essence bitrate, not the ladder's target `-b:v` -- a
real HLS-spec correctness detail, since `-maxrate`/`-bufsize` give libx264 room
to exceed the target and RFC 8216 defines `BANDWIDTH` as the real peak bitrate a
player will actually download.

**DASH packaging** (`package_dash.py`). One ffmpeg invocation, four essence
inputs, ffmpeg's native `-f dash` muxer -- still `-c copy`, still no re-encode,
just a different container/segment shape wrapped around the same bytes.

**Thumbnails** (`thumbnails.py`). `fps=1/5,scale=160:90,tile=5x3` against the
1080p essence produces one sprite frame every 5 seconds. The real 52.2s trailer
only yields 10 real frames (not the 11 a naive `duration // interval` would
predict -- ffmpeg's `fps` filter's actual edge-of-clip behavior doesn't match
that formula), so `thumbnails.py` measures the real frame count via a `showinfo`
probe pass rather than guessing, and the WebVTT cue count always matches exactly
what the sprite grid actually contains.

**Worker** (`worker.py`, the Lambda-equivalent). MinIO's bucket notification POSTs
to `/webhook` on every `uploads/*.mp4` PUT; the handler downloads the object,
runs the whole ladder -> HLS -> DASH -> thumbnails pipeline in a temp dir, and
uploads every artifact to `packaged/{job_id}/...`. It's synchronous -- one
request blocks until the job finishes -- a real, documented scaling limit, not an
oversight (see Limitations).

**QoS harness** (`qos/harness.py`). A real headless Chromium page
(`qos/player.html`) loads a real, vendored `hls.js` (v1.6.17, committed so CI is
hermetic and offline-safe) against the real packaged master manifest, pinned to
one rendition at a time (`hls.currentLevel`, ABR disabled) so every measurement
isolates one rung of the ladder. Network conditions are set via Chrome DevTools
Protocol's `Network.emulateNetworkConditions` -- the same mechanism Lighthouse
and WebPageTest use -- rather than `tc`/netem, specifically to avoid Docker
network-namespace fragility. Startup time is measured from `video.play()` to the
first `playing` event; rebuffer ratio sums post-startup `waiting`-to-`playing`
gaps over the measurement window's wall-clock; stall count is the number of
post-startup `waiting` events. Startup latency is deliberately excluded from the
rebuffer sum -- otherwise a slow-starting rendition reports the same underlying
delay twice, under two metric names.

## Limitations & Roadmap

- **CI never downloads the full trailer.** `download.blender.org` sits behind a
  Cloudflare bot challenge that blocks non-browser HTTP clients (see Data) --
  the download-via-`curl`-cached-by-`actions/cache` approach this project
  originally planned simply doesn't work against that host anymore. CI's
  unit/integration/e2e layers run entirely against the committed 5-second
  fixture clip instead; the full 16-row QoS matrix against the full 52s trailer
  (`results/report.json`) is generated locally/manually, the same
  lean-CI-layer-vs-full-local-run split `tensorlower` uses for its own
  `validate.py`.
- **QoS harness covers HLS only, not DASH.** Vendoring and driving `dash.js` too
  would roughly double the harness's surface area for the same measurement; DASH
  output is still produced and validated by manifest-structure and essence-match
  tests, just not QoS-measured.
- **Worker is synchronous and single-job-at-a-time.** A second upload arriving
  mid-job queues behind the first rather than running concurrently. A real
  deployment would hand jobs to a queue (SQS, Celery, anything) and return `202`
  immediately.
- **No CDN in front of MinIO.** `packaged/` is served straight off MinIO's own
  HTTP API (public-read bucket policy). That's fine for a local demo; a real
  deployment would put a CDN in front of it, not point players at the origin.
- **One source clip, one resolution ladder.** No adaptive source-resolution
  detection (a portrait or already-480p source would still get scaled "up" by
  this fixed ladder), and no audio-only or subtitle-track handling.

Natural next steps: a queue-backed worker for real concurrent job handling, a
CDN-fronted deployment target, and extending the QoS harness to DASH via a second
vendored player (dash.js) once the HLS-only measurement's value is proven out
further.

## Development

```bash
uv sync
uv run playwright install chromium --with-deps

uv run pytest tests/unit tests/integration -v   # fast, no docker needed

docker compose up -d --build
uv run pytest tests/e2e -v                       # real minio + worker + webhook
```

Three real test layers:
1. **Unit** (`tests/unit/`) -- pure functions (ladder math, VTT formatting,
   report schema), no ffmpeg, no browser, no network.
2. **Integration** (`tests/integration/`) -- real ffmpeg subprocess calls against
   the committed fixture clip, parsing the real m3u8/mpd manifests this
   project's own code produces and proving the HLS/DASH essence-byte-identity
   claim above.
3. **E2E** (`tests/e2e/`) -- a real `docker compose` stack: real upload, real
   MinIO bucket-notification webhook, real worker-run pipeline, real HTTP fetch
   of the packaged output, plus a reduced 1-rendition x 1-profile QoS smoke run.
   CI runs all three layers; the full 16-row matrix is a local/manual step (see
   Limitations).

## License

MIT -- see [LICENSE](LICENSE).
