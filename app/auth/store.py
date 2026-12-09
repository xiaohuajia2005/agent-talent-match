"""账号与邀请码仓储（P7）：`users` + `invitation_codes` 两张表。

为什么放 sqlite、和报告库同一个文件：
- 项目已经有 `ReportStore` 这套「一个文件两张表、独立连接、写锁保护」的成熟做法；
- 账号量级是「一个小团队」，不需要引入 Postgres；
- 默认与报告库同库（`data/app.sqlite`），要分开就把 `AUTH_DB_PATH` 指到别的文件。

口令只存 bcrypt hash；`invitation_codes` 是一次性的，消费时用 `UPDATE ... WHERE is_used=0`
做条件更新，靠 rowcount 判断有没有被并发抢走。
"""

from __future__ import annotations

import logging
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from app.auth.security import hash_password, verify_password
from app.config import Settings, get_settings
from app.errors import AppError, ErrorCode
from app.report.store import resolve_db_path

logger = logging.getLogger(__name__)

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role          TEXT NOT NULL DEFAULT 'user',
    is_active     INTEGER NOT NULL DEFAULT 1,
    display_name  TEXT,
    token_version INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS invitation_codes (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    code        TEXT NOT NULL UNIQUE,
    is_used     INTEGER NOT NULL DEFAULT 0,
    expires_at  TEXT,
    created_by  TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    used_by     TEXT,
    used_at     TEXT
);
CREATE INDEX IF NOT EXISTS idx_invitation_unused
    ON invitation_codes(is_used, expires_at);
"""

ROLES = ("admin", "user")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(moment: datetime) -> str:
    return moment.replace(microsecond=0).isoformat()


def _parse_iso(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _row_to_user(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "username": row["username"],
        "display_name": row["display_name"] or row["username"],
        "password_hash": row["password_hash"],
        "role": row["role"],
        "is_active": bool(row["is_active"]),
        "token_version": int(row["token_version"] or 0),
        "created_at": row["created_at"],
    }


def public_user(user: dict[str, Any]) -> dict[str, Any]:
    """对外视图：绝不带 password_hash，也不暴露 token_version（内部版本号）。"""
    return {
        key: value
        for key, value in user.items()
        if key not in {"password_hash", "token_version"}
    }


class AuthStore:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(SCHEMA_SQL)
            self._migrate_locked()
            self._conn.commit()
        logger.info("账号库就绪：%s", self.path)

    def _migrate_locked(self) -> None:
        """老库补列（P10）：`display_name` 与 `token_version`。

        sqlite 的 ADD COLUMN 是幂等的「先看有没有」，`CREATE TABLE IF NOT EXISTS`
        对已存在的表不会补列，所以必须显式做一次。
        """
        columns = {row["name"] for row in self._conn.execute("PRAGMA table_info(users)")}
        if "display_name" not in columns:
            self._conn.execute("ALTER TABLE users ADD COLUMN display_name TEXT")
            logger.info("账号库迁移：已补 users.display_name")
        if "token_version" not in columns:
            self._conn.execute(
                "ALTER TABLE users ADD COLUMN token_version INTEGER NOT NULL DEFAULT 0"
            )
            logger.info("账号库迁移：已补 users.token_version")

    @classmethod
    def from_settings(cls, settings: Settings | None = None) -> "AuthStore":
        settings = settings or get_settings()
        raw = settings.auth_db_path.strip()
        path = Path(raw) if raw else resolve_db_path(settings)
        if not path.is_absolute():
            path = Path(__file__).resolve().parents[2] / path
        return cls(path)

    # ---------- 用户 ----------
    def get_by_username(self, username: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM users WHERE username = ?", (username,)
            ).fetchone()
        return _row_to_user(row) if row else None

    def get_by_id(self, user_id: int) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        return _row_to_user(row) if row else None

    def list_users(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM users ORDER BY id").fetchall()
        return [public_user(_row_to_user(row)) for row in rows]

    def create_user(
        self, username: str, password: str, *, role: str = "user"
    ) -> dict[str, Any]:
        """建号；用户名重复抛 USERNAME_TAKEN（唯一索引兜底并发）。"""
        if role not in ROLES:
            raise AppError(ErrorCode.BAD_REQUEST, f"非法角色：{role}", status_code=422)
        now = _iso(_now())
        password_hash = hash_password(password)
        try:
            with self._lock:
                cursor = self._conn.execute(
                    "INSERT INTO users (username, password_hash, role, is_active, created_at)"
                    " VALUES (?, ?, ?, 1, ?)",
                    (username, password_hash, role, now),
                )
                self._conn.commit()
                user_id = int(cursor.lastrowid or 0)
        except sqlite3.IntegrityError as exc:
            raise AppError(
                ErrorCode.USERNAME_TAKEN,
                f"用户名已被占用：{username}",
                status_code=409,
                details={"username": username},
            ) from exc
        created = self.get_by_id(user_id)
        assert created is not None  # 刚插入的行必然可读
        return created

    def authenticate(self, username: str, password: str) -> dict[str, Any]:
        """口令校验：用户不存在与口令错误返回同一个错误码，不泄露哪个用户名存在。"""
        user = self.get_by_username(username)
        if user is None or not verify_password(password, user["password_hash"]):
            raise AppError(
                ErrorCode.INVALID_CREDENTIALS,
                "用户名或密码错误",
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )
        if not user["is_active"]:
            raise AppError(
                ErrorCode.USER_DISABLED,
                "账号已被停用，请联系管理员",
                status_code=403,
            )
        return user

    def set_active(self, user_id: int, active: bool) -> dict[str, Any]:
        with self._lock:
            cursor = self._conn.execute(
                "UPDATE users SET is_active = ? WHERE id = ?", (1 if active else 0, user_id)
            )
            self._conn.commit()
            if cursor.rowcount == 0:
                raise AppError(
                    ErrorCode.USER_NOT_FOUND,
                    f"用户不存在：{user_id}",
                    status_code=404,
                    details={"user_id": user_id},
                )
        user = self.get_by_id(user_id)
        assert user is not None
        return public_user(user)

    # ---------- 生命周期：改名 / 改密 / 重置（P10） ----------
    def set_display_name(self, user_id: int, display_name: str) -> dict[str, Any]:
        """只改显示名，`username` 是登录凭据、绝不跟着变。"""
        name = (display_name or "").strip()
        if not name:
            raise AppError(ErrorCode.BAD_REQUEST, "显示名称不能为空", status_code=422)
        if len(name) > 32:
            raise AppError(ErrorCode.BAD_REQUEST, "显示名称最多 32 个字符", status_code=422)
        with self._lock:
            cursor = self._conn.execute(
                "UPDATE users SET display_name = ? WHERE id = ?", (name, user_id)
            )
            self._conn.commit()
            if cursor.rowcount == 0:
                raise AppError(
                    ErrorCode.USER_NOT_FOUND,
                    f"用户不存在：{user_id}",
                    status_code=404,
                    details={"user_id": user_id},
                )
        user = self.get_by_id(user_id)
        assert user is not None
        return public_user(user)

    def change_password(
        self, user_id: int, old_password: str, new_password: str
    ) -> dict[str, Any]:
        """用户自助改密：先验旧口令，再换 hash 并把 token 版本 +1（旧 token 立即作废）。"""
        user = self.get_by_id(user_id)
        if user is None:
            raise AppError(
                ErrorCode.USER_NOT_FOUND, f"用户不存在：{user_id}", status_code=404,
                details={"user_id": user_id},
            )
        if not verify_password(old_password or "", user["password_hash"]):
            raise AppError(
                ErrorCode.PASSWORD_MISMATCH,
                "旧密码不正确",
                status_code=400,
                details={"user_id": user_id},
            )
        self._write_password(user_id, new_password)
        updated = self.get_by_id(user_id)
        assert updated is not None
        return public_user(updated)

    def reset_password(self, user_id: int, new_password: str | None = None) -> dict[str, Any]:
        """管理员重置：不传新口令就生成 8 位临时口令，明文随返回值一起带走。"""
        from app.auth.security import generate_temp_password

        user = self.get_by_id(user_id)
        if user is None:
            raise AppError(
                ErrorCode.USER_NOT_FOUND, f"用户不存在：{user_id}", status_code=404,
                details={"user_id": user_id},
            )
        plain = (new_password or "").strip() or generate_temp_password()
        if len(plain) < 6:
            raise AppError(ErrorCode.BAD_REQUEST, "新密码至少 6 位", status_code=422)
        self._write_password(user_id, plain)
        updated = self.get_by_id(user_id)
        assert updated is not None
        return {"user": public_user(updated), "password": plain}

    def _write_password(self, user_id: int, password: str) -> None:
        password_hash = hash_password(password)
        with self._lock:
            self._conn.execute(
                "UPDATE users SET password_hash = ?, token_version = token_version + 1"
                " WHERE id = ?",
                (password_hash, user_id),
            )
            self._conn.commit()

    def ensure_admin(self, username: str, password: str) -> dict[str, Any]:
        """启动时调用：管理员不存在就建；已存在则只补齐 role，绝不覆盖已改过的密码。"""
        existing = self.get_by_username(username)
        if existing is not None:
            if existing["role"] != "admin":
                with self._lock:
                    self._conn.execute(
                        "UPDATE users SET role = 'admin' WHERE id = ?", (existing["id"],)
                    )
                    self._conn.commit()
                logger.info("已把 %s 提升为 admin", username)
            return public_user(existing)
        user = self.create_user(username, password, role="admin")
        logger.info("已创建默认管理员：%s", username)
        return public_user(user)

    # ---------- 邀请码 ----------
    def create_invitation(
        self,
        code: str,
        *,
        created_by: str,
        expires_in_days: int | None = None,
    ) -> dict[str, Any]:
        expires_at = (
            _iso(_now() + timedelta(days=expires_in_days)) if expires_in_days else None
        )
        with self._lock:
            cursor = self._conn.execute(
                "INSERT INTO invitation_codes (code, is_used, expires_at, created_by, created_at)"
                " VALUES (?, 0, ?, ?, ?)",
                (code, expires_at, created_by, _iso(_now())),
            )
            self._conn.commit()
            invitation_id = int(cursor.lastrowid or 0)
        return {
            "id": invitation_id,
            "code": code,
            "is_used": False,
            "expires_at": expires_at,
            "created_by": created_by,
            "created_at": _iso(_now()),
        }

    def check_invitation(self, code: str) -> dict[str, Any]:
        """只读校验（给报错用）；真正的消费在 register_with_invitation 里原子完成。"""
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM invitation_codes WHERE code = ?", (code,)
            ).fetchone()
        if row is None:
            raise AppError(
                ErrorCode.INVITE_INVALID,
                "邀请码不存在",
                status_code=400,
                details={"code": code},
            )
        if row["is_used"]:
            raise AppError(
                ErrorCode.INVITE_USED,
                "邀请码已被使用",
                status_code=400,
                details={"code": code},
            )
        expires_at = _parse_iso(row["expires_at"])
        if expires_at is not None and expires_at <= _now():
            raise AppError(
                ErrorCode.INVITE_INVALID,
                "邀请码已过期",
                status_code=400,
                details={"code": code, "expires_at": row["expires_at"]},
            )
        return dict(row)

    def list_invitations(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM invitation_codes ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(row) for row in rows]

    def register_with_invitation(
        self, username: str, password: str, code: str
    ) -> dict[str, Any]:
        """注册：校验邀请码 → 建号（role=user）→ 同一事务里把邀请码标记为已用。

        顺序很关键：先建号再消费码，两者在同一个事务里，任何一步失败都整体回滚，
        不会出现「码被吃掉但用户没建成」。
        """
        self.check_invitation(code)
        password_hash = hash_password(password)
        now = _iso(_now())
        with self._lock:
            try:
                cursor = self._conn.execute(
                    "INSERT INTO users (username, password_hash, role, is_active, created_at)"
                    " VALUES (?, ?, 'user', 1, ?)",
                    (username, password_hash, now),
                )
                updated = self._conn.execute(
                    "UPDATE invitation_codes SET is_used = 1, used_by = ?, used_at = ?"
                    " WHERE code = ? AND is_used = 0",
                    (username, now, code),
                )
                if updated.rowcount == 0:  # 并发下被抢走了
                    self._conn.rollback()
                    raise AppError(
                        ErrorCode.INVITE_USED,
                        "邀请码已被使用",
                        status_code=400,
                        details={"code": code},
                    )
                self._conn.commit()
                user_id = int(cursor.lastrowid or 0)
            except sqlite3.IntegrityError as exc:
                self._conn.rollback()
                raise AppError(
                    ErrorCode.USERNAME_TAKEN,
                    f"用户名已被占用：{username}",
                    status_code=409,
                    details={"username": username},
                ) from exc
        user = self.get_by_id(user_id)
        assert user is not None
        return user


_store: AuthStore | None = None
_store_lock = threading.Lock()


def get_auth_store() -> AuthStore:
    """进程内单例；测试里改环境变量后调 `reset_auth_store()`。"""
    global _store
    with _store_lock:
        if _store is None:
            _store = AuthStore.from_settings()
        return _store


def reset_auth_store() -> None:
    global _store
    with _store_lock:
        _store = None
