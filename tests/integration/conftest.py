"""Shared fixture: run the real ffmpeg pipeline (ladder -> hls -> dash -> thumbnails)
against the committed 5-second fixture clip exactly once per test session, since
every integration test in this directory wants to inspect its output and a fresh
4-rendition encode per test would be needlessly slow.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from streamforge.package_dash import package_ladder_dash
from streamforge.package_hls import package_ladder_hls, write_master_playlist
from streamforge.thumbnails import generate_thumbnails
from streamforge.transcode import LADDER, encode_ladder

FIXTURE = Path(__file__).parent.parent / "fixtures" / "sintel_trailer_5s.mp4"


@pytest.fixture(scope="session")
def built_pipeline(tmp_path_factory) -> Path:
    build_dir = tmp_path_factory.mktemp("streamforge_build")
    encode_ladder(FIXTURE, build_dir)
    package_ladder_hls(build_dir)
    write_master_playlist(build_dir)
    package_ladder_dash(build_dir)
    generate_thumbnails(build_dir / "1080p" / "essence.mp4", build_dir / "thumbs")
    return build_dir


@pytest.fixture(scope="session")
def ladder():
    return LADDER
