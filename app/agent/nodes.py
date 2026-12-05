"""LangGraph 节点实现（P3，ADR-0005 §2.2/§2.3）。

节点纪律：不 import Qdrant / RecallService，不发起任何 IO 查询；
召回素材一律来自 state["recall"]（图外由 API/Service 层取好）。
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from app.agent.evaluate import evaluate_candidate
from app.agent.state import (
    DECISION_APPROVE,
    DECISION_RE_EVALUATE,
    NODE_AGGREGATE,
    NODE_EVALUATE,
    NODE_FINALIZE,
    NODE_HUMAN_REVIEW,
    NODE_RECALL,
    MatchGraphState,
)
from app.config import Settings, get_settings
from app.errors import AppError, ErrorCode

logger = logging.getLogger(__name__)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# ---------------------------------------------------------------- recall
def recall_node(
    state: MatchGraphState, *, settings: Settings | None = None
) -> dict[str, Any]:
    """只做校验与归一：截断候选人、去重、摘要。绝不触库。"""

    settings = settings or get_settings()
    recall = state.get("recall")
    if not isinstance(recall, dict) or not isinstance(recall.get("candidates"), list):
        raise AppError(
            ErrorCode.AGENT_INPUT_INVALID,
            "state.recall 缺失或不是 P2 recall_response（需要 candidates 数组）",
            status_code=422,
            details={"hint": "由调用方先执行 P2 /match/recall，再把结果注入 state"},
        )

    deduped: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in recall["candidates"]:
        if not isinstance(item, dict):
            continue
        candidate_id = item.get("candidate_id")
        if not isinstance(candidate_id, str) or not candidate_id or candidate_id in seen:
            continue
        chunks = item.get("chunks")
        if chunks is not None and not isinstance(chunks, list):
            raise AppError(
                ErrorCode.AGENT_INPUT_INVALID,
                f"candidate {candidate_id} 的 chunks 不是数组",
                status_code=422,
            )
        seen.add(candidate_id)
        deduped.append(item)

    top_n = int(state.get("eval_top_n") or settings.match_eval_top_n)
    selected = deduped[: max(1, top_n)]
    chunk_total = sum(len(item.get("chunks") or []) for item in selected)
    stats = recall.get("stats") or {}
    degraded_reason = stats.get("degraded_reason")

    summary: dict[str, Any] = {
        "candidates": len(selected),
        "chunks": chunk_total,
        "jobs_total": len(deduped),
        "degraded": bool(degraded_reason),
    }
    if degraded_reason:
        summary["note"] = str(degraded_reason)[:200]

    logger.info(
        "recall 节点：注入候选 %d（去重前 %d），片段 %d，降级=%s",
        len(selected),
        len(deduped),
        chunk_total,
        degraded_reason,
    )
    return {
        "candidates": selected,
        "recall_summary": summary,
        "events": [NODE_RECALL],
    }


# ---------------------------------------------------------------- evaluate
def evaluate_node(
    state: MatchGraphState,
    *,
    llm: Any,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """逐候选人精判；证据不足/输出非法 → 节点内重试 → 降级。"""

    settings = settings or get_settings()
    job = state.get("job") or {}
    feedback = state.get("hr_feedback")
    candidates = state.get("candidates") or []

    evaluations = [
        evaluate_candidate(
            candidate=candidate,
            job=job,
            llm=llm,
            settings=settings,
            feedback=feedback,
        )
        for candidate in candidates
    ]
    needs_manual_check = any(item.get("needs_manual_check") for item in evaluations)

    logger.info(
        "evaluate 节点：候选 %d，降级 %d，重评轮次 %s",
        len(evaluations),
        sum(1 for item in evaluations if item.get("needs_manual_check")),
        state.get("retry_count", 0),
    )
    return {
        "evaluations": evaluations,
        "needs_manual_check": needs_manual_check,
        "events": [NODE_EVALUATE],
    }


# ---------------------------------------------------------------- aggregate
def aggregate_node(
    state: MatchGraphState, *, settings: Settings | None = None
) -> dict[str, Any]:
    """把精判结果整理成草稿报告（不含 P4 的可解释评分）。"""

    evaluations = state.get("evaluations") or []
    stats = {key: 0 for key in ("MET", "PARTIALLY_MET", "UNMET", "UNKNOWN")}
    evidences = 0
    verified = 0
    requirements = 0

    draft_candidates: list[dict[str, Any]] = []
    for item in evaluations:
        verdicts = item.get("requirement_verdicts") or []
        requirements += len(verdicts)
        for verdict in verdicts:
            key = str(verdict.get("verdict") or "UNKNOWN").upper()
            stats[key if key in stats else "UNKNOWN"] += 1
            for evidence in verdict.get("evidences") or []:
                evidences += 1
                if evidence.get("verified"):
                    verified += 1
        draft_candidates.append(
            {
                "candidate_id": item["candidate_id"],
                "needs_manual_check": bool(item.get("needs_manual_check")),
                "summary": item.get("summary") or "",
                "degraded_reason": item.get("degraded_reason"),
                "attempts": int(item.get("attempts") or 0),
                "verdict_counts": item.get("verdict_counts")
                or {key: 0 for key in ("MET", "PARTIALLY_MET", "UNMET", "UNKNOWN")},
                "requirement_verdicts": verdicts,
            }
        )

    notes: list[str] = []
    recall_summary = state.get("recall_summary") or {}
    if recall_summary.get("degraded"):
        notes.append(f"召回降级：{recall_summary.get('note') or 'unknown'}")
    degraded = [item for item in draft_candidates if item["needs_manual_check"]]
    if degraded:
        notes.append(
            f"{len(degraded)} 位候选人自动精判降级或漏判比例过高，需人工复核："
            + ", ".join(item["candidate_id"] for item in degraded)
        )
    if not draft_candidates:
        notes.append("本次召回没有候选人，草稿为空。")

    draft = {
        "schema_version": "1.0",
        "thread_id": str(state.get("thread_id") or ""),
        "job_id": str(state.get("job_id") or ""),
        "status": "DRAFT",
        "generated_at": _now_iso(),
        "finalized_at": None,
        "candidates": draft_candidates,
        "stats": {
            "candidates": len(draft_candidates),
            "requirements": requirements,
            "MET": stats["MET"],
            "PARTIALLY_MET": stats["PARTIALLY_MET"],
            "UNMET": stats["UNMET"],
            "UNKNOWN": stats["UNKNOWN"],
            "evidences": evidences,
            "verified_evidences": verified,
        },
        "notes": notes[:16],
    }
    logger.info(
        "aggregate_draft：候选 %d，要求 %d，已核证据 %d/%d",
        len(draft_candidates),
        requirements,
        verified,
        evidences,
    )
    return {"draft": draft, "events": [NODE_AGGREGATE]}


# ---------------------------------------------------------------- human review
def human_review_node(state: MatchGraphState) -> dict[str, Any]:
    """只做路由：决策由 review 接口在恢复前写入 state。

    图用 interrupt_before=["human_review"] 挂起，因此这里是"人审之后"的第一站。
    """

    decision = state.get("hr_decision")
    retry_count = int(state.get("retry_count") or 0)
    max_retries = int(state.get("max_retries") or 0)

    if decision == DECISION_APPROVE:
        return {
            "route": NODE_FINALIZE,
            "hr_decision": None,
            "events": [f"{NODE_HUMAN_REVIEW}:{DECISION_APPROVE}"],
        }

    if decision == DECISION_RE_EVALUATE:
        if retry_count >= max_retries:
            # 达到上限：不再回 evaluate，直接定稿并标记，从结构上排除死循环
            return {
                "route": NODE_FINALIZE,
                "retry_exhausted": True,
                "hr_decision": None,
                "events": [f"{NODE_HUMAN_REVIEW}:retry_exhausted"],
            }
        return {
            "route": NODE_EVALUATE,
            "retry_count": retry_count + 1,
            "hr_decision": None,
            "events": [f"{NODE_HUMAN_REVIEW}:{DECISION_RE_EVALUATE}"],
        }

    # 没有决策却恢复执行：保守定稿并标记人工复核，不静默放行
    return {
        "route": NODE_FINALIZE,
        "needs_manual_check": True,
        "hr_decision": None,
        "events": [f"{NODE_HUMAN_REVIEW}:no_decision"],
    }


def route_after_review(state: MatchGraphState) -> str:
    """条件边：只看 route，保证可穷举。"""

    return state.get("route") or NODE_FINALIZE


# ---------------------------------------------------------------- finalize
def finalize_node(
    state: MatchGraphState, *, settings: Settings | None = None
) -> dict[str, Any]:
    """定稿草稿：不写业务报告表（P4），只把状态定在草稿里随 checkpoint 持久化。"""

    draft = dict(state.get("draft") or {})
    exhausted = bool(state.get("retry_exhausted"))
    manual = bool(state.get("needs_manual_check")) or exhausted
    draft["status"] = "NEEDS_MANUAL_CHECK" if manual else "FINALIZED"
    draft["finalized_at"] = _now_iso()

    notes = list(draft.get("notes") or [])
    if exhausted:
        notes.append("重评次数已达上限（MATCH_MAX_RETRIES），已终止循环，请人工复核。")
    elif manual:
        notes.append("存在降级候选人，报告标记为需人工复核。")
    draft["notes"] = notes[:16]

    logger.info("finalize：thread=%s status=%s", state.get("thread_id"), draft["status"])
    return {"draft": draft, "events": [NODE_FINALIZE]}
