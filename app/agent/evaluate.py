"""evaluate 的核心逻辑：结构化输出 → 证据回查 → 重试 → 降级（ADR-0005 §2.3）。

这个模块不依赖 LangGraph，方便单独测；节点只是它的薄封装。
"""

from __future__ import annotations

import logging
from typing import Any

from pydantic import ValidationError

from app.agent.models import (
    EVIDENCE_REQUIRED_VERDICTS,
    CandidateEvaluation,
)
from app.agent.prompts import EVALUATE_SYSTEM, build_evaluate_user_prompt
from app.config import Settings, get_settings
from app.errors import AppError
from app.ingest.evidence import apply_verification, verify_evidence

logger = logging.getLogger(__name__)

VERDICT_KEYS: tuple[str, ...] = ("MET", "PARTIALLY_MET", "UNMET", "UNKNOWN")


def _counts(verdicts: list[dict[str, Any]]) -> dict[str, int]:
    counts = {key: 0 for key in VERDICT_KEYS}
    for item in verdicts:
        verdict = str(item.get("verdict") or "UNKNOWN").upper()
        counts[verdict if verdict in counts else "UNKNOWN"] += 1
    return counts


def _requirement_ids(job: dict[str, Any]) -> list[str]:
    ids: list[str] = []
    for req in job.get("requirements") or []:
        if isinstance(req, dict):
            rid = req.get("requirement_id")
            if isinstance(rid, str) and rid and rid not in ids:
                ids.append(rid)
    return ids


def _chunk_texts(candidate: dict[str, Any]) -> dict[str, str]:
    texts: dict[str, str] = {}
    for chunk in candidate.get("chunks") or []:
        if not isinstance(chunk, dict):
            continue
        chunk_id = chunk.get("chunk_id")
        if isinstance(chunk_id, str) and chunk_id:
            texts[chunk_id] = str(chunk.get("quote") or "")
    return texts


def _merge_and_verify(
    evaluation: CandidateEvaluation,
    *,
    requirement_ids: list[str],
    chunk_texts: dict[str, str],
) -> list[dict[str, Any]]:
    """把 LLM 的判定对齐到岗位要求，并对每条 evidence 做程序侧回查。

    任何伪造/失真的证据都抛 ValueError，交由调用方重试；重试耗尽后整份降级。
    """

    given = {v.requirement_id: v for v in evaluation.requirement_verdicts}
    unknown_ids = sorted(set(given) - set(requirement_ids))
    if unknown_ids:
        # 多余 id 直接丢弃：不因模型换 id 就触发重试风暴
        logger.warning("精判输出含岗位之外的要求 id，已丢弃：%s", unknown_ids)

    merged: list[dict[str, Any]] = []
    for requirement_id in requirement_ids:
        verdict = given.get(requirement_id)
        if verdict is None:
            merged.append(
                {
                    "requirement_id": requirement_id,
                    "verdict": "UNKNOWN",
                    "rationale": "LLM 未给出该要求结论",
                    "evidences": [],
                }
            )
            continue

        evidences: list[dict[str, Any]] = []
        for evidence in verdict.evidences:
            chunk_text = chunk_texts.get(evidence.chunk_id)
            if chunk_text is None:
                raise ValueError(
                    f"{requirement_id}: evidence 引用了本次召回之外的 chunk_id={evidence.chunk_id}"
                )
            raw = {
                "chunk_id": evidence.chunk_id,
                "quote": evidence.quote,
                "start_offset": evidence.start_offset,
                "end_offset": evidence.end_offset,
                "verified": False,
            }
            result = verify_evidence(chunk_text, raw)
            if not result.verified:
                raise ValueError(
                    f"{requirement_id}: evidence 回查失败（{result.reason.value}: {result.detail}）"
                    f" quote={evidence.quote[:40]!r}"
                )
            evidences.append(apply_verification(raw, chunk_text))

        if verdict.verdict in EVIDENCE_REQUIRED_VERDICTS and not evidences:
            raise ValueError(f"{requirement_id}: {verdict.verdict} 没有任何通过回查的证据")

        merged.append(
            {
                "requirement_id": requirement_id,
                "verdict": verdict.verdict,
                "rationale": verdict.rationale[:500],
                "evidences": evidences,
            }
        )
    return merged


def _degraded(
    *,
    candidate_id: str,
    requirement_ids: list[str],
    reason: str,
    attempts: int,
) -> dict[str, Any]:
    """降级结果：全部 UNKNOWN + needs_manual_check，绝不生成 evidence。"""

    verdicts = [
        {
            "requirement_id": requirement_id,
            "verdict": "UNKNOWN",
            "rationale": "精判输出不可用，已降级等待人工复核",
            "evidences": [],
        }
        for requirement_id in requirement_ids
    ]
    return {
        "candidate_id": candidate_id,
        "needs_manual_check": True,
        "summary": "自动精判失败，已降级为人工复核。",
        "degraded_reason": reason[:400],
        "attempts": attempts,
        "verdict_counts": _counts(verdicts),
        "requirement_verdicts": verdicts,
    }


def evaluate_candidate(
    *,
    candidate: dict[str, Any],
    job: dict[str, Any],
    llm: Any,
    settings: Settings | None = None,
    feedback: str | None = None,
) -> dict[str, Any]:
    """对单个候选人执行精判；LLM 基建故障（AppError）直接上抛，不降级掩盖。"""

    settings = settings or get_settings()
    candidate_id = str(candidate.get("candidate_id") or "")
    requirement_ids = _requirement_ids(job)
    chunk_texts = _chunk_texts(candidate)
    max_attempts = max(1, int(settings.match_eval_max_attempts))

    if not requirement_ids:
        # 岗位没给要求，无从精判；直接人工复核，避免空草稿被误当成"通过"
        return _degraded(
            candidate_id=candidate_id,
            requirement_ids=[],
            reason="岗位未提供 requirements，无法精判",
            attempts=0,
        )

    last_error: str | None = None
    attempts = 0
    while attempts < max_attempts:
        attempts += 1
        try:
            payload = llm.complete_json(
                EVALUATE_SYSTEM,
                build_evaluate_user_prompt(
                    job=job,
                    candidate=candidate,
                    feedback=feedback,
                    last_error=last_error,
                ),
            )
            evaluation = CandidateEvaluation.model_validate(payload)
        except AppError:
            # 后端全挂是基建问题（502），重试没有意义，直接上抛
            raise
        except (ValidationError, ValueError, TypeError) as exc:
            last_error = f"schema 校验失败：{exc}"
            logger.warning("精判输出不合法（%s/%s）：%s", candidate_id, attempts, last_error[:200])
            continue

        try:
            verdicts = _merge_and_verify(
                evaluation,
                requirement_ids=requirement_ids,
                chunk_texts=chunk_texts,
            )
        except ValueError as exc:
            last_error = str(exc)
            logger.warning("精判证据不可信（%s/%s）：%s", candidate_id, attempts, last_error[:200])
            continue

        counts = _counts(verdicts)
        unknown_ratio = counts["UNKNOWN"] / len(requirement_ids)
        threshold = float(settings.match_eval_unknown_ratio_threshold)
        manual_reason: str | None = None
        if unknown_ratio > threshold:
            # 输出合法、证据也过关，但 LLM 对多数要求没给结论：
            # 判定照常保留，只把候选人标记为需人工复核，避免"全 UNKNOWN"被当成通过
            manual_reason = (
                f"UNKNOWN 占比 {unknown_ratio:.0%} 超过阈值 {threshold:.0%}，需人工复核"
            )
            logger.warning("精判漏判比例过高（%s）：%s", candidate_id, manual_reason)
        return {
            "candidate_id": candidate_id,
            "needs_manual_check": manual_reason is not None,
            "summary": (evaluation.summary or "")[:1000],
            "degraded_reason": manual_reason,
            "attempts": attempts,
            "verdict_counts": counts,
            "requirement_verdicts": verdicts,
        }

    return _degraded(
        candidate_id=candidate_id,
        requirement_ids=requirement_ids,
        reason=last_error or "精判重试耗尽",
        attempts=attempts,
    )
