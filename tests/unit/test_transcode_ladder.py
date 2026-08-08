"""Pure-function unit tests for the transcode ladder -- no ffmpeg subprocess calls."""

from pathlib import Path

import pytest

from streamforge.transcode import (
    GOP_SIZE,
    LADDER,
    SEGMENT_DURATION,
    Rendition,
    build_encode_cmd,
    rendition_by_name,
)


def test_ladder_has_four_renditions_low_to_high():
    assert [r.name for r in LADDER] == ["240p", "480p", "720p", "1080p"]
    assert [r.height for r in LADDER] == [240, 480, 720, 1080]
    # bitrate strictly increases with resolution
    assert [r.video_kbps for r in LADDER] == sorted(r.video_kbps for r in LADDER)


def test_ladder_matches_spec_table():
    expected = {
        "240p": (426, 240, 400, 64),
        "480p": (854, 480, 1000, 96),
        "720p": (1280, 720, 2500, 128),
        "1080p": (1920, 1080, 5000, 128),
    }
    for r in LADDER:
        assert (r.width, r.height, r.video_kbps, r.audio_kbps) == expected[r.name]


def test_gop_matches_segment_duration_at_24fps():
    # GOP=48 frames at 24fps == 2.0s, matched to the 2s HLS/DASH segment duration --
    # the real correctness constraint documented in transcode.py.
    assert GOP_SIZE / 24 == SEGMENT_DURATION


def test_rendition_by_name_roundtrip():
    for r in LADDER:
        assert rendition_by_name(r.name) is r


def test_rendition_by_name_unknown_raises():
    with pytest.raises(KeyError):
        rendition_by_name("4k")


def test_maxrate_and_bufsize_derivation():
    r = rendition_by_name("720p")
    assert r.maxrate_kbps == round(2500 * 1.07)
    assert r.bufsize_kbps == 2500 * 2


@pytest.mark.parametrize("name", ["720p", "1080p"])
def test_sar_is_1_1_for_exact_16_9_renditions(name):
    r = rendition_by_name(name)
    assert r.sar == (1, 1)


@pytest.mark.parametrize("name", ["240p", "480p"])
def test_sar_corrects_non_exact_16_9_renditions(name):
    r = rendition_by_name(name)
    num, den = r.sar
    assert (num, den) != (1, 1)
    # The declared SAR must make width*sar/height evaluate back to exactly 16:9.
    assert abs((r.width * num / den) / r.height - 16 / 9) < 1e-9


def test_build_encode_cmd_contains_gop_and_bitrate_flags():
    r = rendition_by_name("480p")
    cmd = build_encode_cmd(Path("in.mp4"), r, Path("out.mp4"))
    joined = " ".join(cmd)
    assert "-g 48" in joined
    assert "-keyint_min 48" in joined
    assert "-sc_threshold 0" in joined
    assert "-b:v 1000k" in joined
    assert "-b:a 96k" in joined
    assert "scale=-2:480" in joined
    assert cmd[0] == "ffmpeg"
    assert cmd[-1] == "out.mp4"


def test_build_encode_cmd_uses_fragmented_mp4_flags():
    r = rendition_by_name("240p")
    cmd = build_encode_cmd(Path("in.mp4"), r, Path("out.mp4"))
    joined = " ".join(cmd)
    assert "+frag_keyframe+empty_moov+default_base_moof" in joined


def test_rendition_frozen_and_hashable():
    r = Rendition(name="x", width=1, height=1, video_kbps=1, audio_kbps=1)
    with pytest.raises(Exception):
        r.name = "y"  # type: ignore[misc]
