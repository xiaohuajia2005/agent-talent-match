"""统一业务异常与稳定错误码（契约见 ADR-0003 §2.7）。"""

from __future__ import annotations

from enum import Enum
from typing import Any


class ErrorCode(str, Enum):
    # 文件与解析
    UNSUPPORTED_FILE_TYPE = "UNSUPPORTED_FILE_TYPE"
    FILE_TOO_LARGE = "FILE_TOO_LARGE"
    PDF_PARSE_FAILED = "PDF_PARSE_FAILED"
    PDF_EMPTY = "PDF_EMPTY"
    PDF_SCANNED = "PDF_SCANNED"
    CONTRACT_VALIDATION_FAILED = "CONTRACT_VALIDATION_FAILED"

    # LLM
    LLM_NOT_CONFIGURED = "LLM_NOT_CONFIGURED"
    LLM_ALL_BACKENDS_FAILED = "LLM_ALL_BACKENDS_FAILED"
    LLM_OUTPUT_INVALID = "LLM_OUTPUT_INVALID"

    # Embedding
    EMBEDDING_FAILED = "EMBEDDING_FAILED"
    EMBEDDING_DIM_MISMATCH = "EMBEDDING_DIM_MISMATCH"

    # 向量库
    QDRANT_UNAVAILABLE = "QDRANT_UNAVAILABLE"

    # 证据
    EVIDENCE_VERIFY_FAILED = "EVIDENCE_VERIFY_FAILED"

    # Agent / 人工门控（P3，ADR-0005 §2.7）
    SESSION_NOT_FOUND = "SESSION_NOT_FOUND"
    SESSION_NOT_PAUSED = "SESSION_NOT_PAUSED"
    AGENT_INPUT_INVALID = "AGENT_INPUT_INVALID"
    AGENT_RUN_FAILED = "AGENT_RUN_FAILED"

    # MatchReport 持久化与查询（P4，ADR-0006 §5）
    REPORT_NOT_FOUND = "REPORT_NOT_FOUND"
    REPORT_BUILD_FAILED = "REPORT_BUILD_FAILED"

    # 人才库（前端改造新增；不含打分语义）
    TALENT_NOT_FOUND = "TALENT_NOT_FOUND"
    RESUME_NOT_FOUND = "RESUME_NOT_FOUND"

    # 对象存储（P7：简历原件上云）
    # 只用于「对象确实在云端，但当前签不出地址」这一种情况；上传失败一律降级，不报错
    STORAGE_UNAVAILABLE = "STORAGE_UNAVAILABLE"

    # 鉴权与账号（P7）
    UNAUTHORIZED = "UNAUTHORIZED"          # 401：没带 token / token 无效过期
    FORBIDDEN = "FORBIDDEN"                # 403：已登录但角色不够（或账号被停用后访问）
    INVALID_CREDENTIALS = "INVALID_CREDENTIALS"  # 登录用户名或口令错
    USER_DISABLED = "USER_DISABLED"        # 账号被管理员停用
    USERNAME_TAKEN = "USERNAME_TAKEN"      # 注册时用户名已存在
    INVITE_INVALID = "INVITE_INVALID"      # 邀请码不存在 / 已过期
    INVITE_USED = "INVITE_USED"            # 邀请码已被使用过
    USER_NOT_FOUND = "USER_NOT_FOUND"
    PASSWORD_MISMATCH = "PASSWORD_MISMATCH"  # 修改密码时旧密码不对（400，不是 401，别把用户踢下线）

    # 通用
    BAD_REQUEST = "BAD_REQUEST"
    VALIDATION_ERROR = "VALIDATION_ERROR"
    INTERNAL_ERROR = "INTERNAL_ERROR"


class AppError(Exception):
    """所有可预期失败都用它抛出；main.py 统一转成 JSON 错误体。"""

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        status_code: int = 400,
        details: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details or {}
        self.headers = headers or {}

    def to_dict(self) -> dict[str, Any]:
        return {
            "error": {
                "code": self.code.value,
                "message": self.message,
                "details": self.details,
            }
        }

    def __repr__(self) -> str:  # pragma: no cover - 仅调试用
        return f"AppError(code={self.code.value}, status={self.status_code}, message={self.message!r})"
