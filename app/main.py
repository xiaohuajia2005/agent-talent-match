"""FastAPI 应用入口：统一错误体、日志、路由挂载。

启动：
    .venv\\Scripts\\python.exe -m uvicorn app.main:app --reload --port 8000
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app import __version__
from app.api.routes import router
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


def create_app() -> FastAPI:
    settings = get_settings()
    _configure_logging(settings.log_level)

    app = FastAPI(
        title="agent-talent-match",
        version=__version__,
        description=(
            "P4：召回（P2）→ LangGraph 精判（P3）→ 人工门控 → 正式 MatchReport 落库（本阶段）。"
            "approve 后按 requirement.weight 纯计算加权得分（每条得分绑定已回查证据），"
            "报告写入独立 sqlite 业务库，与 checkpoint 解耦；"
            "查询接口 /match/reports/{report_id} 与 /match/reports?job_id= 只读。"
            "不含前端与批量异步任务（P5）。"
        ),
    )
    app.include_router(router)

    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        logging.getLogger("app.error").warning(
            "业务异常 %s %s -> %s(%s)", request.method, request.url.path, exc.code.value, exc.message
        )
        return JSONResponse(status_code=exc.status_code, content=exc.to_dict())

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
