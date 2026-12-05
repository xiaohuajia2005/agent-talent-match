"""证据回查（ADR-0002 §2.3，P1 落地版）。

P1 没有"chunk 原文库"可查，因此函数签名显式接收 chunk 原文：
调用方负责从切分结果 / Qdrant payload 取到原文，再交给这里做精确匹配。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Any


class VerifyReason(str, Enum):
    OK = "OK"
    OFFSET_OUT_OF_RANGE = "OFFSET_OUT_OF_RANGE"
    QUOTE_LENGTH_MISMATCH = "QUOTE_LENGTH_MISMATCH"
    QUOTE_NOT_MATCHED = "QUOTE_NOT_MATCHED"
    EMPTY_QUOTE = "EMPTY_QUOTE"


VERIFIER = "exact-match-v1"


@dataclass(frozen=True)
class VerifyResult:
    verified: bool
    reason: VerifyReason
    quote: str
    start_offset: int
    end_offset: int
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "verified": self.verified,
            "reason": self.reason.value,
            "start_offset": self.start_offset,
            "end_offset": self.end_offset,
            "detail": self.detail,
        }


def verify_evidence(chunk_text: str, evidence: dict[str, Any]) -> VerifyResult:
    """三道断言：范围合法 → 长度与偏移一致 → 原文精确匹配。

    任一不通过即 verified=False，调用方必须按 ADR-0002 §2.4 降级，
    不允许把未通过校验的证据写进报告。
    """
    quote = (evidence.get("quote") or "")
    start = int(evidence.get("start_offset") or 0)
    end = int(evidence.get("end_offset") or 0)

    if not quote:
        return VerifyResult(False, VerifyReason.EMPTY_QUOTE, quote, start, end, "quote 为空")

    if start < 0 or end <= start or end > len(chunk_text):
        return VerifyResult(
            False,
            VerifyReason.OFFSET_OUT_OF_RANGE,
            quote,
            start,
            end,
            f"偏移越界：text_len={len(chunk_text)}",
        )

    if end - start != len(quote):
        return VerifyResult(
            False,
            VerifyReason.QUOTE_LENGTH_MISMATCH,
            quote,
            start,
            end,
            f"quote 长度 {len(quote)} != 偏移跨度 {end - start}",
        )

    actual = chunk_text[start:end]
    if actual != quote:
        return VerifyResult(
            False,
            VerifyReason.QUOTE_NOT_MATCHED,
            quote,
            start,
            end,
            "quote 与原文不一致",
        )

    return VerifyResult(True, VerifyReason.OK, quote, start, end, "")


def apply_verification(evidence: dict[str, Any], chunk_text: str) -> dict[str, Any]:
    """返回带 verified / verified_at / verifier 的证据副本（不修改入参）。"""
    result = verify_evidence(chunk_text, evidence)
    enriched = dict(evidence)
    enriched["verified"] = result.verified
    enriched["verifier"] = VERIFIER
    if result.verified:
        enriched["verified_at"] = datetime.now(timezone.utc).isoformat()
    else:
        enriched.pop("verified_at", None)
    return enriched
