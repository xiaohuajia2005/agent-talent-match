"""evaluate 节点的结构化输出模型（P3，ADR-0005 §2.3）。

LLM 的原始 JSON 先过这里的 Pydantic 约束，再由程序做证据回查；
两层都过不了就重试，重试耗尽降级为 UNKNOWN + needs_manual_check，绝不补造证据。
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Verdict = Literal["MET", "PARTIALLY_MET", "UNMET", "UNKNOWN"]

# 这两类结论必须有证据支撑（ADR-0002 §2.4）
EVIDENCE_REQUIRED_VERDICTS: tuple[str, ...] = ("MET", "PARTIALLY_MET")


class EvidenceDraft(BaseModel):
    """LLM 给出的证据候选；verified 由程序回查后填，不接受模型自证。"""

    model_config = ConfigDict(extra="ignore")

    chunk_id: str = Field(..., min_length=1, max_length=96)
    quote: str = Field(..., min_length=1, max_length=500)
    start_offset: int = Field(..., ge=0)
    end_offset: int = Field(..., ge=1)
    verified: bool = False


class RequirementVerdict(BaseModel):
    """单条岗位要求的判定。"""

    model_config = ConfigDict(extra="ignore")

    requirement_id: str = Field(..., min_length=1, max_length=40)
    verdict: Verdict
    rationale: str = Field(default="", max_length=500)
    evidences: list[EvidenceDraft] = Field(default_factory=list)

    @model_validator(mode="after")
    def _met_requires_evidence(self) -> "RequirementVerdict":
        if self.verdict in EVIDENCE_REQUIRED_VERDICTS and not self.evidences:
            raise ValueError(f"{self.requirement_id}: {self.verdict} 必须携带至少一条 evidence")
        return self


class CandidateEvaluation(BaseModel):
    """单个候选人的精判结果（LLM 输出契约）。"""

    model_config = ConfigDict(extra="ignore")

    candidate_id: str = Field(..., min_length=1, max_length=64)
    requirement_verdicts: list[RequirementVerdict] = Field(default_factory=list)
    summary: str = Field(default="", max_length=1000)
