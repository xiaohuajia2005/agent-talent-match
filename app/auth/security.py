"""口令哈希与 JWT 签发/校验（纯函数，不碰数据库）。

口令：passlib 的 bcrypt（每口令独立盐，库里只存 hash）。
Token：python-jose HS256，payload 带 sub（用户名）、role（签发时的角色）、exp。
角色以**数据库**为准（见 app/auth/deps.py），token 里的 role 只是给前端展示用的快照。
"""

from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from jose import JWTError, jwt
from passlib.context import CryptContext

from app.config import Settings, get_settings
from app.errors import AppError, ErrorCode

# `truncate_error=False`：bcrypt 只吃前 72 字节，超长口令截断而不是抛错（与本项目历史行为一致）
_pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto", bcrypt__truncate_error=False)


def hash_password(password: str) -> str:
    return _pwd_context.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """任何异常都当校验失败：坏 hash 不该把登录接口打成 500。"""
    try:
        return _pwd_context.verify(password, password_hash)
    except (ValueError, TypeError):
        return False


def create_access_token(
    username: str,
    role: str,
    *,
    settings: Settings | None = None,
    expires_minutes: int | None = None,
    token_version: int = 0,
) -> str:
    """签发 JWT；`tv` 是「账号凭据版本」，改密/重置后自增，旧 token 立即失效（P10）。"""
    s = settings or get_settings()
    minutes = expires_minutes if expires_minutes is not None else s.jwt_expire_minutes
    now = datetime.now(timezone.utc)
    payload: dict[str, Any] = {
        "sub": username,
        "role": role,
        "tv": int(token_version),
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=minutes)).timestamp()),
    }
    return jwt.encode(payload, s.jwt_secret_or_dev, algorithm=s.jwt_algorithm)


def decode_access_token(token: str, *, settings: Settings | None = None) -> dict[str, Any]:
    """解不开 / 过期 → 401；这里只负责「token 是不是我们签的」。"""
    s = settings or get_settings()
    try:
        return jwt.decode(token, s.jwt_secret_or_dev, algorithms=[s.jwt_algorithm])
    except JWTError as exc:
        raise AppError(
            ErrorCode.UNAUTHORIZED,
            "Token 无效或已过期，请重新登录",
            status_code=401,
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc


def generate_invitation_code(length: int = 16) -> str:
    """邀请码：大写字母 + 数字，排除易混的 0/O/1/I。"""
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "".join(secrets.choice(alphabet) for _ in range(length))


# 临时口令用的字符集：同样排除 0/O/1/I/l，管理员要在电话里念给员工，别让人猜错
TEMP_PASSWORD_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZabcdefghjkmnpqrstuvwxyz23456789"


def generate_temp_password(length: int = 8) -> str:
    """管理员重置密码时用：8 位随机临时口令（明文只回给管理员一次）。"""
    return "".join(secrets.choice(TEMP_PASSWORD_ALPHABET) for _ in range(length))
