"""证据回查三道断言（ADR-0002 §2.3）。"""

from __future__ import annotations

from app.ingest.evidence import VerifyReason, apply_verification, verify_evidence

TEXT = "2017.09-2021.06 合肥工业大学 计算机科学与技术 工学学士"
QUOTE = "合肥工业大学"
START = TEXT.index(QUOTE)
END = START + len(QUOTE)


def _ev(**overrides):
    base = {"quote": QUOTE, "start_offset": START, "end_offset": END}
    base.update(overrides)
    return base


def test_exact_match_passes() -> None:
    result = verify_evidence(TEXT, _ev())
    assert result.verified is True
    assert result.reason is VerifyReason.OK


def test_length_mismatch_fails() -> None:
    result = verify_evidence(TEXT, _ev(end_offset=END + 1))
    assert result.verified is False
    assert result.reason is VerifyReason.QUOTE_LENGTH_MISMATCH


def test_tampered_quote_fails() -> None:
    tampered = "合肥工业大家"  # 与原文等长（6 字），仅末位不同
    result = verify_evidence(TEXT, _ev(quote=tampered))
    assert result.verified is False
    assert result.reason is VerifyReason.QUOTE_NOT_MATCHED


def test_out_of_range_fails() -> None:
    result = verify_evidence(TEXT, _ev(start_offset=len(TEXT) + 1, end_offset=len(TEXT) + 5))
    assert result.verified is False
    assert result.reason is VerifyReason.OFFSET_OUT_OF_RANGE


def test_empty_quote_fails() -> None:
    result = verify_evidence(TEXT, _ev(quote="", start_offset=0, end_offset=0))
    assert result.verified is False
    assert result.reason is VerifyReason.EMPTY_QUOTE


def test_apply_verification_enriches_copy() -> None:
    original = _ev()
    enriched = apply_verification(original, TEXT)
    assert enriched["verified"] is True
    assert enriched["verifier"] == "exact-match-v1"
    assert "verified_at" in enriched
    assert "verified" not in original  # 不污染入参


def test_apply_verification_drops_timestamp_on_failure() -> None:
    enriched = apply_verification(
        {"quote": "不存在的片段", "start_offset": 0, "end_offset": 6, "verified_at": "x"}, TEXT
    )
    assert enriched["verified"] is False
    assert "verified_at" not in enriched
