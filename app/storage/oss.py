"""阿里云 OSS 后端：用 OSS 自己的 V1 签名，不走 boto3。

为什么不能直接用 S3StorageClient：
- OSS 支持 S3 风格的部分接口，但**预签名不支持 `X-Amz-Signature`**，
  用 boto3 签出来的下载地址在 OSS 上会 403 SignatureDoesNotMatch；
- OSS 的签名是 `Signature = base64(hmac-sha1(Secret, StringToSign))`，
  拼在 URL 上是 `?OSSAccessKeyId=&Expires=&Signature=`，这才是浏览器能直接 GET 的形态。

所以这里只用标准库（hmac/hashlib/base64）+ requests 实现四个动作：
上传、预签名 GET、删除、桶级运维（建桶 / 查桶 / 配 CORS，给 scripts/check_s3.py 用）。
不引入 oss2，少一个依赖，也避免它在 Python 3.13+ 上的编译问题。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import time
from email.utils import formatdate
from typing import Any
from urllib.parse import quote
from xml.sax.saxutils import escape

from app.storage.base import (
    StorageClient,
    StorageError,
    StoredObject,
    build_object_key,
    content_disposition,
)

_KEYS_RE = re.compile(r"<Key>(.*?)</Key>.*?<Size>(\d+)</Size>", re.S)


class OssStorageClient(StorageClient):
    """阿里云 OSS（原生 V1 签名，virtual-hosted 风格）。"""

    backend = "oss"

    def __init__(
        self,
        *,
        endpoint_url: str,
        access_key: str,
        secret_key: str,
        bucket: str,
        public_domain: str = "",
        key_prefix: str = "resumes",
        presign_expires: int = 900,
        timeout_seconds: float = 10.0,
        session: Any | None = None,
    ) -> None:
        scheme, host = _split_endpoint(endpoint_url)
        self.scheme = scheme
        self.host = host
        self.access_key = access_key
        self.secret_key = secret_key
        self.bucket = bucket
        self.public_domain = public_domain.rstrip("/")
        self.key_prefix = key_prefix.strip("/") or "resumes"
        self.presign_expires = int(presign_expires)
        self.timeout_seconds = float(timeout_seconds)
        self._session = session

    # ---------- 底层 ----------
    def _requests(self) -> Any:
        if self._session is not None:
            return self._session
        try:
            import requests
        except ImportError as exc:  # pragma: no cover
            raise StorageError("缺少 requests：pip install -r requirements.txt") from exc
        self._session = requests
        return self._session

    def _object_url(self, key: str) -> str:
        return f"{self.scheme}://{self.bucket}.{self.host}/{quote(key.lstrip('/'), safe='/')}"

    def _bucket_url(self, subresource: str = "") -> str:
        suffix = f"?{subresource}" if subresource else ""
        return f"{self.scheme}://{self.bucket}.{self.host}/{suffix}"

    def _signature(self, method: str, key: str, stamp: str, *,
                   content_type: str = "", content_md5: str = "", subresource: str = "") -> str:
        """OSS V1 签名；stamp 在 header 认证时是 Date，在 URL 认证时是 Expires。"""
        resource = f"/{self.bucket}/?{subresource}" if subresource else f"/{self.bucket}/{key.lstrip('/')}"
        string_to_sign = f"{method}\n{content_md5}\n{content_type}\n{stamp}\n{resource}"
        digest = hmac.new(self.secret_key.encode("utf-8"), string_to_sign.encode("utf-8"), hashlib.sha1).digest()
        return base64.b64encode(digest).decode("ascii")

    def _header_auth(self, method: str, key: str, *, content_type: str = "",
                     content_md5: str = "", subresource: str = "") -> dict[str, str]:
        date = formatdate(timeval=None, localtime=False, usegmt=True)
        signature = self._signature(
            method, key, date,
            content_type=content_type, content_md5=content_md5, subresource=subresource,
        )
        headers = {"Date": date, "Authorization": f"OSS {self.access_key}:{signature}"}
        if content_type:
            headers["Content-Type"] = content_type
        if content_md5:
            headers["Content-MD5"] = content_md5
        return headers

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
        headers = self._header_auth("PUT", key, content_type=content_type)
        headers["Content-Disposition"] = content_disposition(filename)
        try:
            resp = self._requests().put(
                self._object_url(key), data=file_bytes, headers=headers, timeout=self.timeout_seconds
            )
        except Exception as exc:  # noqa: BLE001 - 上云失败要能降级，不能冒泡成 500
            raise StorageError(f"上传到 OSS 失败：{exc}") from exc
        if resp.status_code // 100 != 2:
            raise StorageError(f"上传到 OSS 失败：HTTP {resp.status_code} {_snippet(resp)}")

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
        expires = int(time.time()) + ttl
        signature = self._signature("GET", object_key, str(expires))
        query = (
            f"OSSAccessKeyId={quote(self.access_key, safe='')}"
            f"&Expires={expires}"
            f"&Signature={quote(signature, safe='')}"
        )
        return f"{self._object_url(object_key)}?{query}"

    def public_url(self, object_key: str) -> str:
        if not self.public_domain or not object_key:
            return ""
        return f"{self.public_domain}/{quote(object_key.lstrip('/'), safe='/')}"

    def delete_object(self, object_key: str) -> None:
        headers = self._header_auth("DELETE", object_key)
        try:
            resp = self._requests().delete(self._object_url(object_key), headers=headers, timeout=self.timeout_seconds)
        except Exception as exc:  # noqa: BLE001
            raise StorageError(f"删除 OSS 对象失败：{exc}") from exc
        if resp.status_code // 100 != 2:
            raise StorageError(f"删除 OSS 对象失败：HTTP {resp.status_code} {_snippet(resp)}")

    # ---------- 桶级运维（给 scripts/check_s3.py 用） ----------
    def head_bucket(self) -> None:
        """GET /?max-keys=1：能列说明 AK 有读权限、桶名和 endpoint 都对。"""
        headers = self._header_auth("GET", "")
        resp = self._requests().get(
            f"{self._bucket_url()}?max-keys=1", headers=headers, timeout=self.timeout_seconds
        )
        if resp.status_code // 100 != 2:
            raise StorageError(f"访问 OSS 桶失败：HTTP {resp.status_code} {_snippet(resp)}")

    def create_bucket(self) -> None:
        headers = self._header_auth("PUT", "")
        resp = self._requests().put(self._bucket_url(), headers=headers, timeout=self.timeout_seconds)
        if resp.status_code // 100 != 2:
            raise StorageError(f"创建 OSS 桶失败：HTTP {resp.status_code} {_snippet(resp)}")

    def list_objects(self, limit: int = 20) -> list[tuple[str, int]]:
        headers = self._header_auth("GET", "")
        resp = self._requests().get(
            f"{self._bucket_url()}?max-keys={int(limit)}", headers=headers, timeout=self.timeout_seconds
        )
        if resp.status_code // 100 != 2:
            raise StorageError(f"列举 OSS 对象失败：HTTP {resp.status_code} {_snippet(resp)}")
        return [(k, int(s)) for k, s in _KEYS_RE.findall(resp.text)]

    def set_bucket_cors(self, origins: list[str]) -> None:
        """下发 CORS：浏览器 iframe / st.pdf 直接读 OSS 地址时必需。"""
        body = _cors_xml(origins)
        content_type = "application/xml"
        headers = self._header_auth("PUT", "", content_type=content_type, subresource="cors")
        resp = self._requests().put(
            self._bucket_url("cors"), data=body.encode("utf-8"), headers=headers, timeout=self.timeout_seconds
        )
        if resp.status_code // 100 != 2:
            raise StorageError(f"下发 OSS CORS 失败：HTTP {resp.status_code} {_snippet(resp)}")


def _split_endpoint(endpoint_url: str) -> tuple[str, str]:
    """接受 `https://oss-cn-hangzhou.aliyuncs.com` 或裸域名，统一成 (scheme, host)。"""
    raw = (endpoint_url or "").strip().rstrip("/")
    if not raw:
        raise StorageError("S3_ENDPOINT_URL 为空，无法确定 OSS endpoint")
    if "://" in raw:
        scheme, host = raw.split("://", 1)
    else:
        scheme, host = "https", raw
    host = host.split("/")[0]
    if not host:
        raise StorageError(f"S3_ENDPOINT_URL 不合法：{endpoint_url}")
    return (scheme or "https").lower(), host


def _snippet(resp: Any, limit: int = 200) -> str:
    text = getattr(resp, "text", "") or ""
    return text.strip().replace("\n", " ")[:limit]


def _cors_xml(origins: list[str]) -> str:
    rules = []
    for origin in origins:
        rules.append(
            "<CORSRule>"
            f"<AllowedOrigin>{escape(origin)}</AllowedOrigin>"
            "<AllowedMethod>GET</AllowedMethod>"
            "<AllowedMethod>HEAD</AllowedMethod>"
            "<AllowedHeader>*</AllowedHeader>"
            "<ExposeHeader>ETag</ExposeHeader>"
            "<ExposeHeader>Content-Length</ExposeHeader>"
            "<ExposeHeader>Content-Range</ExposeHeader>"
            "<MaxAgeSeconds>3600</MaxAgeSeconds>"
            "</CORSRule>"
        )
    # OSS 一条规则可带多个 AllowedOrigin；这里按来源拆成多条，语义更直白
    return f"<CORSConfiguration>{''.join(rules)}</CORSConfiguration>"
