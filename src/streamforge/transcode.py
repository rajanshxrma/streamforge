"""The multi-bitrate transcode ladder.

Encodes a source clip into four renditions exactly once each, as fragmented MP4
"essence" files. HLS and DASH packaging (`package_hls.py`, `package_dash.py`) both
remux this same essence with `-c copy` -- no second encode pass per container.

GOP size is pinned to 48 frames (2.0s at the source's 24fps) via
`-g 48 -keyint_min 48 -sc_threshold 0`, matched exactly to the 2-second segment
duration used by both packagers. This is a real correctness constraint, not an
arbitrary tuning choice: HLS and DASH can only cut a new segment at an IDR frame,
so if GOP size and segment duration drift apart, segment boundaries stop landing on
keyframes and players either duplicate/skip frames at the boundary or refuse to
switch renditions cleanly there. `-sc_threshold 0` disables libx264's scene-cut
detection, which would otherwise insert extra keyframes and break the fixed 48-frame
cadence.
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from math import gcd
from pathlib import Path

SOURCE_ASPECT = (16, 9)  # sintel_trailer-1080p.mp4 is exactly 1920x1080

GOP_SIZE = 48  # frames; 2.0s at 24fps, matched to SEGMENT_DURATION below
SEGMENT_DURATION = 2  # seconds, used by package_hls.py and package_dash.py
AUDIO_SAMPLE_RATE = 48000


@dataclass(frozen=True)
class Rendition:
    name: str
    width: int
    height: int
    video_kbps: int
    audio_kbps: int

    @property
    def maxrate_kbps(self) -> int:
        # 7% headroom over target bitrate, a conventional CBR-ish VBV margin
        return round(self.video_kbps * 1.07)

    @property
    def bufsize_kbps(self) -> int:
        return self.video_kbps * 2

    @property
    def sar(self) -> tuple[int, int]:
        """Sample aspect ratio that corrects this rendition's pixel dimensions back
        to the source's exact 16:9 display aspect ratio.

        `scale=-2:{h}` rounds width to the nearest even integer, which is exact for
        720p/1080p (1280x720 and 1920x1080 are both precisely 16:9) but not for
        240p/480p: 426x240 and 854x480 are the universal "240p"/"480p" pixel
        dimensions (same ones YouTube and everyone else use) yet neither is
        *exactly* 16:9 -- 426x240's true ratio is 71:40, not 16:9. ffmpeg's `-f dash`
        muxer refuses to build one adaptation set out of representations whose
        display aspect ratios don't match ("Conflicting stream aspect ratios values
        in Adaptation Set"), which real-world DASH output for this exact ladder hits
        immediately. The fix used here is the standard one: declare a non-1:1 SAR
        that makes width*sar/height evaluate to exactly 16:9 for every rendition,
        without changing a single encoded pixel -- the same mechanism broadcast and
        anamorphic content has always used to declare "these stored pixels aren't
        square, display them wider/narrower than they're stored."
        """
        num = SOURCE_ASPECT[0] * self.height
        den = SOURCE_ASPECT[1] * self.width
        g = gcd(num, den)
        return num // g, den // g


# The four-rung ladder, low to high.
LADDER: tuple[Rendition, ...] = (
    Rendition(name="240p", width=426, height=240, video_kbps=400, audio_kbps=64),
    Rendition(name="480p", width=854, height=480, video_kbps=1000, audio_kbps=96),
    Rendition(name="720p", width=1280, height=720, video_kbps=2500, audio_kbps=128),
    Rendition(name="1080p", width=1920, height=1080, video_kbps=5000, audio_kbps=128),
)


def rendition_by_name(name: str) -> Rendition:
    for r in LADDER:
        if r.name == name:
            return r
    raise KeyError(f"no rendition named {name!r}; known: {[r.name for r in LADDER]}")


def build_encode_cmd(source: Path, rendition: Rendition, out_path: Path) -> list[str]:
    """Assemble the ffmpeg command for one rendition's encode-once pass.

    Scales with `-2:{h}` so the output width is always even (required by yuv420p)
    while preserving the source aspect ratio -- height is the ladder's control
    variable, width falls out of it.
    """
    sar_num, sar_den = rendition.sar
    # setsar's `sar` ratio parser defaults to max=100 for numerator/denominator --
    # too small to represent a ratio like 640/639, which silently collapses to 1:1
    # without raising an error. max=10000 is comfortably above any ratio this
    # ladder's four fixed resolutions can produce.
    return [
        "ffmpeg",
        "-y",
        "-i",
        str(source),
        "-vf",
        f"scale=-2:{rendition.height},setsar=sar={sar_num}/{sar_den}:max=10000",
        "-c:v",
        "libx264",
        "-profile:v",
        "high",
        "-preset",
        "veryfast",
        "-b:v",
        f"{rendition.video_kbps}k",
        "-maxrate",
        f"{rendition.maxrate_kbps}k",
        "-bufsize",
        f"{rendition.bufsize_kbps}k",
        "-g",
        str(GOP_SIZE),
        "-keyint_min",
        str(GOP_SIZE),
        "-sc_threshold",
        "0",
        "-c:a",
        "aac",
        "-b:a",
        f"{rendition.audio_kbps}k",
        "-ar",
        str(AUDIO_SAMPLE_RATE),
        "-movflags",
        "+frag_keyframe+empty_moov+default_base_moof",
        "-f",
        "mp4",
        str(out_path),
    ]


def encode_rendition(source: Path, rendition: Rendition, build_dir: Path) -> Path:
    """Encode one rendition's essence.mp4 into build_dir/{name}/essence.mp4."""
    out_dir = build_dir / rendition.name
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "essence.mp4"
    cmd = build_encode_cmd(source, rendition, out_path)
    subprocess.run(cmd, check=True, capture_output=True)
    return out_path


def encode_ladder(source: Path, build_dir: Path) -> dict[str, Path]:
    """Encode every rendition in LADDER. Returns {name: essence_path}."""
    return {r.name: encode_rendition(source, r, build_dir) for r in LADDER}


def probe_bitrate_bps(path: Path) -> int:
    """Measure a file's ACTUAL achieved bitrate via ffprobe, in bits/sec.

    Used for master.m3u8's BANDWIDTH field, which the HLS spec says should reflect
    real achieved throughput, not the target -b:v -- maxrate/bufsize headroom means
    the two can diverge, especially on a short, fast-moving clip like this one.
    """
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=bit_rate",
            "-of",
            "json",
            str(path),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    data = json.loads(result.stdout)
    return int(data["format"]["bit_rate"])
