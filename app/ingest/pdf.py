"""PDF 文本抽取 + 质量闸门（ADR-0003 §2.1 / §2.7）。

硬规则：抽取字符数 < MIN_EXTRACTED_CHARS(默认 50) 判定为扫描件/空件，
抛 422 业务异常，**禁止返回空对象**。
"""

from __future__ import annotations

import io
import logging
import re

from app.config import get_settings
from app.errors import AppError, ErrorCode

logger = logging.getLogger(__name__)

_MULTI_NEWLINE = re.compile(r"\n{3,}")
_TRAILING_SPACES = re.compile(r"[ \t]+\n")


def normalize_text(raw: str) -> str:
    """只做无损清洗：统一换行、去掉行尾空白、压缩连续空行。"""
    text = raw.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\x00", "")
    text = _TRAILING_SPACES.sub("\n", text)
    text = _MULTI_NEWLINE.sub("\n\n", text)
    return text.strip()


def extract_pdf_text(data: bytes) -> str:
    """从 PDF 字节流抽取全文；文件损坏/加密失败一律 422。"""
    if not data:
        raise AppError(
            ErrorCode.PDF_EMPTY,
            "上传内容为空",
            status_code=422,
            details={"extracted_chars": 0},
        )

    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            # 常见情况是"仅限制编辑"的空密码加密，先尝试空密码
            try:
                reader.decrypt("")
            except Exception as exc:  # noqa: BLE001
                raise AppError(
                    ErrorCode.PDF_PARSE_FAILED,
                    "PDF 已加密，无法抽取文本",
                    status_code=422,
                    details={"reason": str(exc)},
                ) from exc

        pages = [page.extract_text() or "" for page in reader.pages]
    except AppError:
        raise
    except Exception as exc:  # noqa: BLE001
        logger.warning("PDF 解析失败：%s", exc)
        raise AppError(
            ErrorCode.PDF_PARSE_FAILED,
            "PDF 解析失败，文件可能已损坏或不是标准 PDF",
            status_code=422,
            details={"reason": f"{type(exc).__name__}: {exc}"},
        ) from exc

    return normalize_text("\n".join(pages))


def ensure_text_quality(text: str, min_chars: int | None = None) -> None:
    """质量闸门：0 字符 -> PDF_EMPTY；1~49 字符 -> PDF_SCANNED，均 422。"""
    min_chars = min_chars if min_chars is not None else get_settings().min_extracted_chars
    stripped = (text or "").strip()
    count = len(stripped)

    if count == 0:
        raise AppError(
            ErrorCode.PDF_EMPTY,
            "PDF 未提取到任何文字，可能是空文件或纯图片型扫描件",
            status_code=422,
            details={"extracted_chars": 0, "min_required": min_chars},
        )

    if count < min_chars:
        raise AppError(
            ErrorCode.PDF_SCANNED,
            f"仅提取到 {count} 个字符，低于阈值 {min_chars}，判定为扫描件/图片型 PDF；请上传文本版 PDF",
            status_code=422,
            details={"extracted_chars": count, "min_required": min_chars},
        )


def load_pdf_text(data: bytes, min_chars: int | None = None) -> str:
    """便捷入口：抽取 + 闸门，返回清洗后的全文。"""
    text = extract_pdf_text(data)
    ensure_text_quality(text, min_chars)
    return text
