"""pytest 全局配置：默认 mock 后端，绝不消耗 token、绝不访问网络。"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

os.environ.setdefault("MOCK_LLM", "true")
os.environ.setdefault("MOCK_EMBEDDING", "true")
os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("QDRANT_COLLECTION_CANDIDATES", "test_candidates")
os.environ.setdefault("QDRANT_COLLECTION_JOBS", "test_jobs")
os.environ.setdefault("QDRANT_COLLECTION_CHUNKS", "test_chunks")
# P3：单测一律用内存 checkpoint，避免在仓库里留下 data/checkpoints.sqlite
os.environ.setdefault("LANGGRAPH_CHECKPOINT_BACKEND", "memory")
# P4：报告业务库默认落到系统临时目录，仓库保持干净
# （checkpoint 不动：默认 memory 后端，且集成测试会显式指定 tmp_path）
_TMP_DATA = Path(tempfile.mkdtemp(prefix="atm-pytest-"))
os.environ.setdefault("SQLITE_PATH", str(_TMP_DATA / "app.sqlite"))
os.environ.setdefault("REPORT_DB_PATH", str(_TMP_DATA / "app.sqlite"))
# P8：本机 .env 里有真阿里云 OSS 凭证，pydantic-settings 会把 .env 读进来，
# 导致单测真的往生产桶里传文件、走 302 去外网。这里统一压成空串（空串优先于 .env），
# 让所有用例默认走「无对象存储」分支；要测云端形态的用例自己显式传 Settings 或打桩。
for _key in (
    "S3_ENDPOINT_URL",
    "S3_ACCESS_KEY",
    "S3_SECRET_KEY",
    "S3_BUCKET_NAME",
    "S3_PUBLIC_DOMAIN",
    "STORAGE_BACKEND",
):
    os.environ.setdefault(_key, "")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture()
def settings():
    get_settings.cache_clear()
    yield get_settings()
    get_settings.cache_clear()


@pytest.fixture()
def client() -> TestClient:
    return TestClient(app)
