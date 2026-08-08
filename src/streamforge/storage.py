"""boto3 S3 client, pointed at MinIO by default.

This is the one substitution this project makes deliberately, and it's worth
stating plainly: `endpoint_url` is the only thing that changes to move this code
from local MinIO to real AWS S3. MinIO implements the same S3 API boto3 already
speaks, so nothing about the transcode/package/upload code above this module knows
or cares that it isn't talking to AWS -- swap `STREAMFORGE_S3_ENDPOINT` (or the
`endpoint_url` argument below) to a real AWS endpoint (or drop it entirely, since
boto3 defaults to AWS when no endpoint is given) and the same code runs unchanged
against a real bucket.
"""

from __future__ import annotations

import mimetypes
import os
from pathlib import Path

import boto3
from botocore.client import Config as BotoConfig

# boto3's upload_file/upload_dir don't guess Content-Type from the filename the
# way a real static file server would -- left alone, every object lands in S3/MinIO
# as generic `binary/octet-stream`, which is a real problem for content this project
# serves straight to a browser (HLS players, <img> thumbnails). mimetypes' stdlib
# table doesn't know `.m3u8`/`.mpd`/`.m4s`, so those three are added explicitly.
mimetypes.add_type("application/vnd.apple.mpegurl", ".m3u8")
mimetypes.add_type("application/dash+xml", ".mpd")
mimetypes.add_type("video/iso.segment", ".m4s")
mimetypes.add_type("text/vtt", ".vtt")

DEFAULT_ENDPOINT = os.environ.get("STREAMFORGE_S3_ENDPOINT", "http://localhost:9000")
DEFAULT_ACCESS_KEY = os.environ.get("STREAMFORGE_S3_ACCESS_KEY", "minioadmin")
DEFAULT_SECRET_KEY = os.environ.get("STREAMFORGE_S3_SECRET_KEY", "minioadmin")
DEFAULT_REGION = os.environ.get("STREAMFORGE_S3_REGION", "us-east-1")

UPLOADS_BUCKET = "uploads"
PACKAGED_BUCKET = "packaged"


def get_s3_client(
    endpoint_url: str = DEFAULT_ENDPOINT,
    access_key: str = DEFAULT_ACCESS_KEY,
    secret_key: str = DEFAULT_SECRET_KEY,
    region: str = DEFAULT_REGION,
):
    """A boto3 S3 client. Pointed at MinIO by default; point it at real AWS by
    passing endpoint_url=None (or a real regional S3 endpoint) and real credentials.
    """
    return boto3.client(
        "s3",
        endpoint_url=endpoint_url,
        aws_access_key_id=access_key,
        aws_secret_access_key=secret_key,
        region_name=region,
        config=BotoConfig(signature_version="s3v4"),
    )


def _guess_content_type(path: Path) -> str:
    content_type, _ = mimetypes.guess_type(path.name)
    return content_type or "application/octet-stream"


def upload_file(local_path: Path, bucket: str, key: str, client=None) -> None:
    client = client or get_s3_client()
    extra_args = {"ContentType": _guess_content_type(local_path)}
    client.upload_file(str(local_path), bucket, key, ExtraArgs=extra_args)


def download_file(bucket: str, key: str, local_path: Path, client=None) -> None:
    client = client or get_s3_client()
    local_path.parent.mkdir(parents=True, exist_ok=True)
    client.download_file(bucket, key, str(local_path))


def upload_dir(local_dir: Path, bucket: str, prefix: str, client=None) -> list[str]:
    """Upload every file under local_dir, preserving relative paths under prefix.
    Returns the list of uploaded keys.
    """
    client = client or get_s3_client()
    keys: list[str] = []
    for path in sorted(local_dir.rglob("*")):
        if path.is_file():
            rel = path.relative_to(local_dir).as_posix()
            key = f"{prefix}/{rel}"
            extra_args = {"ContentType": _guess_content_type(path)}
            client.upload_file(str(path), bucket, key, ExtraArgs=extra_args)
            keys.append(key)
    return keys
