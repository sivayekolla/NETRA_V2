"""MinIO object storage for event clips, snapshots and enrolment images."""

from __future__ import annotations

import io
import logging
from datetime import timedelta

from minio import Minio
from minio.error import S3Error

from app.config import settings

log = logging.getLogger(__name__)

_client: Minio | None = None


def client() -> Minio:
    global _client
    if _client is None:
        _client = Minio(
            settings.minio_endpoint,
            access_key=settings.minio_root_user,
            secret_key=settings.minio_root_password,
            secure=settings.minio_secure,
        )
    return _client


def ensure_buckets() -> None:
    c = client()
    for bucket in (settings.minio_bucket_clips, settings.minio_bucket_faces):
        if not c.bucket_exists(bucket):
            c.make_bucket(bucket)
            log.info("created bucket %s", bucket)


def healthy() -> bool:
    try:
        client().list_buckets()
        return True
    except Exception:
        return False


def put(bucket: str, key: str, data: bytes, content_type: str) -> str:
    client().put_object(
        bucket, key, io.BytesIO(data), length=len(data), content_type=content_type
    )
    return key


def presigned_get(bucket: str, key: str, ttl_minutes: int = 15) -> str | None:
    """Short-lived URL so the console can fetch media without proxying it."""
    try:
        return client().presigned_get_object(
            bucket, key, expires=timedelta(minutes=ttl_minutes)
        )
    except S3Error:
        log.warning("no such object %s/%s", bucket, key)
        return None
