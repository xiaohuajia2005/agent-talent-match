"""S3 兼容实现（Cloudflare R2 / AWS S3 / MinIO 共用一套代码）。"""

from __future__ import annotations

import logging
from functools import lru_cache
from typing import Any

from app.config import Settings, get_settings
from app.storage.base import StorageClient, StorageError, StoredObject, build_object_key

logger = logging.getLogger(__name__)


class S3StorageClient(StorageClient):
    """boto3 的最小封装：只做 put_object / presign / delete，不碰业务。"""

    backend = "s3"

    def __init__(
        self,
        *,
        endpoint_url: str,
        access_key: str,
        secret_key: str,
        bucket: str,
        region: str = "auto",
        public_domain: str = "",
        key_prefix: str = "resumes",
        presign_expires: int = 900,
        timeout_seconds: float = 10.0,
        client: Any | None = None,
    ) -> None:
        self.endpoint_url = endpoint_url.rstrip("/")
        self.access_key = access_key
        self.secret_key = secret_key
        self.bucket = bucket
        self.region = region or "auto"
        self.public_domain = public_domain.rstrip("/")
        self.key_prefix = key_prefix.strip("/") or "resumes"
        self.presign_expires = int(presign_expires)
        self.timeout_seconds = float(timeout_seconds)
        self._client = client

    # ---------- 底层 ----------
    def _boto(self) -> Any:
        if self._client is not None:
            return self._client
        try:
            import boto3
            from botocore.config import Config
        except ImportError as exc:  # pragma: no cover - 依赖缺失时给出人话
            raise StorageError("缺少 boto3：pip install -r requirements.txt") from exc

        self._client = boto3.client(
            "s3",
            endpoint_url=self.endpoint_url or None,
            aws_access_key_id=self.access_key,
            aws_secret_access_key=self.secret_key,
            region_name=self.region,
            config=Config(
                signature_version="s3v4",
                # 自定义 endpoint（R2/MinIO/moto）一律用 path style，避免虚拟主机名解析失败
                s3={"addressing_style": "path"},
                retries={"max_attempts": 2, "mode": "standard"},
                connect_timeout=self.timeout_seconds,
                read_timeout=self.timeout_seconds,
            ),
        )
        return self._client

    # ---------- StorageClient ----------
    def upload_file(
        self,
        file_bytes: bytes,
        filename: str,
        *,
        content_type: str = "application/pdf",
        prefix: str | None = None,
    ) -> StoredObject:
        if not file_bytes:
            raise StorageError("空文件不上传")
        key = build_object_key(filename, prefix or self.key_prefix, content=file_bytes)
        try:
            self._boto().put_object(
                Bucket=self.bucket,
                Key=key,
                Body=file_bytes,
                ContentType=content_type,
                # 浏览器内联预览 PDF，而不是下载
                ContentDisposition=f'inline; filename="{filename}"',
            )
        except StorageError:
            raise
        except Exception as exc:  # noqa: BLE001 - 上云失败要能降级，不能冒泡成 500
            raise StorageError(f"上传对象失败：{exc}") from exc

        public = self.public_url(key)
        url = public or self.generate_presigned_url(key)
        return StoredObject(
            key=key,
            url=url,
            bucket=self.bucket,
            backend=self.backend,
            size_bytes=len(file_bytes),
            content_type=content_type,
            public_url=public,
        )

    def generate_presigned_url(self, object_key: str, *, expires_in: int | None = None) -> str:
        if not object_key:
            raise StorageError("object_key 为空，无法签名")
        ttl = int(expires_in or self.presign_expires)
        try:
            return self._boto().generate_presigned_url(
                "get_object",
                Params={"Bucket": self.bucket, "Key": object_key},
                ExpiresIn=ttl,
            )
        except Exception as exc:  # noqa: BLE001
            raise StorageError(f"生成签名地址失败：{exc}") from exc

    def public_url(self, object_key: str) -> str:
        if not self.public_domain or not object_key:
            return ""
        return f"{self.public_domain}/{object_key.lstrip('/')}"

    def delete_object(self, object_key: str) -> None:
        try:
            self._boto().delete_object(Bucket=self.bucket, Key=object_key)
        except Exception as exc:  # noqa: BLE001
            raise StorageError(f"删除对象失败：{exc}") from exc


def build_storage(settings: Settings | None = None) -> StorageClient | None:
    """四项必填缺失就返回 None —— 调用方据此降级到本地 BLOB，而不是报错。"""
    s = settings or get_settings()
    if not s.s3_enabled:
        return None
    return S3StorageClient(
        endpoint_url=s.s3_endpoint_url,
        access_key=s.s3_access_key,
        secret_key=s.s3_secret_key,
        bucket=s.s3_bucket_name,
        region=s.s3_region,
        public_domain=s.s3_public_domain,
        key_prefix=s.s3_key_prefix,
        presign_expires=s.s3_presign_expires,
        timeout_seconds=s.s3_timeout_seconds,
    )


@lru_cache(maxsize=1)
def get_storage() -> StorageClient | None:
    """进程内单例；测试改环境变量后需 `get_storage.cache_clear()`。"""
    storage = build_storage()
    if storage is None:
        logger.info("未配置 S3_*，简历原件走本地 BLOB（降级模式）")
    return storage
