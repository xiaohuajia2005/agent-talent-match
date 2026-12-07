"""部署相关配置的门禁：监听地址、地址注入、穿透脚本与 secrets 模板。

这些用例只读文件与环境变量，不启服务、不联网。
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from app.web.api_client import MatchApi
from app.web.config import WebConfig

ROOT = Path(__file__).resolve().parents[1]
WEB_DIR = ROOT / "app" / "web"

# 任何一条环境变量泄漏进用例都会让断言互相打架，统一清掉
_ENV_KEYS = [
    "ATM_API_BASE_URL",
    "ATM_PUBLIC_API_BASE_URL",
    "ATM_API_HOST",
    "ATM_API_PORT",
    "ATM_QDRANT_URL",
    "ATM_QDRANT_HOST",
    "ATM_QDRANT_PORT",
    "ATM_OLLAMA_URL",
    "ATM_OLLAMA_HOST",
    "ATM_OLLAMA_PORT",
    "ATM_EMBEDDING_MODEL",
]


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in _ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


def test_default_base_url_is_local_and_public_mirrors_it() -> None:
    config = WebConfig.from_env()

    assert config.api_base_url == "http://127.0.0.1:8080"
    assert config.public_api_base_url == config.api_base_url


def test_env_base_url_drives_both_server_and_browser(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ATM_API_BASE_URL", "https://api-abc.trycloudflare.com/")

    config = WebConfig.from_env()

    assert config.api_base_url == "https://api-abc.trycloudflare.com"
    assert config.public_api_base_url == "https://api-abc.trycloudflare.com"


def test_public_base_url_can_differ_from_server_base(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ATM_API_BASE_URL", "http://localhost:8080")
    monkeypatch.setenv("ATM_PUBLIC_API_BASE_URL", "https://api-abc.trycloudflare.com")

    config = WebConfig.from_env()

    assert config.api_base_url == "http://localhost:8080"
    assert config.public_api_base_url == "https://api-abc.trycloudflare.com"


def test_host_and_port_compose_base_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ATM_API_HOST", "0.0.0.0")
    monkeypatch.setenv("ATM_API_PORT", "9000")

    config = WebConfig.from_env()

    assert config.api_base_url == "http://0.0.0.0:9000"


def test_secrets_used_when_env_absent() -> None:
    config = WebConfig.from_env({"ATM_API_BASE_URL": "https://secret-backend.example.com"})

    assert config.api_base_url == "https://secret-backend.example.com"


def test_env_wins_over_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ATM_API_BASE_URL", "http://from-env:8080")

    config = WebConfig.from_env({"ATM_API_BASE_URL": "http://from-secrets:8080"})

    assert config.api_base_url == "http://from-env:8080"


def test_api_client_exposes_browser_facing_base() -> None:
    config = WebConfig(api_base_url="http://localhost:8080", public_api_base_url="https://pub.example.com")

    client = MatchApi(config=config)

    assert client.base_url == "http://localhost:8080"
    assert client.public_base_url == "https://pub.example.com"


def test_api_client_runtime_override_keeps_browser_base_in_sync() -> None:
    """设置页改地址时，浏览器侧地址跟着走，否则 PDF 预览会退回旧域名。"""
    config = WebConfig(api_base_url="http://localhost:8080", public_api_base_url="https://old.example.com")

    client = MatchApi("http://192.168.1.20:8080", config=config)

    assert client.public_base_url == "http://192.168.1.20:8080"


def _loopback_literals(path: Path) -> list[str]:
    """只看真正的字符串字面量：注释与模块/函数 docstring 不算硬编码。

    用 ast 而不是正则，是为了让「注释里解释 127.0.0.1 为什么不能用」这类说明
    不会把用例带红，同时又抓得到拼接进 URL 的常量。
    """
    tree = ast.parse(path.read_text(encoding="utf-8"))
    docstrings: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = getattr(node, "body", [])
            if (
                body
                and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)
            ):
                docstrings.add(id(body[0].value))

    pattern = re.compile(r"127\.0\.0\.1|localhost")
    hits: list[str] = []
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in docstrings
            and pattern.search(node.value)
        ):
            hits.append(node.value)
    return hits


def test_frontend_has_no_scattered_loopback_literals() -> None:
    """回环地址只允许出现在 config.py 的唯一兜底常量上，别处一律走配置。"""
    offenders: list[str] = []

    for path in WEB_DIR.rglob("*.py"):
        hits = _loopback_literals(path)
        if not hits:
            continue
        rel = path.relative_to(ROOT).as_posix()
        if rel == "app/web/config.py" and hits == ["127.0.0.1"]:
            continue
        offenders.append(f"{rel}:{hits}")

    assert offenders == []


def test_streamlit_config_listens_on_all_interfaces() -> None:
    text = (ROOT / ".streamlit" / "config.toml").read_text(encoding="utf-8")

    assert 'address = "0.0.0.0"' in text
    assert "port = 8502" in text
    # 隧道域名与源站不同源，关掉 XSRF 才能正常提交表单
    assert "enableXsrfProtection = false" in text


def test_start_script_binds_all_interfaces() -> None:
    text = (ROOT / "run_web.ps1").read_text(encoding="utf-8")

    assert '"--server.address", "0.0.0.0"' in text
    assert "ATM_API_BASE_URL" in text


def test_public_share_scripts_exist_for_both_shells() -> None:
    ps1 = ROOT / "scripts" / "share_public.ps1"
    sh = ROOT / "scripts" / "share_public.sh"

    assert ps1.is_file() and sh.is_file()

    ps1_text = ps1.read_text(encoding="utf-8")
    sh_text = sh.read_text(encoding="utf-8")
    for text in (ps1_text, sh_text):
        assert "cloudflared" in text
        assert "trycloudflare" in text
        assert "ATM_PUBLIC_API_BASE_URL" in text
    assert "tunnel --url" in sh_text


def test_secrets_example_is_committable_and_documented() -> None:
    example = ROOT / ".streamlit" / "secrets.toml.example"

    assert example.is_file()
    text = example.read_text(encoding="utf-8")
    assert "ATM_API_BASE_URL" in text
    assert "ATM_PUBLIC_API_BASE_URL" in text
    # 模板里不能出现真实 key 的样子
    assert "sk-" not in text
