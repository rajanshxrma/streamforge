#!/bin/bash
# One-shot MinIO bucket + event-notification setup, run by the minio-init
# container. Creates uploads/packaged, makes packaged public-read (so
# MinIO can serve packaged HTTP output directly with no nginx/CDN in front of
# it -- see README Limitations for why that's fine for a local demo and not
# for a real deployment), and wires uploads' PUT .mp4 events to the worker's
# webhook, the local stand-in for what a real S3 bucket notification -> Lambda
# trigger would do.
#
# minio/mc's image ships neither curl nor wget, so readiness checks below use
# bash's /dev/tcp pseudo-device for a plain TCP-connect probe instead.
set -eu

tcp_up() {
  # bash-only: succeeds once something is listening on host:port.
  (exec 3<>"/dev/tcp/$1/$2") 2>/dev/null
}

echo "minio-init: waiting for MinIO to accept connections..."
until mc alias set myminio http://minio:9000 minioadmin minioadmin >/dev/null 2>&1; do
  sleep 1
done
echo "minio-init: MinIO reachable"

mc mb --ignore-existing myminio/uploads
mc mb --ignore-existing myminio/packaged
echo "minio-init: buckets ready"

mc anonymous set download myminio/packaged
echo "minio-init: packaged bucket set to public-read"

echo "minio-init: waiting for worker service to listen on :8000..."
until tcp_up worker 8000; do
  sleep 1
done
echo "minio-init: worker reachable"

mc admin config set myminio notify_webhook:1 endpoint="http://worker:8000/webhook"
# --json: the default restart progress UI needs a TTY ("could not open a new
# TTY"), which this non-interactive container doesn't have; --json bypasses it.
mc admin service restart --json myminio
echo "minio-init: webhook notification target configured"

# mc admin service restart drops the client connection briefly; wait it out.
until mc alias set myminio http://minio:9000 minioadmin minioadmin >/dev/null 2>&1; do
  sleep 1
done

# Idempotent: remove any stale event rule from a prior run before adding.
mc event remove myminio/uploads arn:minio:sqs::1:webhook >/dev/null 2>&1 || true
mc event add myminio/uploads arn:minio:sqs::1:webhook --event put --suffix .mp4
echo "minio-init: subscribed uploads PUT .mp4 -> worker webhook"

echo "minio-init: done"
