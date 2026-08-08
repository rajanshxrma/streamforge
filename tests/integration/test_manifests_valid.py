"""Real-ffmpeg integration tests: parse the real m3u8/mpd manifests this project's
own pipeline produced, and prove the "encode once, package twice" claim by
demuxing HLS's and DASH's first segment for a rendition back to raw elementary
stream bytes and hashing them.
"""

from __future__ import annotations

import hashlib
import re
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from streamforge.transcode import LADDER

MPD_NS = {"m": "urn:mpeg:dash:schema:mpd:2011"}


# ---- HLS master.m3u8 ----------------------------------------------------


def test_master_playlist_has_one_stream_inf_per_rendition(built_pipeline):
    text = (built_pipeline / "master.m3u8").read_text()
    assert text.startswith("#EXTM3U\n")
    stream_infs = re.findall(r"#EXT-X-STREAM-INF:(.+)", text)
    assert len(stream_infs) == len(LADDER)


def test_master_playlist_bandwidth_is_positive_and_resolution_matches_ladder(built_pipeline):
    text = (built_pipeline / "master.m3u8").read_text()
    lines = text.splitlines()
    seen_resolutions = set()
    for i, line in enumerate(lines):
        if line.startswith("#EXT-X-STREAM-INF:"):
            bandwidth = int(re.search(r"BANDWIDTH=(\d+)", line).group(1))
            resolution = re.search(r"RESOLUTION=(\d+x\d+)", line).group(1)
            assert bandwidth > 0
            seen_resolutions.add(resolution)
            uri = lines[i + 1]
            assert (built_pipeline / uri).exists()
    expected = {f"{r.width}x{r.height}" for r in LADDER}
    assert seen_resolutions == expected


@pytest.mark.parametrize("rendition", [r.name for r in LADDER])
def test_rendition_hls_playlist_structure(built_pipeline, rendition):
    playlist = built_pipeline / rendition / "hls" / "stream.m3u8"
    text = playlist.read_text()
    assert "#EXT-X-PLAYLIST-TYPE:VOD" in text
    assert "#EXT-X-ENDLIST" in text
    assert '#EXT-X-MAP:URI="init.mp4"' in text
    segments = re.findall(r"^(?!#)(\S+\.m4s)$", text, re.MULTILINE)
    assert len(segments) >= 1
    for seg in segments:
        assert (playlist.parent / seg).exists()
    # every EXTINF should be <= 2.0s + a small tolerance, per -hls_time 2
    durations = [float(d) for d in re.findall(r"#EXTINF:([\d.]+),", text)]
    assert all(d <= 2.05 for d in durations)


# ---- DASH master.mpd -----------------------------------------------------


def test_dash_manifest_has_video_and_audio_adaptation_sets(built_pipeline):
    tree = ET.parse(built_pipeline / "dash" / "master.mpd")
    root = tree.getroot()
    adaptation_sets = root.findall(".//m:AdaptationSet", MPD_NS)
    content_types = {a.get("contentType") for a in adaptation_sets}
    assert content_types == {"video", "audio"}


def test_dash_manifest_has_one_representation_per_rendition_per_stream_type(built_pipeline):
    tree = ET.parse(built_pipeline / "dash" / "master.mpd")
    root = tree.getroot()
    video_set = next(a for a in root.findall(".//m:AdaptationSet", MPD_NS) if a.get("contentType") == "video")
    audio_set = next(a for a in root.findall(".//m:AdaptationSet", MPD_NS) if a.get("contentType") == "audio")
    video_reps = video_set.findall("m:Representation", MPD_NS)
    audio_reps = audio_set.findall("m:Representation", MPD_NS)
    assert len(video_reps) == len(LADDER)
    assert len(audio_reps) == len(LADDER)
    heights = sorted(int(r.get("height")) for r in video_reps)
    assert heights == sorted(r.height for r in LADDER)


def test_dash_video_representations_share_display_aspect_ratio(built_pipeline):
    """Regression test for the real bug hit while building this: 426x240/854x480
    aren't exactly 16:9, and ffmpeg's dash muxer refuses to mux an adaptation set
    whose representations disagree on display aspect ratio. transcode.py's
    Rendition.sar corrects this; assert every representation's declared
    width*sar/height lands on the same ratio ffmpeg accepted.
    """
    tree = ET.parse(built_pipeline / "dash" / "master.mpd")
    root = tree.getroot()
    video_set = next(a for a in root.findall(".//m:AdaptationSet", MPD_NS) if a.get("contentType") == "video")
    ratios = set()
    for rep in video_set.findall("m:Representation", MPD_NS):
        width, height = int(rep.get("width")), int(rep.get("height"))
        sar = rep.get("sar", "1:1")
        sar_num, sar_den = (int(x) for x in sar.split(":"))
        ratios.add(round((width * sar_num / sar_den) / height, 6))
    assert len(ratios) == 1
    assert abs(ratios.pop() - 16 / 9) < 1e-6


# ---- "encode once, package twice" byte-identity claim --------------------


def _extract_elementary_stream(combined_mp4: Path, stream_selector: str, is_video: bool) -> bytes:
    """Demux combined_mp4 (init segment + one media segment concatenated) down to
    raw elementary stream bytes for one track, ignoring container framing --
    Annex B h264 for video, ADTS AAC for audio.
    """
    if is_video:
        cmd = [
            "ffmpeg", "-v", "error", "-i", str(combined_mp4),
            "-map", stream_selector, "-c", "copy",
            "-bsf:v", "h264_mp4toannexb", "-f", "h264", "-",
        ]
    else:
        cmd = [
            "ffmpeg", "-v", "error", "-i", str(combined_mp4),
            "-map", stream_selector, "-c", "copy", "-f", "adts", "-",
        ]
    result = subprocess.run(cmd, check=True, capture_output=True)
    return result.stdout


def _first_video_and_audio_dash_stream_indices(mpd_path: Path) -> tuple[int, int, int]:
    """DASH representation ids in this project's output map 1:1 onto ffmpeg's own
    input stream index order (v0,a0,v1,a1,...), since package_dash.py maps all
    four essence inputs' streams straight through. Returns
    (rendition_ordinal, video_repr_id, audio_repr_id) for the first rendition.
    """
    tree = ET.parse(mpd_path)
    root = tree.getroot()
    video_set = next(a for a in root.findall(".//m:AdaptationSet", MPD_NS) if a.get("contentType") == "video")
    audio_set = next(a for a in root.findall(".//m:AdaptationSet", MPD_NS) if a.get("contentType") == "audio")
    video_id = int(video_set.findall("m:Representation", MPD_NS)[0].get("id"))
    audio_id = int(audio_set.findall("m:Representation", MPD_NS)[0].get("id"))
    return 0, video_id, audio_id


@pytest.mark.parametrize("rendition", [r.name for r in LADDER])
def test_hls_and_dash_essence_bytes_match(built_pipeline, rendition, tmp_path):
    """The checkable claim this project is built around: HLS and DASH package the
    SAME encoded essence with -c copy, so the codec payload bytes should be
    byte-identical once each container's framing is stripped away -- only the
    wrapper differs.
    """
    idx = [r.name for r in LADDER].index(rendition)

    # HLS side: rendition/hls/init.mp4 + first .m4s segment.
    hls_dir = built_pipeline / rendition / "hls"
    playlist = (hls_dir / "stream.m3u8").read_text()
    first_segment = re.search(r"^(?!#)(\S+\.m4s)$", playlist, re.MULTILINE).group(1)
    hls_combined = tmp_path / f"{rendition}_hls.mp4"
    hls_combined.write_bytes((hls_dir / "init.mp4").read_bytes() + (hls_dir / first_segment).read_bytes())

    # DASH side: this rendition's video+audio representation ids are 2*idx and
    # 2*idx+1 (ffmpeg's -map 0 -map 1 -map 2 -map 3 order: v,a per essence input).
    dash_dir = built_pipeline / "dash"
    video_repr_id = 2 * idx
    audio_repr_id = 2 * idx + 1
    dash_video_combined = tmp_path / f"{rendition}_dash_v.mp4"
    dash_video_combined.write_bytes(
        (dash_dir / f"init-stream{video_repr_id}.m4s").read_bytes()
        + (dash_dir / f"chunk-stream{video_repr_id}-00001.m4s").read_bytes()
    )
    dash_audio_combined = tmp_path / f"{rendition}_dash_a.mp4"
    dash_audio_combined.write_bytes(
        (dash_dir / f"init-stream{audio_repr_id}.m4s").read_bytes()
        + (dash_dir / f"chunk-stream{audio_repr_id}-00001.m4s").read_bytes()
    )

    hls_video_bytes = _extract_elementary_stream(hls_combined, "0:v", is_video=True)
    dash_video_bytes = _extract_elementary_stream(dash_video_combined, "0:v", is_video=True)
    assert hashlib.sha256(hls_video_bytes).hexdigest() == hashlib.sha256(dash_video_bytes).hexdigest()
    assert len(hls_video_bytes) > 0

    hls_audio_bytes = _extract_elementary_stream(hls_combined, "0:a", is_video=False)
    dash_audio_bytes = _extract_elementary_stream(dash_audio_combined, "0:a", is_video=False)
    assert hashlib.sha256(hls_audio_bytes).hexdigest() == hashlib.sha256(dash_audio_bytes).hexdigest()
    assert len(hls_audio_bytes) > 0
