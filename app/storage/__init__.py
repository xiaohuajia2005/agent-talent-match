"""对象存储包：对外只暴露这几个名字。"""

from app.storage.base import StorageClient, StorageError, StoredObject, build_object_key, safe_filename
from app.storage.factory import build_storage, get_storage, resolve_provider
from app.storage.oss import OssStorageClient
from app.storage.s3 import S3StorageClient

__all__ = [
    "StorageClient",
    "StorageError",
    "StoredObject",
    "S3StorageClient",
    "OssStorageClient",
    "build_storage",
    "build_object_key",
    "get_storage",
    "resolve_provider",
    "safe_filename",
]
