"""The `streamforge` CLI.

`streamforge upload <path>` is the trigger: a boto3 PUT into the `uploads` bucket,
which MinIO's configured event notification (see `scripts/minio_init.sh`) turns
into a webhook call to the worker, which runs the whole transcode/package/thumbnail
pipeline. This CLI doesn't call the worker directly -- it only puts the object;
everything downstream happens because of the bucket notification, the same shape a
real S3-upload-triggers-a-Lambda pipeline would have.
"""

from __future__ import annotations

from pathlib import Path

import click

from streamforge.storage import UPLOADS_BUCKET, get_s3_client, upload_file


@click.group()
def main() -> None:
    """streamforge: a VOD transcode + packaging + QoS-measurement pipeline."""


@main.command()
@click.argument("path", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--key", default=None, help="Object key in the uploads bucket (default: filename).")
def upload(path: Path, key: str | None) -> None:
    """Upload PATH to the uploads bucket, firing the transcode webhook chain."""
    key = key or path.name
    client = get_s3_client()
    click.echo(f"uploading {path} -> s3://{UPLOADS_BUCKET}/{key}")
    upload_file(path, UPLOADS_BUCKET, key, client=client)
    click.echo("uploaded. the worker's webhook should pick this up automatically.")


@main.group()
def qos() -> None:
    """QoS harness commands."""


@qos.command("run")
@click.option("--master-url", required=True, help="HTTP URL of the HLS master playlist.")
@click.option("--out", default="results/report.json", type=click.Path(path_type=Path))
@click.option("--profiles", default=None, help="Comma-separated throttle profile names (default: all).")
@click.option("--renditions", default=None, help="Comma-separated rendition names (default: all).")
def qos_run(master_url: str, out: Path, profiles: str | None, renditions: str | None) -> None:
    """Run the rendition x throttle-profile QoS matrix against a live HLS stream."""
    import asyncio

    from streamforge.qos.harness import THROTTLE_PROFILES, run_matrix
    from streamforge.report import write_report
    from streamforge.transcode import LADDER

    profile_names = profiles.split(",") if profiles else list(THROTTLE_PROFILES.keys())
    rendition_names = renditions.split(",") if renditions else [r.name for r in LADDER]

    click.echo(f"running qos matrix: {len(rendition_names)} renditions x {len(profile_names)} profiles")
    rows = asyncio.run(run_matrix(master_url, rendition_names, profile_names))
    write_report(rows, out)
    click.echo(f"wrote {len(rows)} rows to {out}")


if __name__ == "__main__":
    main()
