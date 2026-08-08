"""HLS packaging: fmp4 segment remux of each rendition's essence, plus a
hand-assembled master playlist.

Each rendition's `essence.mp4` (produced once by `transcode.py`) is remuxed with
`-c copy` into 2-second fMP4 segments -- no re-encode, just repackaging the same
encoded bytes into HLS's segment-plus-playlist container shape.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from streamforge.transcode import LADDER, SEGMENT_DURATION, Rendition, probe_bitrate_bps

MASTER_PLAYLIST_NAME = "master.m3u8"


def build_hls_remux_cmd(essence: Path, out_dir: Path) -> list[str]:
    return [
        "ffmpeg",
        "-y",
        "-i",
        str(essence),
        "-c",
        "copy",
        "-hls_time",
        str(SEGMENT_DURATION),
        "-hls_playlist_type",
        "vod",
        "-hls_segment_type",
        "fmp4",
        "-hls_fmp4_init_filename",
        "init.mp4",
        "-hls_segment_filename",
        str(out_dir / "%03d.m4s"),
        str(out_dir / "stream.m3u8"),
    ]


def package_rendition_hls(essence: Path, rendition_build_dir: Path) -> Path:
    """Remux one rendition's essence into build/{name}/hls/stream.m3u8 + segments."""
    hls_dir = rendition_build_dir / "hls"
    hls_dir.mkdir(parents=True, exist_ok=True)
    cmd = build_hls_remux_cmd(essence, hls_dir)
    subprocess.run(cmd, check=True, capture_output=True)
    return hls_dir / "stream.m3u8"


def package_ladder_hls(build_dir: Path) -> dict[str, Path]:
    """Package every rendition already encoded under build_dir/{name}/essence.mp4."""
    out = {}
    for r in LADDER:
        essence = build_dir / r.name / "essence.mp4"
        out[r.name] = package_rendition_hls(essence, build_dir / r.name)
    return out


def build_master_playlist(build_dir: Path, renditions: tuple[Rendition, ...] = LADDER) -> str:
    """Hand-assemble master.m3u8, one #EXT-X-STREAM-INF line per rendition.

    BANDWIDTH is set from the rendition's ACTUAL ffprobe-measured essence bitrate,
    not the ladder's target -b:v. This is a real HLS-spec correctness detail: RFC
    8216 defines BANDWIDTH as "the peak segment bit rate of the Variant Stream",
    and because -maxrate/-bufsize give libx264 headroom to exceed the target on
    hard-to-compress frames, target and achieved bitrate genuinely diverge -- a
    player doing ABR bandwidth estimation against a BANDWIDTH value that doesn't
    match what actually gets downloaded will make worse switching decisions.
    """
    lines = ["#EXTM3U", "#EXT-X-VERSION:7"]
    for r in renditions:
        essence = build_dir / r.name / "essence.mp4"
        actual_bps = probe_bitrate_bps(essence)
        lines.append(
            f"#EXT-X-STREAM-INF:BANDWIDTH={actual_bps},RESOLUTION={r.width}x{r.height}"
        )
        lines.append(f"{r.name}/hls/stream.m3u8")
    lines.append("")
    return "\n".join(lines)


def write_master_playlist(build_dir: Path, renditions: tuple[Rendition, ...] = LADDER) -> Path:
    content = build_master_playlist(build_dir, renditions)
    out_path = build_dir / MASTER_PLAYLIST_NAME
    out_path.write_text(content)
    return out_path
