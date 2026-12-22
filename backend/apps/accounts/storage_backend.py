"""Private persistent storage abstraction supporting S3/Cloudflare R2 in production and local private dir in dev."""

from __future__ import annotations

from pathlib import Path
import uuid

from django.conf import settings


class PrivateObjectStorage:
    """Stores and retrieves encrypted blobs outside public directories (S3/R2 or private local dir)."""

    @property
    def bucket(self) -> str:
        return getattr(settings, "S3_BUCKET_NAME", "")

    @property
    def endpoint(self) -> str:
        return getattr(settings, "S3_ENDPOINT_URL", "")

    @property
    def region(self) -> str:
        return getattr(settings, "S3_REGION", "auto")

    @property
    def access_key(self) -> str:
        return getattr(settings, "S3_ACCESS_KEY_ID", "")

    @property
    def secret_key(self) -> str:
        return getattr(settings, "S3_SECRET_ACCESS_KEY", "")

    @property
    def uses_remote_s3(self) -> bool:
        return bool(self.bucket and self.access_key and self.secret_key)

    def _s3_client(self):
        import boto3

        kwargs = {
            "service_name": "s3",
            "aws_access_key_id": self.access_key,
            "aws_secret_access_key": self.secret_key,
            "region_name": self.region,
        }
        if self.endpoint:
            kwargs["endpoint_url"] = self.endpoint
        return boto3.client(**kwargs)

    def _local_target(self, key: str) -> Path:
        root = Path(settings.PRIVATE_STORAGE_ROOT).resolve()
        clean_key = str(key or "").lstrip("/\\")
        target = (root / clean_key).resolve()
        if not target.is_relative_to(root) or target == root:
            raise ValueError("Unsafe storage path rejected.")
        return target

    def put_bytes(self, key: str, data: bytes) -> None:
        clean_key = key.lstrip("/")
        if self.uses_remote_s3:
            client = self._s3_client()
            client.put_object(
                Bucket=self.bucket,
                Key=clean_key,
                Body=data,
                ContentType="application/octet-stream",
            )
            return
        target = self._local_target(clean_key)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)

    def get_bytes(self, key: str) -> bytes:
        clean_key = key.lstrip("/")
        if self.uses_remote_s3:
            client = self._s3_client()
            resp = client.get_object(Bucket=self.bucket, Key=clean_key)
            return resp["Body"].read()
        target = self._local_target(clean_key)
        if not target.exists():
            raise FileNotFoundError(f"Private object not found: {clean_key}")
        return target.read_bytes()

    def exists(self, key: str) -> bool:
        clean_key = key.lstrip("/")
        if self.uses_remote_s3:
            client = self._s3_client()
            try:
                client.head_object(Bucket=self.bucket, Key=clean_key)
                return True
            except Exception:
                return False
        try:
            return self._local_target(clean_key).exists()
        except ValueError:
            return False

    def delete_bytes(self, key: str) -> bool:
        clean_key = key.lstrip("/")
        if self.uses_remote_s3:
            client = self._s3_client()
            client.delete_object(Bucket=self.bucket, Key=clean_key)
            return True
        target = self._local_target(clean_key)
        if target.exists():
            target.unlink()
            return True
        return False

    def health_check(self) -> tuple[bool, str]:
        if self.uses_remote_s3:
            try:
                client = self._s3_client()
                client.head_bucket(Bucket=self.bucket)
                return True, "remote_s3_ok"
            except Exception as exc:
                return False, f"remote_s3_error: {type(exc).__name__}"
        root = Path(settings.PRIVATE_STORAGE_ROOT)
        try:
            root.mkdir(parents=True, exist_ok=True)
            probe = root / f".health_probe_{uuid.uuid4().hex}"
            probe.write_bytes(b"ok")
            probe.unlink(missing_ok=True)
            return True, "local_private_dir_ok"
        except OSError as exc:
            return False, f"local_storage_error: {type(exc).__name__}"


private_storage = PrivateObjectStorage()
