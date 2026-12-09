"""P7 对象存储单测：全部用 moto 在进程内模拟 S3，不连任何真实云端。

覆盖四类：
1. StorageClient 本身（上传 / 键规范 / presign / 公有域名 / 未配置降级）；
2. 接口行为（上传走上云、302 跳转、老数据仍回流）；
3. 降级（上传抛错 → 落本地 BLOB，接口不 5xx）；
4. 迁移脚本（上传并清空 BLOB、幂等、无配置 exit 2）。
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from moto import mock_aws

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.api import routes  # noqa: E402
from app.config import Settings  # noqa: E402
from app.main import app as fastapi_app  # noqa: E402
from app.storage import StorageError, build_storage, build_object_key, safe_filename  # noqa: E402
from app.storage.s3 import S3StorageClient  # noqa: E402
from app.talent.store import TalentStore  # noqa: E402
from scripts import migrate_files_to_r2 as migrate_script  # noqa: E402

BUCKET = "atm-test-bucket"
PDF_BYTES = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


# ---------------------------------------------------------------- 工具
def _settings(**overrides: Any) -> Settings:
    base = {
        "s3_endpoint_url": "http://127.0.0.1:5000",  # 占位；moto 在进程内拦截，不真发请求
        "s3_access_key": "access",
        "s3_secret_key": "secret",
        "s3_bucket_name": BUCKET,
        "s3_region": "us-east-1",
    }
    base.update(overrides)
    return Settings(**base)


@pytest.fixture()
def s3_client():
    """起一个 moto 的 S3，并返回直连 boto3 客户端（用于断言对象真的写进去了）。"""
    import boto3

    with mock_aws():
        client = boto3.client("s3", region_name="us-east-1")
        client.create_bucket(Bucket=BUCKET)
        yield client


def _storage(s3_client, **overrides: Any) -> S3StorageClient:
    settings = _settings(**overrides)
    return S3StorageClient(
        endpoint_url="",  # 交给 moto 的默认拦截
        access_key=settings.s3_access_key,
        secret_key=settings.s3_secret_key,
        bucket=settings.s3_bucket_name,
        region=settings.s3_region,
        public_domain=settings.s3_public_domain,
        key_prefix=settings.s3_key_prefix,
        presign_expires=settings.s3_presign_expires,
    )


# ---------------------------------------------------------------- 1. 客户端
def test_safe_filename_strips_path_and_non_ascii() -> None:
    assert safe_filename("../../简历 2026.pdf") == "2026.pdf"
    assert safe_filename("") == "resume.pdf"
    assert safe_filename("a b+c@d.pdf") == "a-b-c-d.pdf"
    # 纯中文名压平后主名为空，但扩展名必须留住（否则阅读器按后缀判断会失效）
    assert safe_filename("李娜 简历.pdf") == "resume.pdf"
    assert safe_filename("张伟-简历.PDF").endswith(".PDF")


def test_object_key_is_dated_prefixed_and_content_addressed() -> None:
    key = build_object_key("张三 简历.pdf", "resumes", content=PDF_BYTES)
    assert key.startswith("resumes/")
    assert hashlib.sha256(PDF_BYTES).hexdigest()[:12] in key
    assert key.endswith("-pdf") or key.endswith(".pdf")
    # 同内容同文件名 → 同一个键（重传幂等）
    assert key == build_object_key("张三 简历.pdf", "resumes", content=PDF_BYTES)


def test_upload_writes_object_and_returns_key(s3_client) -> None:
    storage = _storage(s3_client)

    stored = storage.upload_file(PDF_BYTES, "resume.pdf")

    body = s3_client.get_object(Bucket=BUCKET, Key=stored.key)["Body"].read()
    assert body == PDF_BYTES
    assert stored.backend == "s3"
    assert stored.size_bytes == len(PDF_BYTES)
    assert stored.url.startswith("https://")


def test_presigned_url_contains_bucket_key_and_signature(s3_client) -> None:
    storage = _storage(s3_client)
    stored = storage.upload_file(PDF_BYTES, "resume.pdf")

    url = storage.generate_presigned_url(stored.key, expires_in=120)

    assert BUCKET in url
    assert stored.key in url
    assert "X-Amz-Signature" in url
    assert "X-Amz-Expires=120" in url


def test_public_domain_wins_over_presign(s3_client) -> None:
    storage = _storage(s3_client, s3_public_domain="https://cdn.example.com/")

    stored = storage.upload_file(PDF_BYTES, "resume.pdf")

    assert stored.public_url == f"https://cdn.example.com/{stored.key}"
    assert stored.url == stored.public_url
    assert "X-Amz-Signature" not in stored.url


def test_upload_empty_bytes_is_rejected(s3_client) -> None:
    storage = _storage(s3_client)

    with pytest.raises(StorageError):
        storage.upload_file(b"", "resume.pdf")


def test_build_storage_returns_none_without_credentials() -> None:
    assert build_storage(Settings(s3_endpoint_url="", s3_bucket_name="")) is None
    # 只缺 secret 也算没配好
    partial = Settings(
        s3_endpoint_url="https://x.r2.cloudflarestorage.com",
        s3_access_key="a",
        s3_secret_key="",
        s3_bucket_name="b",
    )
    assert build_storage(partial) is None


def test_s3_enabled_flag() -> None:
    assert _settings().s3_enabled is True
    assert Settings().s3_enabled is False


# ---------------------------------------------------------------- 2. 接口
@pytest.fixture()
def client(tmp_path, monkeypatch, admin_headers):
    """临时 sqlite + 假 pipeline：只测「原件去哪」，不跑 PDF 解析与 Qdrant。"""
    db = tmp_path / "app.sqlite"
    store = TalentStore(db)

    class FakePipeline:
        def ingest_resume(self, data: bytes, filename: str) -> dict[str, Any]:
            return {"candidate_id": "cand-aaaaaaaaaa1", "candidate": {"candidate_id": "cand-aaaaaaaaaa1"}}

    monkeypatch.setattr(routes, "get_pipeline", lambda: FakePipeline())
    monkeypatch.setattr(routes, "get_talent_store", lambda: store)
    monkeypatch.setattr(routes, "get_catalog", lambda: (_ for _ in ()).throw(RuntimeError("无 Qdrant")))
    with TestClient(fastapi_app, headers=admin_headers) as c:
        yield c, store


def test_ingest_uploads_to_cloud_and_db_keeps_only_key(client, s3_client, monkeypatch) -> None:
    http, store = client
    monkeypatch.setattr(routes, "get_storage", lambda: _storage(s3_client))

    resp = http.post("/resumes/ingest", files={"file": ("我 的简历.pdf", PDF_BYTES, "application/pdf")})

    assert resp.status_code == 200
    record = store.get_resume("cand-aaaaaaaaaa1")
    assert record["storage_backend"] == "s3"
    assert record["object_key"].startswith("resumes/")
    assert record["content"] == b""  # BLOB 真的被剥离
    body = s3_client.get_object(Bucket=BUCKET, Key=record["object_key"])["Body"].read()
    assert body == PDF_BYTES


def test_get_resume_redirects_to_presigned_url(client, s3_client, monkeypatch) -> None:
    http, store = client
    monkeypatch.setattr(routes, "get_storage", lambda: _storage(s3_client))
    http.post("/resumes/ingest", files={"file": ("resume.pdf", PDF_BYTES, "application/pdf")})

    resp = http.get("/talent/cand-aaaaaaaaaa1/resume", follow_redirects=False)

    assert resp.status_code == 302
    location = resp.headers["location"]
    assert BUCKET in location and "X-Amz-Signature" in location


def test_get_resume_prefers_stored_public_url(client, s3_client, monkeypatch) -> None:
    http, store = client
    monkeypatch.setattr(routes, "get_storage", lambda: _storage(s3_client, s3_public_domain="https://cdn.example.com"))
    http.post("/resumes/ingest", files={"file": ("resume.pdf", PDF_BYTES, "application/pdf")})

    resp = http.get("/talent/cand-aaaaaaaaaa1/resume", follow_redirects=False)

    assert resp.status_code == 302
    assert resp.headers["location"].startswith("https://cdn.example.com/resumes/")


def test_get_resume_still_streams_when_local(client, s3_client, monkeypatch) -> None:
    """没配对象存储的老数据：行为与 P6 完全一致（200 + inline PDF）。"""
    http, store = client
    store.save_resume("cand-bbbbbbbbbb2", PDF_BYTES, filename="old.pdf")
    monkeypatch.setattr(routes, "get_storage", lambda: None)

    resp = http.get("/talent/cand-bbbbbbbbbb2/resume")

    assert resp.status_code == 200
    assert resp.content == PDF_BYTES
    assert resp.headers["content-type"].startswith("application/pdf")


def test_get_resume_503_when_key_exists_but_no_storage(client, monkeypatch) -> None:
    http, store = client
    store.save_resume_ref(
        "cand-cccccccccc3",
        filename="r.pdf",
        size_bytes=len(PDF_BYTES),
        sha256=hashlib.sha256(PDF_BYTES).hexdigest(),
        object_key="resumes/2026/12/09/x-r.pdf",
        public_url="",
    )
    monkeypatch.setattr(routes, "get_storage", lambda: None)

    resp = http.get("/talent/cand-cccccccccc3/resume")

    assert resp.status_code == 503
    assert resp.json()["error"]["code"] == "STORAGE_UNAVAILABLE"


# ---------------------------------------------------------------- 3. 降级
class _BrokenStorage:
    backend = "s3"

    def upload_file(self, *args: Any, **kwargs: Any):
        raise StorageError("模拟网络中断")

    def generate_presigned_url(self, *args: Any, **kwargs: Any) -> str:  # pragma: no cover
        raise StorageError("模拟网络中断")


def test_upload_failure_degrades_to_local_blob(client, monkeypatch) -> None:
    http, store = client
    monkeypatch.setattr(routes, "get_storage", lambda: _BrokenStorage())

    resp = http.post("/resumes/ingest", files={"file": ("resume.pdf", PDF_BYTES, "application/pdf")})

    assert resp.status_code == 200  # 上云失败不能把摄取打成 500
    record = store.get_resume("cand-aaaaaaaaaa1")
    assert record["storage_backend"] == "local"
    assert record["object_key"] == ""
    assert record["content"] == PDF_BYTES


def test_no_storage_configured_still_works(client, monkeypatch) -> None:
    http, store = client
    monkeypatch.setattr(routes, "get_storage", lambda: None)

    resp = http.post("/resumes/ingest", files={"file": ("resume.pdf", PDF_BYTES, "application/pdf")})

    assert resp.status_code == 200
    assert store.get_resume("cand-aaaaaaaaaa1")["storage_backend"] == "local"


# ---------------------------------------------------------------- 4. 迁移脚本
def test_migration_uploads_and_clears_blob(tmp_path, s3_client, monkeypatch) -> None:
    db = tmp_path / "app.sqlite"
    store = TalentStore(db)
    store.save_resume("cand-dddddddddd4", PDF_BYTES, filename="迁移用.pdf")

    monkeypatch.setattr(
        migrate_script, "get_settings", lambda: _settings(s3_endpoint_url="", s3_public_domain="")
    )
    monkeypatch.setattr(
        migrate_script,
        "build_storage",
        lambda settings=None: _storage(s3_client, s3_public_domain=""),
    )

    code = migrate_script.migrate(db_path=db)

    assert code == 0
    record = store.get_resume("cand-dddddddddd4")
    assert record["object_key"].startswith("resumes/")
    assert record["content"] == b""
    assert s3_client.get_object(Bucket=BUCKET, Key=record["object_key"])["Body"].read() == PDF_BYTES

    # 幂等：再跑一次没有待迁移项，退出码仍 0
    assert migrate_script.migrate(db_path=db) == 0


def test_migration_keep_local_keeps_blob(tmp_path, s3_client, monkeypatch) -> None:
    db = tmp_path / "app.sqlite"
    store = TalentStore(db)
    store.save_resume("cand-eeeeeeeeee5", PDF_BYTES, filename="keep.pdf")
    monkeypatch.setattr(migrate_script, "get_settings", lambda: _settings())
    monkeypatch.setattr(migrate_script, "build_storage", lambda settings=None: _storage(s3_client))

    assert migrate_script.migrate(db_path=db, keep_local=True) == 0

    assert store.get_resume("cand-eeeeeeeeee5")["content"] == PDF_BYTES


def test_migration_exits_2_without_config(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(migrate_script, "get_settings", lambda: Settings())
    monkeypatch.setattr(migrate_script, "build_storage", lambda settings=None: None)

    assert migrate_script.migrate(db_path=tmp_path / "app.sqlite") == 2
