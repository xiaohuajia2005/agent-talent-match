"""P10.1：管理员口令不再有兜底默认值，缺配置就拒绝启动。

这里刻意用 `Settings(_env_file=None)`：本机 `.env` 里放着真实的部署口令，
不清掉它的话「缺变量」的场景根本构造不出来，测出来的绿是假的。
"""

from __future__ import annotations

import logging

import pytest
from pydantic import ValidationError

from app.config import Settings


def test_missing_admin_password_refuses_to_boot(monkeypatch: pytest.MonkeyPatch) -> None:
    """没有 AUTH_ADMIN_PASSWORD 就抛异常，且报错里点名缺的是哪个变量。"""
    monkeypatch.delenv("AUTH_ADMIN_PASSWORD", raising=False)

    with pytest.raises(ValidationError) as excinfo:
        Settings(_env_file=None)

    message = str(excinfo.value)
    assert "AUTH_ADMIN_PASSWORD" in message
    assert "拒绝启动" in message


def test_blank_admin_password_refuses_to_boot(monkeypatch: pytest.MonkeyPatch) -> None:
    """只填空白等同于没填：不能靠一个空格把校验绕过去。"""
    monkeypatch.setenv("AUTH_ADMIN_PASSWORD", "   ")

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_weak_admin_password_only_warns(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """弱口令/占位符仍然放行（本地演示要用），但启动日志必须喊一声。"""
    monkeypatch.setenv("AUTH_ADMIN_PASSWORD", "change-me-before-deploy")

    with caplog.at_level(logging.WARNING, logger="app.config"):
        settings = Settings(_env_file=None)

    assert settings.auth_admin_password == "change-me-before-deploy"
    assert any("弱口令" in record.getMessage() for record in caplog.records)


def test_strong_admin_password_is_silent(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("AUTH_ADMIN_PASSWORD", "Zx9-short-but-not-in-blocklist")

    with caplog.at_level(logging.WARNING, logger="app.config"):
        settings = Settings(_env_file=None)

    assert settings.auth_admin_password == "Zx9-short-but-not-in-blocklist"
    assert not [r for r in caplog.records if "弱口令" in r.getMessage()]
