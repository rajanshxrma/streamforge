# Source data

**File:** `sintel_trailer-1080p.mp4` — the official trailer for *Sintel*, Blender Foundation /
Durian Open Movie Project, licensed CC BY 3.0. This is the standard real test asset the
streaming-encoding world actually uses for tutorials and demos (Mux, Bitmovin, and Wowza's
own docs all reach for it), which is exactly why it's used here instead of a synthetic
stand-in.

**Canonical URL (current, as of this build):**
`https://download.blender.org/durian/trailer/sintel_trailer-1080p.mp4`

The task this project was built against named
`https://download.blender.org/demo/movies/Sintel/sintel_trailer-1080p.mp4` — that exact path
now 404s; Blender moved the file to `/durian/trailer/` at some point after that URL was
originally documented elsewhere. Both paths are noted here so this doesn't quietly go stale
twice.

**Fetch note — real friction worth naming, not hiding:** `download.blender.org` is now behind
a Cloudflare bot challenge that returns `403`/`cf-mitigated: challenge` to `curl`/`wget`
regardless of `User-Agent` — plain scripted HTTP can't get through it, only a real browser
session that executes Cloudflare's JS challenge can. The file was fetched by loading the URL
in an actual Chrome tab (which passes the challenge automatically) and saving the response.
**CI does not attempt this download** — see [Limitations](../README.md#limitations--roadmap)
for why the CI/test layers run entirely against the committed 5-second fixture below instead.

| Fact | Value |
|---|---|
| Size | 14,621,544 bytes (13.9 MiB) |
| SHA-256 | `34bbd52a4b89fdf63c8ace50b268da26653a59508288100cd3c23de276db7931` |
| Duration | 52.208333s |
| Video | H.264 (High profile), 1920x1080, 24 fps, ~2108 kbps |
| Audio | AAC-LC, 48kHz stereo, ~127 kbps |
| License | CC BY 3.0, Blender Foundation |

Not committed to git (13.9 MiB binary, and license terms require attribution rather than
redistribution-as-source-code) — place it at `data/raw/sintel_trailer-1080p.mp4` yourself to
run the full local pipeline (`docker compose up`, the transcode ladder, the full 16-run QoS
matrix). Everything under `tests/` and CI runs without it.

## Fixture clip

`tests/fixtures/sintel_trailer_5s.mp4` — a real 5-second trim of the file above
(`ffmpeg -t 5 -i sintel_trailer-1080p.mp4 -c copy`, stream-copied not re-encoded), committed
to the repo so unit/integration/CI tests exercise real H.264+AAC footage without needing the
full download.

| Fact | Value |
|---|---|
| Size | 1,317,743 bytes (1.26 MiB) |
| SHA-256 | `1b5fb73340b290ab2c742bc2dc7e3481103130b009b0345cd624263074e0bcf3` |
| Duration | 5.083333s |
| Video / Audio | identical codec parameters to the source (stream-copied, not re-encoded) |
