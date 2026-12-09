"""鉴权与账号管理接口（P7）。

- `POST /auth/login`     公开：用户名 + 口令 → JWT
- `POST /auth/register`  公开但必须带有效邀请码（一次性）
- `GET  /auth/me`        登录后自检：前端拿它验证 token 还有效
- `POST /invitations`    仅 admin：生成邀请码
- `GET  /invitations`    仅 admin：列出邀请码（便于排查「码给谁了」）
- `GET  /users`          仅 admin：用户列表（不含口令 hash）
- `PATCH /users/{id}/status` 仅 admin：启用/停用
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Path
from pydantic import BaseModel, Field

from app.auth.deps import get_current_user, require_admin
from app.auth.security import create_access_token, generate_invitation_code
from app.auth.store import AuthStore, get_auth_store, public_user
from app.errors import AppError, ErrorCode

router = APIRouter(prefix="/auth", tags=["auth"])
admin_router = APIRouter(tags=["admin"])

USERNAME_PATTERN = r"^[A-Za-z0-9_.-]{3,32}$"


def _store() -> AuthStore:
    return get_auth_store()


# ---------- 公开：登录 / 注册 ----------
class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1, max_length=256)


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: dict[str, Any]


@router.post("/login", response_model=LoginResponse)
def login(payload: LoginRequest) -> LoginResponse:
    """口令校验通过后签发 JWT；用户不存在与口令错误返回同一个错误码。"""
    from app.config import get_settings

    settings = get_settings()
    user = _store().authenticate(payload.username, payload.password)
    token = create_access_token(user["username"], user["role"], settings=settings)
    return LoginResponse(
        access_token=token,
        expires_in=settings.jwt_expire_minutes * 60,
        user=public_user(user),
    )


class RegisterRequest(BaseModel):
    username: str = Field(..., pattern=USERNAME_PATTERN, description="3–32 位字母/数字/_.-")
    password: str = Field(..., min_length=6, max_length=128, description="至少 6 位")
    invite_code: str = Field(..., min_length=6, max_length=64)


@router.post("/register", status_code=201)
def register(payload: RegisterRequest) -> dict[str, Any]:
    """凭邀请码注册：码必须存在、未使用、未过期；成功后码立即作废。"""
    user = _store().register_with_invitation(
        payload.username, payload.password, payload.invite_code.strip()
    )
    return {"user": public_user(user), "message": "注册成功，请用该账号登录"}


@router.get("/me")
def me(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    """前端启动时用它验证 token 是否还有效（失效则回登录页）。"""
    return {"user": public_user(user)}


# ---------- 管理员：邀请码 ----------
class InvitationRequest(BaseModel):
    expires_in_days: int | None = Field(
        None, ge=1, le=365, description="有效期天数；不传则永不过期（仍是一次性）"
    )
    count: int = Field(1, ge=1, le=20, description="一次生成几个，便于批量发")


@admin_router.post("/invitations", status_code=201)
def create_invitation(
    payload: InvitationRequest,
    admin: dict[str, Any] = Depends(require_admin),
) -> dict[str, Any]:
    """生成邀请码：明文 code 只在这一次返回，库里存明文（需要它做唯一键与人工核对）。"""
    store = _store()
    created = []
    for _ in range(payload.count):
        code = generate_invitation_code()
        created.append(
            store.create_invitation(
                code, created_by=admin["username"], expires_in_days=payload.expires_in_days
            )
        )
    return {"invitations": created, "count": len(created)}


@admin_router.get("/invitations")
def list_invitations(
    limit: int = 100,
    _admin: dict[str, Any] = Depends(require_admin),
) -> dict[str, Any]:
    items = _store().list_invitations(limit=max(1, min(limit, 500)))
    return {"invitations": items, "count": len(items)}


# ---------- 管理员：用户 ----------
@admin_router.get("/users")
def list_users(_admin: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    users = _store().list_users()
    return {"users": users, "count": len(users)}


class UserStatusRequest(BaseModel):
    is_active: bool


@admin_router.patch("/users/{user_id}/status")
def update_user_status(
    payload: UserStatusRequest,
    user_id: int = Path(..., ge=1),
    admin: dict[str, Any] = Depends(require_admin),
) -> dict[str, Any]:
    """启用/停用账号。管理员不能停用自己（避免把唯一的管理员锁在门外）。"""
    if user_id == admin["id"] and not payload.is_active:
        raise AppError(
            ErrorCode.FORBIDDEN,
            "不能停用当前登录的管理员自己",
            status_code=403,
            details={"user_id": user_id},
        )
    return {"user": _store().set_active(user_id, payload.is_active)}
