"""DASH packaging: one ffmpeg invocation, four essence inputs, native dash muxer.

Unlike HLS (packaged per-rendition, four separate ffmpeg calls in package_hls.py),
ffmpeg's `-f dash` muxer takes all four renditions as inputs in a single pass and
emits one `master.mpd` plus per-rendition segment sets -- still `-c copy`, still no
re-encode, just a different packaging shape for the same essence files.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from streamforge.transcode import LADDER, SEGMENT_DURATION

DASH_MANIFEST_NAME = "master.mpd"


def build_dash_mux_cmd(essence_paths: list[Path], out_dir: Path) -> list[str]:
    cmd: list[str] = ["ffmpeg", "-y"]
    for p in essence_paths:
        cmd += ["-i", str(p)]

    n = len(essence_paths)
    for i in range(n):
        cmd += ["-map", str(i)]

    cmd += [
        "-c",
        "copy",
        "-f",
        "dash",
        "-seg_duration",
        str(SEGMENT_DURATION),
        "-use_template",
        "1",
        "-use_timeline",
        "1",
        "-adaptation_sets",
        "id=0,streams=v id=1,streams=a",
        str(out_dir / DASH_MANIFEST_NAME),
    ]
    return cmd


def package_ladder_dash(build_dir: Path) -> Path:
    """Mux every rendition's essence.mp4 into build_dir/dash/master.mpd in one pass."""
    essence_paths = [(build_dir / r.name / "essence.mp4").resolve() for r in LADDER]
    out_dir = (build_dir / "dash").resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    cmd = build_dash_mux_cmd(essence_paths, out_dir)
    subprocess.run(cmd, check=True, capture_output=True)
    return out_dir / DASH_MANIFEST_NAME
