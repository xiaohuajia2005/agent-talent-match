"""evaluate 节点核心逻辑单测：结构化输出、证据强制、重试、降级（ADR-0005 §2.3）。"""

from __future__ import annotations

import copy

import pytest

from app.agent.evaluate import evaluate_candidate
from app.config import Settings
from app.ingest.evidence import verify_evidence  # noqa: F401  - 用于对照语义
from tests.utils.agent_fixtures import (
    CAND_ID,
    CHUNK_ID,
    CHUNK_TEXT,
    QUOTE,
    ScriptedLLM,
    build_candidate,
    build_job,
    evidence,
    met_evaluation,
)


@pytest.fixture()
def settings() -> Settings:
    return Settings(match_eval_max_attempts=2)


def _run(payloads: list[dict], *, job: dict | None = None, candidate: dict | None = None, settings: Settings | None = None):
    llm = ScriptedLLM(payloads)
    result = evaluate_candidate(
        candidate=candidate or build_candidate(),
        job=job or build_job(),
        llm=llm,
        settings=settings or Settings(match_eval_max_attempts=2),
    )
    return result, llm


def test_met_with_verified_evidence_passes(settings: Settings) -> None:
    result, llm = _run([met_evaluation()], settings=settings)

    assert result["needs_manual_check"] is False
    assert result["attempts"] == 1
    assert len(llm.calls) == 1
    verdicts = {v["requirement_id"]: v for v in result["requirement_verdicts"]}
    assert verdicts["req-001"]["verdict"] == "MET"
    assert len(verdicts["req-001"]["evidences"]) == 1
    assert verdicts["req-001"]["evidences"][0]["verified"] is True
    assert verdicts["req-001"]["evidences"][0]["verifier"]
    assert verdicts["req-002"]["verdict"] == "UNKNOWN"
    assert result["verdict_counts"]["MET"] == 1


def test_met_without_evidence_retries_then_degrades(settings: Settings) -> None:
    payload = copy.deepcopy(met_evaluation())
    payload["requirement_verdicts"][0]["evidences"] = []

    result, llm = _run([payload], settings=settings)

    assert len(llm.calls) == settings.match_eval_max_attempts  # 节点内重试
    assert result["needs_manual_check"] is True
    assert result["attempts"] == settings.match_eval_max_attempts
    assert all(v["verdict"] == "UNKNOWN" for v in result["requirement_verdicts"])
    assert all(v["evidences"] == [] for v in result["requirement_verdicts"])
    assert "evidence" in (result["degraded_reason"] or "")


def test_fabricated_quote_degrades_without_evidence(settings: Settings) -> None:
    payload = copy.deepcopy(met_evaluation())
    payload["requirement_verdicts"][0]["evidences"] = [
        {"chunk_id": CHUNK_ID, "quote": QUOTE + "并带团队", "start_offset": 0, "end_offset": len(QUOTE) + 4}
    ]

    result, llm = _run([payload], settings=settings)

    assert len(llm.calls) == 2
    assert result["needs_manual_check"] is True
    # 关键：降级后不得编造任何替代证据
    assert all(not v["evidences"] for v in result["requirement_verdicts"])
    assert "回查失败" in (result["degraded_reason"] or "") or "长度" in (result["degraded_reason"] or "")


def test_offset_mismatch_degrades(settings: Settings) -> None:
    payload = copy.deepcopy(met_evaluation())
    payload["requirement_verdicts"][0]["evidences"] = [
        evidence(start_offset=0, end_offset=len(QUOTE) + 3)
    ]

    result, _ = _run([payload], settings=settings)

    assert result["needs_manual_check"] is True
    assert all(not v["evidences"] for v in result["requirement_verdicts"])


def test_evidence_outside_recalled_chunks_degrades(settings: Settings) -> None:
    payload = copy.deepcopy(met_evaluation())
    payload["requirement_verdicts"][0]["evidences"] = [
        evidence(chunk_id="cand-other-c9")
    ]

    result, _ = _run([payload], settings=settings)

    assert result["needs_manual_check"] is True
    assert "召回之外" in (result["degraded_reason"] or "")


def test_unknown_verdict_value_degrades(settings: Settings) -> None:
    payload = copy.deepcopy(met_evaluation())
    payload["requirement_verdicts"][0]["verdict"] = "MAYBE"

    result, llm = _run([payload], settings=settings)

    assert len(llm.calls) == 2
    assert result["needs_manual_check"] is True
    assert "schema 校验失败" in (result["degraded_reason"] or "")


def test_retry_can_recover_with_valid_second_output(settings: Settings) -> None:
    bad = copy.deepcopy(met_evaluation())
    bad["requirement_verdicts"][0]["evidences"] = []

    result, llm = _run([bad, met_evaluation()], settings=settings)

    assert len(llm.calls) == 2
    assert result["needs_manual_check"] is False
    assert result["attempts"] == 2
    assert result["verdict_counts"]["MET"] == 1


def test_unknown_requirement_id_is_dropped_and_missing_filled(settings: Settings) -> None:
    payload = {
        "candidate_id": CAND_ID,
        "requirement_verdicts": [
            {
                "requirement_id": "req-999",
                "verdict": "MET",
                "rationale": "岗位里没有这条要求",
                "evidences": [evidence()],
            }
        ],
        "summary": "只给了一条不存在的 id",
    }

    result, llm = _run([payload], settings=settings)

    assert len(llm.calls) == 1  # 多余的 id 不触发重试
    # 两条要求全被漏判（2/2 UNKNOWN）：判定保留但必须标记人工复核，不能静默通过
    assert result["needs_manual_check"] is True
    assert "阈值" in (result["degraded_reason"] or "")
    verdicts = {v["requirement_id"]: v for v in result["requirement_verdicts"]}
    assert set(verdicts) == {"req-001", "req-002"}
    assert verdicts["req-001"]["verdict"] == "UNKNOWN"
    assert "未给出" in verdicts["req-001"]["rationale"]


def test_job_without_requirements_marks_manual(settings: Settings) -> None:
    job = build_job(requirements=[])
    result, llm = _run([met_evaluation()], job=job, settings=settings)

    assert llm.calls == []
    assert result["needs_manual_check"] is True
    assert result["requirement_verdicts"] == []
    assert "未提供 requirements" in (result["degraded_reason"] or "")


def test_candidate_without_chunks_degrades_on_met(settings: Settings) -> None:
    candidate = build_candidate()
    candidate["chunks"] = []

    result, _ = _run([met_evaluation()], candidate=candidate, settings=settings)

    assert result["needs_manual_check"] is True
    assert all(not v["evidences"] for v in result["requirement_verdicts"])


def test_partially_met_requires_evidence_too(settings: Settings) -> None:
    payload = copy.deepcopy(met_evaluation())
    payload["requirement_verdicts"][0]["verdict"] = "PARTIALLY_MET"
    payload["requirement_verdicts"][0]["evidences"] = []

    result, _ = _run([payload], settings=settings)

    assert result["needs_manual_check"] is True


def test_all_unknown_output_marks_manual_without_retry(settings: Settings) -> None:
    """schema 合法但一条要求都没判：不能被当成"精判通过"，也不该触发重试。"""
    payload = {"candidate_id": CAND_ID, "requirement_verdicts": [], "summary": "ok"}

    result, llm = _run([payload], settings=settings)

    assert len(llm.calls) == 1
    assert result["attempts"] == 1
    assert result["needs_manual_check"] is True
    assert all(v["verdict"] == "UNKNOWN" for v in result["requirement_verdicts"])
    assert all(v["evidences"] == [] for v in result["requirement_verdicts"])
    assert "阈值" in (result["degraded_reason"] or "")


def test_majority_unknown_keeps_valid_verdicts_but_marks_manual(settings: Settings) -> None:
    """漏判过半：已判的 MET 与证据原样保留，只把候选人标为需人工复核。"""
    job = build_job(
        requirements=[
            *build_job()["requirements"],
            {
                "requirement_id": "req-003",
                "text": "有 CI/CD 经验",
                "category": "SKILL",
                "type": "NICE_TO_HAVE",
                "weight": 0.2,
            },
        ]
    )
    payload = copy.deepcopy(met_evaluation())
    payload["requirement_verdicts"] = [payload["requirement_verdicts"][0]]  # 只答 req-001

    result, llm = _run([payload], job=job, settings=settings)

    assert len(llm.calls) == 1
    assert result["needs_manual_check"] is True
    verdicts = {v["requirement_id"]: v for v in result["requirement_verdicts"]}
    assert verdicts["req-001"]["verdict"] == "MET"
    assert len(verdicts["req-001"]["evidences"]) == 1
    assert verdicts["req-001"]["evidences"][0]["verified"] is True
    assert verdicts["req-002"]["verdict"] == "UNKNOWN"
    assert verdicts["req-003"]["verdict"] == "UNKNOWN"


def test_unknown_ratio_threshold_is_configurable(settings: Settings) -> None:
    """阈值可调：设为 1.0 时只有超过 100% 才标记，全 UNKNOWN 不再触发。"""
    payload = {"candidate_id": CAND_ID, "requirement_verdicts": [], "summary": "ok"}

    result, _ = _run(
        [payload],
        settings=Settings(match_eval_max_attempts=2, match_eval_unknown_ratio_threshold=1.0),
    )

    assert result["needs_manual_check"] is False
    assert result["degraded_reason"] is None


def test_llm_backend_failure_is_not_masked() -> None:
    from app.errors import AppError, ErrorCode

    class BrokenLLM:
        backend_name = "broken"

        def complete_json(self, system_prompt: str, user_prompt: str) -> dict:
            raise AppError(ErrorCode.LLM_ALL_BACKENDS_FAILED, "全挂", status_code=502)

    with pytest.raises(AppError) as exc:
        evaluate_candidate(
            candidate=build_candidate(),
            job=build_job(),
            llm=BrokenLLM(),
            settings=Settings(),
        )
    assert exc.value.status_code == 502
