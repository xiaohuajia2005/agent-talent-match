"""存储工厂：按 endpoint 自动选 S3 还是 OSS，配不全就返回 None（调用方降级）。

判定规则（`STORAGE_BACKEND=auto` 时）：
- endpoint 含 `aliyuncs.com` → 阿里云 OSS（原生 V1 签名，boto3 的 presign 在 OSS 上不成立）；
- 其它（R2 / AWS S3 / MinIO / moto）→ 标准 S3（boto3）。
需要强制指定时把 `STORAGE_BACKEND` 写成 `s3` 或 `oss`（比如用 OSS 的 S3 兼容域名调试）。
"""

from __future__ import annotations

import logging
from functools import lru_cache

from app.config import Settings, get_settings
from app.storage.base import StorageClient
from app.storage.oss import OssStorageClient
from app.storage.s3 import S3StorageClient

logger = logging.getLogger(__name__)

SUPPORTED = ("s3", "oss")


def resolve_provider(settings: Settings) -> str:
    explicit = (getattr(settings, "storage_backend", "") or "auto").strip().lower()
    if explicit in SUPPORTED:
        return explicit
    host = (settings.s3_endpoint_url or "").lower()
    return "oss" if "aliyuncs.com" in host else "s3"


def build_storage(settings: Settings | None = None) -> StorageClient | None:
    """四项必填缺失就返回 None —— 调用方据此降级到本地 BLOB，而不是报错。"""
    s = settings or get_settings()
    if not s.s3_enabled:
        return None

    provider = resolve_provider(s)
    if provider == "oss":
        if s.s3_public_domain and "aliyuncs.com" not in s.s3_public_domain:
            # 自定义域名绑定在桶上，签名仍然按桶算，这里不需要额外处理，只提示一次
            logger.info("OSS 使用自定义公开域：%s", s.s3_public_domain)
        return OssStorageClient(
            endpoint_url=s.s3_endpoint_url,
            access_key=s.s3_access_key,
            secret_key=s.s3_secret_key,
            bucket=s.s3_bucket_name,
            public_domain=s.s3_public_domain,
            key_prefix=s.s3_key_prefix,
            presign_expires=s.s3_presign_expires,
            timeout_seconds=s.s3_timeout_seconds,
        )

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
