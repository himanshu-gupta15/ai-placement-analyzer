"""S3-compatible object storage (AWS S3, MinIO, Cloudflare R2, ...).

boto3 is synchronous, so every call runs in a worker thread. The client is
created once and is thread-safe. Objects are written with a single
``PutObject`` (atomic: readers see the old object or the new one, never a
mix). Configure bucket-level encryption, versioning and "block public access"
on the bucket itself; nothing here ever makes an object public or issues
public URLs: downloads are proxied through the authenticated API.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from app.core.config import Settings
from app.core.logging import get_logger
from app.storage.base import StorageObjectNotFoundError, StorageUnavailableError
from app.storage.keys import validate_key

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client

logger = get_logger(__name__)

_NOT_FOUND_CODES = {"404", "NoSuchKey", "NotFound"}


class S3FileStorage:
    backend_name = "s3"

    def __init__(self, settings: Settings, *, client: S3Client | None = None) -> None:
        assert settings.s3_bucket, "S3_BUCKET is validated at startup"
        self._bucket = settings.s3_bucket
        self._client: S3Client = client or boto3.client(
            "s3",
            endpoint_url=settings.s3_endpoint_url,
            region_name=settings.s3_region,
            aws_access_key_id=settings.s3_access_key_id,
            aws_secret_access_key=(
                settings.s3_secret_access_key.get_secret_value()
                if settings.s3_secret_access_key
                else None
            ),
            config=Config(
                connect_timeout=settings.storage_timeout_s,
                read_timeout=settings.storage_timeout_s,
                retries={"max_attempts": 3, "mode": "standard"},
                s3={"addressing_style": "path" if settings.s3_force_path_style else "auto"},
            ),
        )

    async def _call(self, operation: str, **kwargs: Any) -> Any:
        method = getattr(self._client, operation)
        try:
            return await asyncio.to_thread(method, **kwargs)
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            if code in _NOT_FOUND_CODES:
                raise StorageObjectNotFoundError() from exc
            logger.error("storage_call_failed", backend="s3", operation=operation, code=code)
            raise StorageUnavailableError() from exc
        except (BotoCoreError, OSError) as exc:
            logger.error(
                "storage_call_failed",
                backend="s3",
                operation=operation,
                error_type=type(exc).__name__,
            )
            raise StorageUnavailableError() from exc

    async def put(self, key: str, data: bytes, *, content_type: str) -> None:
        await self._call(
            "put_object",
            Bucket=self._bucket,
            Key=validate_key(key),
            Body=data,
            ContentType=content_type,
        )

    async def get(self, key: str) -> bytes:
        response = await self._call("get_object", Bucket=self._bucket, Key=validate_key(key))
        body = response["Body"]
        try:
            data: bytes = await asyncio.to_thread(body.read)
        finally:
            body.close()
        return data

    async def delete(self, key: str) -> None:
        # DeleteObject succeeds for missing keys, which makes deletion idempotent.
        await self._call("delete_object", Bucket=self._bucket, Key=validate_key(key))

    async def exists(self, key: str) -> bool:
        try:
            await self._call("head_object", Bucket=self._bucket, Key=validate_key(key))
        except StorageObjectNotFoundError:
            return False
        return True

    async def check(self) -> None:
        try:
            await self._call("head_bucket", Bucket=self._bucket)
        except StorageObjectNotFoundError as exc:
            raise StorageUnavailableError() from exc
