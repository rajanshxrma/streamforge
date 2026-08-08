"""Pure-function unit tests for WebVTT scrubbing-preview generation."""

from streamforge.thumbnails import INTERVAL_S, TILE_COLS, THUMB_H, THUMB_W, _format_ts, build_vtt


def test_format_ts_basic():
    assert _format_ts(0) == "00:00:00.000"
    assert _format_ts(5) == "00:00:05.000"
    assert _format_ts(65.5) == "00:01:05.500"
    assert _format_ts(3661.25) == "01:01:01.250"


def test_build_vtt_starts_with_webvtt_header():
    text = build_vtt(frame_count=3, duration_s=15.0)
    assert text.startswith("WEBVTT\n\n")


def test_build_vtt_cue_count_matches_frame_count():
    text = build_vtt(frame_count=10, duration_s=52.208333)
    # every cue is a timestamp line + an xywh line + a blank line
    cue_blocks = text.strip("\n").split("\n\n")
    assert len(cue_blocks) == 1 + 10  # header block + 10 cues


def test_build_vtt_cue_timing_is_contiguous_and_matches_interval():
    text = build_vtt(frame_count=4, duration_s=20.0, interval_s=5)
    lines = [l for l in text.splitlines() if "-->" in l]
    assert lines == [
        "00:00:00.000 --> 00:00:05.000",
        "00:00:05.000 --> 00:00:10.000",
        "00:00:10.000 --> 00:00:15.000",
        "00:00:15.000 --> 00:00:20.000",
    ]


def test_build_vtt_last_cue_clips_to_real_duration():
    # 10 frames at 5s but a real duration of 52.2s (not an exact multiple of 5) --
    # the real committed report's actual shape (see data/README.md).
    text = build_vtt(frame_count=10, duration_s=52.208333, interval_s=5)
    lines = [l for l in text.splitlines() if "-->" in l]
    assert lines[-1] == "00:00:45.000 --> 00:00:50.000"  # last frame does NOT overrun duration
    # but if duration were shorter than the grid interval, it should clip:
    text2 = build_vtt(frame_count=2, duration_s=7.0, interval_s=5)
    lines2 = [l for l in text2.splitlines() if "-->" in l]
    assert lines2[-1] == "00:00:05.000 --> 00:00:07.000"


def test_build_vtt_xywh_matches_tile_grid_positions():
    text = build_vtt(frame_count=TILE_COLS + 2, duration_s=100.0, interval_s=INTERVAL_S)
    xywh_lines = [l for l in text.splitlines() if l.startswith("sprite.jpg#xywh=")]
    # frame 0: col0,row0 -> 0,0 ; frame TILE_COLS-1: last col, row0 ; frame TILE_COLS: col0,row1
    assert xywh_lines[0] == f"sprite.jpg#xywh=0,0,{THUMB_W},{THUMB_H}"
    assert xywh_lines[TILE_COLS - 1] == f"sprite.jpg#xywh={(TILE_COLS - 1) * THUMB_W},0,{THUMB_W},{THUMB_H}"
    assert xywh_lines[TILE_COLS] == f"sprite.jpg#xywh=0,{THUMB_H},{THUMB_W},{THUMB_H}"


def test_build_vtt_zero_frames_is_just_the_header():
    text = build_vtt(frame_count=0, duration_s=10.0)
    assert text.strip() == "WEBVTT"
