# Architecture

```mermaid
flowchart LR
    subgraph Trigger
        CLI["streamforge upload<br/>(boto3 PUT)"]
    end

    subgraph MinIO ["MinIO (S3-compatible, local stand-in for AWS S3)"]
        Uploads[("uploads/ bucket")]
        Packaged[("packaged/ bucket<br/>public-read")]
        Notify["bucket notification<br/>PUT *.mp4 -> webhook"]
    end

    subgraph Worker ["worker (FastAPI, the Lambda-equivalent)"]
        Webhook["POST /webhook"]
        Download["download source<br/>from uploads/"]
        Ladder["transcode.py<br/>encode-once ladder<br/>240p/480p/720p/1080p"]
        HLS["package_hls.py<br/>-c copy remux"]
        DASH["package_dash.py<br/>-c copy remux"]
        Thumbs["thumbnails.py<br/>sprite + vtt"]
        Upload["upload_dir()<br/>-> packaged/{job_id}/"]
    end

    subgraph Consumers
        Browser["browser / player<br/>HTTP GET"]
        QoS["qos/harness.py<br/>Playwright + real hls.js<br/>CDP-throttled"]
    end

    CLI -->|PUT clip.mp4| Uploads
    Uploads -.->|event notification| Notify
    Notify -->|HTTP POST| Webhook
    Webhook --> Download --> Ladder
    Ladder -->|essence.mp4 x4, encoded once| HLS
    Ladder -->|essence.mp4 x4, encoded once| DASH
    Ladder -->|1080p essence.mp4| Thumbs
    HLS --> Upload
    DASH --> Upload
    Thumbs --> Upload
    Upload --> Packaged
    Packaged -->|GET master.m3u8, segments, sprite| Browser
    Packaged -->|GET master.m3u8| QoS
```

## The one substitution

MinIO stands in for real AWS S3. `storage.py`'s `get_s3_client()` takes an
`endpoint_url` (defaulting to MinIO's `http://minio:9000`); point it at a real
AWS regional endpoint (or drop it entirely) and every line of code above this
module runs unchanged, since MinIO implements the same S3 API boto3 already
speaks. See `data/README.md` and the README's Why This Exists for the full
reasoning.

## Encode once, package twice

`transcode.py` encodes each of the four renditions exactly once, into a
fragmented-MP4 "essence" file. `package_hls.py` and `package_dash.py` each remux
that same essence with ffmpeg's `-c copy` -- no second encode pass, just two
different container/segment shapes wrapped around identical codec bytes.
`tests/integration/test_manifests_valid.py::test_hls_and_dash_essence_bytes_match`
demuxes both containers back to raw elementary-stream bytes and asserts the
SHA-256 hashes match, for every rendition.

## Worker is synchronous, on purpose (and its real limit)

`worker.py`'s `/webhook` handler runs the whole pipeline in-request: one upload,
one blocking HTTP request, one job. A second upload arriving mid-job queues
behind it rather than running concurrently. A real deployment would hand the job
to a queue (SQS, Celery, anything) and return `202` immediately, the same shape
a real S3-event-triggers-a-Lambda pipeline needs once volume goes up -- see
README Limitations.
