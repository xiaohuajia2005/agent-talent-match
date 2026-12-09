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
# P7：账号库同样落临时目录，且用固定的测试密钥（不读 .env，避免污染生产账号库）
os.environ.setdefault("AUTH_DB_PATH", str(_TMP_DATA / "auth.sqlite"))
os.environ.setdefault("JWT_SECRET", "pytest-secret-not-for-production")
# P10.1：app.config 不再给 AUTH_ADMIN_PASSWORD 兜底默认值（没配就拒绝启动），
# 所以测试必须自己给一个。`setdefault` 而不是硬写，便于本地临时覆盖；
# 环境变量的优先级高于 .env，本地那套 admin 账号库不会被这里带偏。
os.environ.setdefault("AUTH_ADMIN_PASSWORD", "pytest-admin-not-for-production")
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

ADMIN_USERNAME = "admin"
# 与上面注入的 AUTH_ADMIN_PASSWORD 保持一致：用例里不要再写字面量口令
ADMIN_PASSWORD = os.environ["AUTH_ADMIN_PASSWORD"]


@pytest.fixture()
def settings():
    get_settings.cache_clear()
    yield get_settings()
    get_settings.cache_clear()


# ---------- P7 鉴权基建 ----------
@pytest.fixture(scope="session")
def auth_store():
    """整个测试会话共用一个账号库（临时文件），并保证有默认管理员。"""
    from app.auth.store import get_auth_store

    store = get_auth_store()
    store.ensure_admin(ADMIN_USERNAME, ADMIN_PASSWORD)
    return store


@pytest.fixture(scope="session")
def admin_token(auth_store) -> str:
    from app.auth.security import create_access_token

    user = auth_store.get_by_username(ADMIN_USERNAME)
    assert user is not None
    return create_access_token(user["username"], user["role"])


@pytest.fixture()
def admin_headers(admin_token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {admin_token}"}


@pytest.fixture()
def anon_client(auth_store) -> TestClient:
    """不带任何凭据的客户端：用来验证 401。依赖 auth_store 只为确保默认管理员已存在。"""
    return TestClient(app)


@pytest.fixture()
def authed_client(admin_headers: dict[str, str]) -> TestClient:
    """默认管理员身份的客户端：业务接口用例都该用它。"""
    return TestClient(app, headers=admin_headers)


@pytest.fixture()
def client(admin_headers: dict[str, str]) -> TestClient:
    """历史名字保留：P7 起等同 authed_client，所以 350+ 个老用例不用改调用方式。"""
    return TestClient(app, headers=admin_headers)
