"""FastAPI 依赖：`get_current_user` / `require_admin`。

用法：
    @protected.get("/jobs")                          # 路由组统一挂 get_current_user
    @router.post("/invitations", dependencies=[Depends(require_admin)])  # 仅管理员

两个约定：
1. **角色以数据库为准**，不信 token 里的 role：管理员把某人停用/降权后立刻生效，
   不用等 token 过期。
2. 401 与 403 分清楚：没带 token / token 坏 → 401；身份没问题但权限不够 → 403。
"""

from __future__ import annotations

from typing import Any

from fastapi import Depends, Query, Request

from app.auth.security import decode_access_token
from app.auth.store import get_auth_store
from app.errors import AppError, ErrorCode


def _bearer_token(request: Request) -> str | None:
    header = request.headers.get("Authorization") or ""
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return None
    return token.strip()


def _load_user(token: str | None) -> dict[str, Any]:
    if not token:
        raise AppError(
            ErrorCode.UNAUTHORIZED,
            "缺少访问令牌：请在请求头带上 Authorization: Bearer <token>",
            status_code=401,
            headers={"WWW-Authenticate": "Bearer"},
        )
    payload = decode_access_token(token)
    username = str(payload.get("sub") or "")
    user = get_auth_store().get_by_username(username) if username else None
    if user is None:
        raise AppError(
            ErrorCode.UNAUTHORIZED,
            "Token 对应用户不存在，请重新登录",
            status_code=401,
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not user["is_active"]:
        raise AppError(ErrorCode.USER_DISABLED, "账号已被停用，请联系管理员", status_code=403)
    # P10：改密/被管理员重置后 token 版本自增，手里那枚旧 token 立刻失效
    if int(payload.get("tv") or 0) != int(user.get("token_version") or 0):
        raise AppError(
            ErrorCode.UNAUTHORIZED,
            "密码已变更，请用新密码重新登录",
            status_code=401,
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


def get_current_user(request: Request) -> dict[str, Any]:
    """校验 Bearer token 并把用户从库里读回来；停用的账号一律 403。"""
    user = _load_user(_bearer_token(request))
    request.state.user = user
    return user


def get_current_user_allow_query_token(
    request: Request,
    token: str | None = Query(None, description="仅浏览器直连场景（iframe / 下载）使用"),
) -> dict[str, Any]:
    """给「浏览器直接 GET」的端点（简历原件）用：除了请求头，也接受 `?token=`。

    iframe / `<a download>` 这类请求带不了自定义请求头，只能把 token 放 query。
    代价是 token 会进 URL（后端访问日志、浏览器历史），所以只给这一个端点开；
    正式部署应改用短时效的专用下载票据（见 docs/auth.md 的「已知取舍」）。
    """
    user = _load_user(_bearer_token(request) or (token or None))
    request.state.user = user
    return user


def require_admin(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    if user.get("role") != "admin":
        raise AppError(
            ErrorCode.FORBIDDEN,
            "该操作仅管理员可用",
            status_code=403,
            details={"required_role": "admin", "role": user.get("role")},
        )
    return user
