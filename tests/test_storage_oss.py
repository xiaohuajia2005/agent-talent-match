"""阿里云 OSS 后端单测：只验签名字符串、URL 形态与请求装配，不打真实网络。

为什么要单独测：OSS 的预签名不是 `X-Amz-Signature`，而是
`?OSSAccessKeyId=&Expires=&Signature=`，走 V1：base64(hmac-sha1(secret, StringToSign))。
StringToSign 里换行与资源路径错一个字符，线上就是 403 —— 所以这里把它钉死。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import Settings  # noqa: E402
from app.storage import OssStorageClient, S3StorageClient, build_storage, resolve_provider  # noqa: E402
from app.storage.base import StorageError  # noqa: E402
from app.storage.oss import _cors_xml, _split_endpoint  # noqa: E402

PDF = b"%PDF-1.4\noss-test\n%%EOF\n"
AK = "LTAI-test-ak"
SK = "test-secret"
BUCKET = "talent-match-resumes"
ENDPOINT = "https://oss-cn-hangzhou.aliyuncs.com"


class _Resp:
    def __init__(self, status: int = 200, text: str = "") -> None:
        self.status_code = status
        self.text = text


class _Session:
    """记录每次请求，返回预设响应。"""

    def __init__(self, responses: dict[str, _Resp] | None = None) -> None:
        self.calls: list[dict] = []
        self.responses = responses or {}

    def _record(self, method: str, url: str, **kwargs) -> _Resp:
        self.calls.append({"method": method, "url": url, **kwargs})
        return self.responses.get(method, _Resp(200))

    def put(self, url: str, **kwargs) -> _Resp:
        return self._record("PUT", url, **kwargs)

    def get(self, url: str, **kwargs) -> _Resp:
        return self._record("GET", url, **kwargs)

    def delete(self, url: str, **kwargs) -> _Resp:
        return self._record("DELETE", url, **kwargs)


def _client(session: _Session | None = None, **overrides) -> OssStorageClient:
    kwargs = {
        "endpoint_url": ENDPOINT,
        "access_key": AK,
        "secret_key": SK,
        "bucket": BUCKET,
        "public_domain": "",
        "key_prefix": "resumes",
        "presign_expires": 900,
        "session": session or _Session(),
    }
    kwargs.update(overrides)
    return OssStorageClient(**kwargs)


# ---------------------------------------------------------------- 装配
def test_split_endpoint_accepts_scheme_and_bare_host() -> None:
    assert _split_endpoint("https://oss-cn-hangzhou.aliyuncs.com") == ("https", "oss-cn-hangzhou.aliyuncs.com")
    assert _split_endpoint("oss-cn-beijing.aliyuncs.com/") == ("https", "oss-cn-beijing.aliyuncs.com")
    with pytest.raises(StorageError):
        _split_endpoint("")


def test_factory_picks_oss_for_aliyun_endpoint() -> None:
    settings = Settings(s3_endpoint_url=ENDPOINT, s3_access_key=AK, s3_secret_key=SK, s3_bucket_name=BUCKET)
    assert resolve_provider(settings) == "oss"
    assert isinstance(build_storage(settings), OssStorageClient)


def test_factory_picks_s3_for_other_endpoints() -> None:
    settings = Settings(
        s3_endpoint_url="https://acct.r2.cloudflarestorage.com", s3_access_key=AK, s3_secret_key=SK, s3_bucket_name=BUCKET
    )
    assert resolve_provider(settings) == "s3"
    assert isinstance(build_storage(settings), S3StorageClient)


def test_factory_honours_explicit_backend() -> None:
    settings = Settings(
        s3_endpoint_url=ENDPOINT, s3_access_key=AK, s3_secret_key=SK, s3_bucket_name=BUCKET, storage_backend="s3"
    )
    assert isinstance(build_storage(settings), S3StorageClient)
    oss_forced = Settings(
        s3_endpoint_url="https://s3.example.com",
        s3_access_key=AK,
        s3_secret_key=SK,
        s3_bucket_name=BUCKET,
        storage_backend="oss",
    )
    assert isinstance(build_storage(oss_forced), OssStorageClient)


# ---------------------------------------------------------------- 预签名
def test_presign_url_shape_and_signature_formula(monkeypatch) -> None:
    monkeypatch.setattr("app.storage.oss.time.time", lambda: 1700000000)
    client = _client()

    url = client.generate_presigned_url("resumes/2026/12/09/abc-x.pdf")

    parsed = urlparse(url)
    assert parsed.scheme == "https"
    assert parsed.netloc == f"{BUCKET}.oss-cn-hangzhou.aliyuncs.com"
    assert parsed.path == "/resumes/2026/12/09/abc-x.pdf"
    query = parse_qs(parsed.query)
    assert query["OSSAccessKeyId"] == [AK]
    assert query["Expires"] == ["1700000900"]

    # 钉死 V1 的 StringToSign：GET\n<md5>\n<type>\n<Expires>\n/<bucket>/<key>
    expected_sts = "GET\n\n\n1700000900\n/talent-match-resumes/resumes/2026/12/09/abc-x.pdf"
    expected_sig = base64.b64encode(
        hmac.new(SK.encode(), expected_sts.encode(), hashlib.sha1).digest()
    ).decode()
    assert query["Signature"] == [expected_sig]


def test_presign_ttl_override(monkeypatch) -> None:
    monkeypatch.setattr("app.storage.oss.time.time", lambda: 1700000000)
    url = _client().generate_presigned_url("a.pdf", expires_in=60)
    assert parse_qs(urlparse(url).query)["Expires"] == ["1700000060"]


def test_presign_rejects_empty_key() -> None:
    with pytest.raises(StorageError):
        _client().generate_presigned_url("")


# ---------------------------------------------------------------- 上传
def test_upload_puts_signed_object(monkeypatch) -> None:
    monkeypatch.setattr("app.storage.oss.time.time", lambda: 1700000000)
    session = _Session()
    client = _client(session)

    stored = client.upload_file(PDF, "李娜 简历.pdf")

    assert stored.backend == "oss"
    assert stored.key.startswith("resumes/") and stored.key.endswith(".pdf")
    assert stored.size_bytes == len(PDF)
    call = session.calls[0]
    assert call["method"] == "PUT"
    assert call["data"] == PDF
    headers = call["headers"]
    assert headers["Authorization"].startswith(f"OSS {AK}:")
    assert headers["Content-Type"] == "application/pdf"
    assert "inline" in headers["Content-Disposition"]
    assert headers["Date"].endswith("GMT")
    # 未配公开域 → 本次地址就是预签名地址
    assert "OSSAccessKeyId" in stored.url and stored.public_url == ""


def test_upload_failure_raises_storage_error() -> None:
    session = _Session({"PUT": _Resp(403, "<Error><Code>AccessDenied</Code></Error>")})
    with pytest.raises(StorageError) as exc:
        _client(session).upload_file(PDF, "resume.pdf")
    assert "403" in str(exc.value)


def test_upload_empty_bytes_rejected() -> None:
    with pytest.raises(StorageError):
        _client().upload_file(b"", "resume.pdf")


# ---------------------------------------------------------------- 公开域与删除
def test_public_domain_used_when_configured() -> None:
    client = _client(public_domain="https://cdn.example.com/")
    assert client.public_url("resumes/a.pdf") == "https://cdn.example.com/resumes/a.pdf"


def test_delete_sends_signed_delete() -> None:
    session = _Session()
    _client(session).delete_object("resumes/a.pdf")
    assert session.calls[0]["method"] == "DELETE"
    assert session.calls[0]["headers"]["Authorization"].startswith("OSS ")


# ---------------------------------------------------------------- 桶级运维
def test_head_bucket_lists_with_signed_get() -> None:
    session = _Session()
    _client(session).head_bucket()
    call = session.calls[0]
    assert call["method"] == "GET"
    assert "max-keys=1" in call["url"]
    assert call["url"].startswith(f"https://{BUCKET}.oss-cn-hangzhou.aliyuncs.com/")


def test_head_bucket_surfaces_error() -> None:
    session = _Session({"GET": _Resp(404, "<Code>NoSuchBucket</Code>")})
    with pytest.raises(StorageError):
        _client(session).head_bucket()


def test_set_cors_puts_xml_with_origins() -> None:
    session = _Session()
    _client(session).set_bucket_cors(["http://localhost:8502"])
    call = session.calls[0]
    assert call["method"] == "PUT"
    assert call["url"].endswith("?cors")
    body = call["data"].decode()
    assert "<AllowedOrigin>http://localhost:8502</AllowedOrigin>" in body
    assert "<AllowedMethod>GET</AllowedMethod>" in body
    assert call["headers"]["Content-Type"] == "application/xml"


def test_cors_xml_escapes_special_chars() -> None:
    assert "&amp;" in _cors_xml(["https://a.com?x=1&y=2"])


def test_list_objects_parses_keys_and_sizes() -> None:
    xml = (
        "<ListBucketResult><Contents><Key>resumes/a.pdf</Key><Size>12</Size></Contents>"
        "<Contents><Key>resumes/b.pdf</Key><Size>34</Size></Contents></ListBucketResult>"
    )
    session = _Session({"GET": _Resp(200, xml)})
    assert _client(session).list_objects(20) == [("resumes/a.pdf", 12), ("resumes/b.pdf", 34)]
