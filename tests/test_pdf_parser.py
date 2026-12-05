"""PDF 抽取与 422 质量闸门（ADR-0003 §2.7）。"""

from __future__ import annotations

import pytest

from app.errors import AppError, ErrorCode
from app.ingest.pdf import (
    ensure_text_quality,
    extract_pdf_text,
    load_pdf_text,
    normalize_text,
)
from tests.utils.pdf_factory import make_pdf

LONG_TEXT = "Chen Siyuan - Backend Engineer\n" + "\n".join(
    f"Line {i}: built services with Python, FastAPI and Qdrant for recruiting." for i in range(8)
)


def test_extract_text_from_valid_pdf() -> None:
    text = extract_pdf_text(make_pdf(LONG_TEXT))
    assert "Backend Engineer" in text
    assert len(text) > 50


def test_blank_pdf_raises_pdf_empty_422() -> None:
    with pytest.raises(AppError) as exc:
        load_pdf_text(make_pdf(""))
    error = exc.value
    assert error.code is ErrorCode.PDF_EMPTY
    assert error.status_code == 422
    assert error.details["extracted_chars"] == 0


def test_short_text_raises_pdf_scanned_422() -> None:
    with pytest.raises(AppError) as exc:
        load_pdf_text(make_pdf("Hello"))
    error = exc.value
    assert error.code is ErrorCode.PDF_SCANNED
    assert error.status_code == 422
    assert error.details["extracted_chars"] == len("Hello")
    assert error.details["min_required"] == 50


def test_threshold_is_configurable() -> None:
    # 低于阈值报错
    with pytest.raises(AppError):
        ensure_text_quality("x" * 60, min_chars=100)
    # 达到阈值放行
    ensure_text_quality("x" * 100, min_chars=100)


def test_corrupted_pdf_raises_parse_failed() -> None:
    with pytest.raises(AppError) as exc:
        extract_pdf_text(b"%PDF-1.4 not really a pdf")
    assert exc.value.code is ErrorCode.PDF_PARSE_FAILED
    assert exc.value.status_code == 422


def test_empty_bytes_raises_pdf_empty() -> None:
    with pytest.raises(AppError) as exc:
        extract_pdf_text(b"")
    assert exc.value.code is ErrorCode.PDF_EMPTY


def test_normalize_text_is_lossless_feature_wise() -> None:
    raw = "A  \r\n\r\n\r\n\r\nB\t\nC\n"
    cleaned = normalize_text(raw)
    assert "\r" not in cleaned
    assert "\n\n\n" not in cleaned
    assert cleaned == "A\n\nB\nC"
