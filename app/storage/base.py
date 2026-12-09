"""对象存储门面（P7）：把简历 PDF 从本地 sqlite BLOB 挪到 S3 兼容存储。

为什么单独一层：
- 后端只认 `upload_file` / `generate_presigned_url` 两个动作，换 R2 / S3 / MinIO 只换配置；
- 未配置 `S3_*` 时 `build_storage()` 返回 None，调用方自动退回本地 BLOB，
  本地开发、CI、离线单测都不需要任何云端凭据。

契约（不要再往里塞业务逻辑）：
- `upload_file(bytes, filename)` → `StoredObject`（含 object_key 与可直接访问的 URL）
- `generate_presigned_url(object_key)` → 带签名的临时 GET 地址
"""

from __future__ import annotations

import re
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import quote

_SAFE_CHARS = re.compile(r"[^A-Za-z0-9._-]+")


class StorageError(RuntimeError):
    """上传 / 签名失败：调用方应降级到本地 BLOB，而不是让整个请求 5xx。"""


@dataclass(frozen=True)
class StoredObject:
    """一次上传的结果。

    - `key`：object_key，入库存这个；
    - `url`：本次可直接访问的地址（公有域名优先，否则是 presigned，会过期）；
    - `public_url`：**永久**公开地址，只有配了 S3_PUBLIC_DOMAIN 才有，才会写进库。
    """

    key: str
    url: str
    bucket: str
    backend: str
    size_bytes: int
    content_type: str
    public_url: str = ""

    def as_dict(self) -> dict[str, object]:
        return {
            "object_key": self.key,
            "public_url": self.public_url,
            "bucket": self.bucket,
            "storage_backend": self.backend,
            "size_bytes": self.size_bytes,
            "content_type": self.content_type,
        }


def safe_filename(filename: str, default: str = "resume.pdf") -> str:
    """对象键里只留 ASCII 安全字符：中文名、空格、路径分隔符都压平。

    扩展名单独保住：中文文件名（"李娜 简历.pdf"）压平后主名会变空，
    此时回落成 `resume.pdf` 而不是丢成 `pdf`，否则部分 PDF 阅读器按后缀判断会摆烂。
    """
    raw = (filename or "").strip().replace("\\", "/").split("/")[-1]
    stem, dot, ext = raw.rpartition(".")
    if not dot:  # 没有扩展名
        stem, ext = raw, ""
    clean_stem = _SAFE_CHARS.sub("-", stem).strip("-._")
    clean_ext = _SAFE_CHARS.sub("", ext).strip(".")
    if not clean_stem and not clean_ext:
        return default
    clean_stem = clean_stem or "resume"
    return f"{clean_stem}.{clean_ext}" if clean_ext else clean_stem


def build_object_key(filename: str, prefix: str = "resumes", *, content: bytes = b"") -> str:
    """`resumes/2026/12/09/<sha12>-<filename>`：按天分目录，同内容同名可覆盖（幂等重传）。"""
    import hashlib

    day = datetime.now(timezone.utc).strftime("%Y/%m/%d")
    digest = hashlib.sha256(content).hexdigest()[:12] if content else uuid.uuid4().hex[:12]
    return f"{prefix.strip('/')}/{day}/{digest}-{safe_filename(filename)}"


def content_disposition(filename: str) -> str:
    """浏览器内联预览用的 Content-Disposition。

    HTTP 头只认 latin-1，中文文件名直接写进 `filename="…"` 会让 requests 抛
    `'latin-1' codec can't encode character`（真实简历名全是中文，P10.1 实测踩到）。
    这里用 RFC 5987 的双写：ASCII 兜底名 + `filename*=UTF-8''…` 给现代浏览器。
    """
    ascii_name = (safe_filename(filename) or "resume.pdf").replace('"', "")
    encoded = quote(filename or "", safe="")
    return f'inline; filename="{ascii_name}"; filename*=UTF-8\'\'{encoded}'


class StorageClient(ABC):
    """所有后端都只实现这三个方法。"""

    backend: str = "abstract"

    @abstractmethod
    def upload_file(
        self,
        file_bytes: bytes,
        filename: str,
        *,
        content_type: str = "application/pdf",
        prefix: str | None = None,
    ) -> StoredObject:
        """上传单个文件，返回 object_key 与可访问 URL（公有域名或 presigned）。"""

    @abstractmethod
    def generate_presigned_url(self, object_key: str, *, expires_in: int | None = None) -> str:
        """生成临时 GET 地址；后端未实现时抛 StorageError。"""

    def public_url(self, object_key: str) -> str:
        """公有读域名下的稳定地址；没配域名返回空串（调用方改用 presigned）。"""
        return ""

    def delete_object(self, object_key: str) -> None:  # pragma: no cover - 可选能力
        raise StorageError(f"{self.backend} 未实现 delete_object")
