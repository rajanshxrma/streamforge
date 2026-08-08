"""FFmpeg sprite-sheet thumbnails plus a WebVTT scrubbing-preview track.

One frame every `INTERVAL_S` seconds, tiled into a `TILE_COLS`x`TILE_ROWS` grid JPEG,
with a `thumbnails.vtt` cueing each interval to its `sprite.jpg#xywh=...` region --
the same media-fragment-URI convention hls.js and video.js use for scrub previews.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

INTERVAL_S = 5
TILE_COLS = 5
TILE_ROWS = 3
THUMB_W = 160
THUMB_H = 90

SPRITE_NAME = "sprite.jpg"
VTT_NAME = "thumbnails.vtt"

_PTS_TIME_RE = re.compile(r"pts_time:(?P<t>[0-9.]+)")


def probe_frame_count(source: Path, interval_s: int = INTERVAL_S) -> int:
    """Count how many frames `fps=1/{interval_s}` actually emits for this source.

    Not derived analytically from `duration // interval` -- ffmpeg's `fps` filter's
    real edge-of-clip behavior (whether a trailing partial window gets a frame)
    doesn't match a simple floor/ceil formula in practice, so this measures it by
    actually running the same filter the sprite command uses, via `showinfo`,
    rather than guessing and letting the VTT cue count silently drift from what the
    sprite grid actually contains.
    """
    cmd = [
        "ffmpeg",
        "-v",
        "info",
        "-i",
        str(source),
        "-vf",
        f"fps=1/{interval_s},showinfo",
        "-f",
        "null",
        "-",
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    return len(_PTS_TIME_RE.findall(result.stderr))


def build_sprite_cmd(essence: Path, out_path: Path) -> list[str]:
    return [
        "ffmpeg",
        "-y",
        "-i",
        str(essence),
        "-vf",
        f"fps=1/{INTERVAL_S},scale={THUMB_W}:{THUMB_H},tile={TILE_COLS}x{TILE_ROWS}",
        str(out_path),
    ]


def generate_sprite(essence: Path, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / SPRITE_NAME
    cmd = build_sprite_cmd(essence, out_path)
    subprocess.run(cmd, check=True, capture_output=True)
    return out_path


def _format_ts(seconds: float) -> str:
    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    secs = seconds % 60
    return f"{hours:02d}:{minutes:02d}:{secs:06.3f}"


def build_vtt(
    frame_count: int,
    duration_s: float,
    sprite_name: str = SPRITE_NAME,
    interval_s: int = INTERVAL_S,
    tile_cols: int = TILE_COLS,
    thumb_w: int = THUMB_W,
    thumb_h: int = THUMB_H,
) -> str:
    """Build WebVTT text with one cue per captured frame.

    Cue N covers [N*interval, min((N+1)*interval, duration_s)) and points at the
    sprite's (col, row) cell for frame N, using a `#xywh=` media fragment.
    """
    lines = ["WEBVTT", ""]
    for i in range(frame_count):
        start = i * interval_s
        end = min((i + 1) * interval_s, duration_s) if i == frame_count - 1 else (i + 1) * interval_s
        col = i % tile_cols
        row = i // tile_cols
        x, y = col * thumb_w, row * thumb_h
        lines.append(f"{_format_ts(start)} --> {_format_ts(end)}")
        lines.append(f"{sprite_name}#xywh={x},{y},{thumb_w},{thumb_h}")
        lines.append("")
    return "\n".join(lines)


def probe_duration_s(source: Path) -> float:
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "csv=p=0",
            str(source),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return float(result.stdout.strip())


def generate_thumbnails(essence: Path, out_dir: Path) -> tuple[Path, Path]:
    """Generate sprite.jpg + thumbnails.vtt for one source clip. Returns (sprite, vtt)."""
    sprite_path = generate_sprite(essence, out_dir)
    duration_s = probe_duration_s(essence)
    frame_count = probe_frame_count(essence)
    vtt_text = build_vtt(frame_count, duration_s)
    vtt_path = out_dir / VTT_NAME
    vtt_path.write_text(vtt_text)
    return sprite_path, vtt_path
