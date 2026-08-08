"""Integration test for the worker's own orchestration logic (`worker.py`),
exercising real ffmpeg subprocess calls end to end against the fixture clip --
but with the S3 download/upload calls monkeypatched to plain local file copies,
so this doesn't need MinIO/docker running. The real S3-backed path (real MinIO,
real webhook delivery) is covered by tests/e2e/test_full_pipeline_minio.py.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from streamforge import worker
from streamforge.transcode import LADDER

FIXTURE = Path(__file__).parent.parent / "fixtures" / "sintel_trailer_5s.mp4"


def test_parse_webhook_records_decodes_minio_event_shape():
    payload = {
        "Records": [
            {
                "s3": {
                    "bucket": {"name": "uploads"},
                    "object": {"key": "sintel_trailer-1080p.mp4"},
                }
            }
        ]
    }
    records = worker._parse_webhook_records(payload)
    assert records == [("uploads", "sintel_trailer-1080p.mp4")]


def test_parse_webhook_records_url_decodes_key():
    payload = {"Records": [{"s3": {"bucket": {"name": "uploads"}, "object": {"key": "my+clip%20name.mp4"}}}]}
    records = worker._parse_webhook_records(payload)
    assert records == [("uploads", "my clip name.mp4")]


def test_parse_webhook_records_empty_when_no_records():
    assert worker._parse_webhook_records({}) == []
    assert worker._parse_webhook_records({"Records": []}) == []


@pytest.fixture
def local_s3(tmp_path, monkeypatch):
    """A fake single-bucket-tree filesystem standing in for S3, so run_pipeline
    can be exercised without MinIO. Layout: tmp_path/{bucket}/{key...}.
    """
    root = tmp_path / "fake_s3"
    root.mkdir()
    (root / "uploads").mkdir()
    shutil.copy(FIXTURE, root / "uploads" / "clip.mp4")

    def fake_download(bucket, key, local_path, client=None):
        local_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(root / bucket / key, local_path)

    def fake_upload_dir(local_dir, bucket, prefix, client=None):
        dest = root / bucket / prefix
        shutil.copytree(local_dir, dest)
        return [str(p.relative_to(local_dir)) for p in local_dir.rglob("*") if p.is_file()]

    monkeypatch.setattr(worker, "download_file", fake_download)
    monkeypatch.setattr(worker, "upload_dir", fake_upload_dir)
    monkeypatch.setattr(worker, "get_s3_client", lambda: object())
    return root


def test_run_pipeline_produces_all_expected_artifacts(local_s3):
    prefix = worker.run_pipeline("uploads", "clip.mp4", job_id="testjob123")
    assert prefix == "testjob123"

    packaged = local_s3 / "packaged" / "testjob123"
    assert (packaged / "master.m3u8").exists()
    assert (packaged / "dash" / "master.mpd").exists()
    assert (packaged / "thumbs" / "sprite.jpg").exists()
    assert (packaged / "thumbs" / "thumbnails.vtt").exists()
    for r in LADDER:
        assert (packaged / r.name / "essence.mp4").exists()
        assert (packaged / r.name / "hls" / "stream.m3u8").exists()
        assert (packaged / r.name / "hls" / "init.mp4").exists()
