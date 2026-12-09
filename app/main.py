"""FastAPI 应用入口：统一错误体、日志、路由挂载。

启动：
    .venv\\Scripts\\python.exe -m uvicorn app.main:app --reload --port 8000
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app import __version__
from app.api.routes import router
from app.auth.routes import admin_router, router as auth_router
from app.auth.store import get_auth_store
from app.config import get_settings
from app.errors import AppError, ErrorCode


def _serialize_errors(errors: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """把 pydantic/FastAPI 的校验错误转成可 JSON 序列化的结构。"""
    serialized: list[dict[str, Any]] = []
    for err in errors:
        ctx = err.get("ctx") or {}
        serialized.append(
            {
                "loc": [str(part) for part in err.get("loc", [])],
                "msg": err.get("msg"),
                "type": err.get("type"),
                "ctx": {k: str(v) for k, v in ctx.items()},
            }
        )
    return serialized


def _configure_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
    )


def _bootstrap_auth(settings) -> None:
    """启动自检：建表（构造 store 时 `CREATE TABLE IF NOT EXISTS`）+ 兜底管理员。"""
    store = get_auth_store()
    store.ensure_admin(settings.auth_admin_username, settings.auth_admin_password)
    if not settings.jwt_secret.strip():
        logging.getLogger("app.auth").warning(
            "未配置 JWT_SECRET，正在使用内置开发密钥；对外部署前务必在 .env 里换成随机长串"
        )


def create_app() -> FastAPI:
    settings = get_settings()
    _configure_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        _bootstrap_auth(settings)
        yield

    app = FastAPI(
        title="agent-talent-match",
        version=__version__,
        lifespan=lifespan,
        description=(
            "P7：在 P4 报告链路之上加 JWT 鉴权 + 邀请码注册 + 账号停用；"
            "业务端点（/resumes、/jobs、/talent、/match、/evidence）统一要求 Bearer token，"
            "账号管理端点仅 admin 可用。"
            "approve 后按 requirement.weight 纯计算加权得分（每条得分绑定已回查证据），"
            "报告写入独立 sqlite 业务库，与 checkpoint 解耦。"
        ),
    )
    app.include_router(router)
    app.include_router(auth_router)
    app.include_router(admin_router)

    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        logging.getLogger("app.error").warning(
            "业务异常 %s %s -> %s(%s)", request.method, request.url.path, exc.code.value, exc.message
        )
        return JSONResponse(
            status_code=exc.status_code, content=exc.to_dict(), headers=exc.headers or None
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        error = AppError(
            ErrorCode.VALIDATION_ERROR,
            "请求参数校验失败",
            status_code=422,
            details={"errors": _serialize_errors(exc.errors())},
        )
        return JSONResponse(status_code=422, content=error.to_dict())

    @app.exception_handler(Exception)
    async def handle_unexpected(request: Request, exc: Exception) -> JSONResponse:
        logging.getLogger("app.error").exception("未处理异常：%s %s", request.method, request.url.path)
        error = AppError(
            ErrorCode.INTERNAL_ERROR,
            "服务内部错误",
            status_code=500,
            details={"type": type(exc).__name__},
        )
        return JSONResponse(status_code=500, content=error.to_dict())

    @app.get("/", include_in_schema=False)
    def root() -> dict[str, Any]:
        return {"app": settings.app_name, "version": __version__, "docs": "/docs"}

    return app


app = create_app()
