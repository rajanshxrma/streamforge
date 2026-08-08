"""The transcode worker: a FastAPI service standing in for what a real deployment
would run as a Lambda triggered by an S3 event.

`POST /webhook` receives MinIO's S3-compatible bucket-notification payload (the
same shape as a real AWS S3->Lambda event), downloads the uploaded object from
`uploads`, runs the full pipeline (transcode ladder -> HLS -> DASH -> thumbnails)
in a temp directory, uploads every artifact to `packaged/{job_id}/...`, and cleans
up.

This handler is synchronous: one request blocks until the whole pipeline finishes,
so a second upload arriving mid-job queues behind it rather than running
concurrently. That's a real, documented scaling limit (see README Limitations), not
an oversight -- a production version would hand the job to a queue (SQS, Celery,
whatever) and return 202 immediately, exactly like a real Lambda-behind-S3-events
setup would need a queue in front of it once volume goes up.
"""

from __future__ import annotations

import logging
import tempfile
import urllib.parse
import uuid
from pathlib import Path

from fastapi import FastAPI, Request

from streamforge.package_dash import package_ladder_dash
from streamforge.package_hls import package_ladder_hls, write_master_playlist
from streamforge.storage import (
    PACKAGED_BUCKET,
    UPLOADS_BUCKET,
    download_file,
    get_s3_client,
    upload_dir,
)
from streamforge.thumbnails import generate_thumbnails
from streamforge.transcode import LADDER, encode_ladder

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("streamforge.worker")

app = FastAPI(title="streamforge worker")


def _parse_webhook_records(payload: dict) -> list[tuple[str, str]]:
    """Extract (bucket, key) pairs from a MinIO/S3-shaped event notification body.
    MinIO URL-encodes object keys the same way real S3 does; undo that here.
    """
    out = []
    for record in payload.get("Records", []):
        bucket = record["s3"]["bucket"]["name"]
        key = urllib.parse.unquote_plus(record["s3"]["object"]["key"])
        out.append((bucket, key))
    return out


def run_pipeline(bucket: str, key: str, job_id: str, s3_client=None) -> str:
    """Download, transcode, package, upload. Returns the packaged prefix."""
    s3_client = s3_client or get_s3_client()
    prefix = job_id

    with tempfile.TemporaryDirectory(prefix="streamforge_job_") as tmp:
        tmp_dir = Path(tmp)
        source = tmp_dir / "source.mp4"
        build_dir = tmp_dir / "build"
        build_dir.mkdir()

        logger.info("job %s: downloading s3://%s/%s", job_id, bucket, key)
        download_file(bucket, key, source, client=s3_client)

        logger.info("job %s: encoding %d renditions", job_id, len(LADDER))
        encode_ladder(source, build_dir)

        logger.info("job %s: packaging hls", job_id)
        package_ladder_hls(build_dir)
        write_master_playlist(build_dir)

        logger.info("job %s: packaging dash", job_id)
        package_ladder_dash(build_dir)

        logger.info("job %s: generating thumbnails", job_id)
        generate_thumbnails(build_dir / "1080p" / "essence.mp4", build_dir / "thumbs")

        logger.info("job %s: uploading packaged artifacts", job_id)
        keys = upload_dir(build_dir, PACKAGED_BUCKET, prefix, client=s3_client)
        logger.info("job %s: uploaded %d objects to %s/%s", job_id, len(keys), PACKAGED_BUCKET, prefix)

    return prefix


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.post("/webhook")
async def webhook(request: Request) -> dict:
    payload = await request.json()
    records = _parse_webhook_records(payload)
    if not records:
        return {"processed": 0, "jobs": []}

    jobs = []
    for bucket, key in records:
        if bucket != UPLOADS_BUCKET:
            logger.info("ignoring event from unexpected bucket %s", bucket)
            continue
        if not key.lower().endswith(".mp4"):
            logger.info("ignoring non-mp4 key %s", key)
            continue

        job_id = uuid.uuid4().hex[:12]
        logger.info("job %s: starting for s3://%s/%s", job_id, bucket, key)
        prefix = run_pipeline(bucket, key, job_id)
        jobs.append({"job_id": job_id, "source_key": key, "packaged_prefix": prefix})

    return {"processed": len(jobs), "jobs": jobs}
