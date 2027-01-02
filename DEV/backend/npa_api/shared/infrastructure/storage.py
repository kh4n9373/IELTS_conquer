"""The S3-compatible file store and its settings."""

import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..application.files import FileStore

if TYPE_CHECKING:
    from mypy_boto3_s3.client import S3Client

DOCX_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
S3_NAMES = ("S3_ENDPOINT", "S3_PUBLIC_ENDPOINT", "S3_BUCKET", "S3_ACCESS_KEY", "S3_SECRET_KEY")

CONTENT_TYPES: dict[str, str] = {
    ".pdf": "application/pdf",
    ".docx": DOCX_TYPE,
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".mp3": "audio/mpeg",
}


def content_type(key: str) -> str:
    lower = key.lower()
    for ext, mime in CONTENT_TYPES.items():
        if lower.endswith(ext):
            return mime
    return "application/pdf"


class S3FileStore:
    """S3-compatible store (MinIO in development).

    Signing is offline, so the signing client points at the public endpoint a browser can
    reach, while reads and writes use the internal endpoint.
    """

    def __init__(
        self, *, endpoint: str, public_endpoint: str, bucket: str, access_key: str, secret_key: str
    ) -> None:
        import boto3
        from botocore.config import Config

        def client(url: str) -> "S3Client":
            return boto3.client(
                "s3",
                endpoint_url=url,
                aws_access_key_id=access_key,
                aws_secret_access_key=secret_key,
                region_name="us-east-1",
                config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
            )

        self.bucket = bucket
        self._io = client(endpoint)
        self._signer = client(public_endpoint)

    def put(self, key: str, path: Path) -> None:
        self._io.upload_file(str(path), self.bucket, key, ExtraArgs={"ContentType": content_type(key)})

    def get(self, key: str, path: Path) -> None:
        self._io.download_file(self.bucket, key, str(path))

    def delete(self, key: str) -> None:
        self._io.delete_object(Bucket=self.bucket, Key=key)

    def delete_object(self, key: str) -> None:
        self.delete(key)

    def signed_url(self, key: str, seconds: int) -> str:
        return self.presign_get(key, seconds, content_disposition="inline")

    def presign_get(
        self, key: str, expires_seconds: int, content_disposition: str | None = None
    ) -> str:
        mime = content_type(key)
        disposition = content_disposition
        if disposition is None:
            disposition = "attachment" if mime == DOCX_TYPE else "inline"
        params: dict[str, Any] = {
            "Bucket": self.bucket,
            "Key": key,
            "ResponseContentType": mime,
            "ResponseContentDisposition": disposition,
        }
        return self._signer.generate_presigned_url("get_object", Params=params, ExpiresIn=expires_seconds)


def create_store() -> FileStore | None:
    """Storage is optional: without all five settings the API starts and uploads return 503."""
    values = [os.environ.get(name, "") for name in S3_NAMES]
    if not all(values):
        return None
    endpoint, public_endpoint, bucket, access_key, secret_key = values
    return S3FileStore(
        endpoint=endpoint,
        public_endpoint=public_endpoint,
        bucket=bucket,
        access_key=access_key,
        secret_key=secret_key,
    )
