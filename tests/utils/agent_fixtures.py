"""P3 测试替身：召回结果构造器、脚本化 LLM、假召回服务。

约定：所有替身零网络、零 token；证据偏移由构造器现算，避免手写偏移出错。
"""

from __future__ import annotations

import copy
from types import SimpleNamespace
from typing import Any

from app.clients.llm import LLMClient

JOB_ID = "job-test0001"
CAND_ID = "cand-test0001"
CHUNK_ID = "cand-test0001-c0"
CHUNK_TEXT = "2021 年起在合肥某科技公司负责 Python 后端服务开发，主导 Qdrant 向量检索改造。"
QUOTE = "负责 Python 后端服务开发"


def build_job(**overrides: Any) -> dict[str, Any]:
    job: dict[str, Any] = {
        "schema_version": "1.0",
        "job_id": JOB_ID,
        "basic": {
            "title": "后端工程师",
            "company": "示例科技",
            "city": "合肥",
            "seniority": "MID",
        },
        "requirements": [
            {
                "requirement_id": "req-001",
                "text": "3 年以上 Python 后端开发经验",
                "category": "EXPERIENCE",
                "type": "MUST_HAVE",
                "weight": 0.6,
            },
            {
                "requirement_id": "req-002",
                "text": "有向量检索相关经验",
                "category": "SKILL",
                "type": "MUST_HAVE",
                "weight": 0.4,
            },
        ],
        "hard_filters": {"cities": ["合肥"], "min_years": 3},
    }
    job.update(overrides)
    return job


def build_candidate(
    *,
    candidate_id: str = CAND_ID,
    chunk_text: str = CHUNK_TEXT,
    chunk_id: str = CHUNK_ID,
) -> dict[str, Any]:
    return {
        "rank": 1,
        "candidate_id": candidate_id,
        "rrf_score": 0.032002,
        "vectors_matched": 3,
        "vector_scores": {"skill_vec": 0.81, "summary_vec": 0.62},
        "vector_ranks": {"skill_vec": 1, "summary_vec": 3},
        "payload": {
            "city": "合肥",
            "years_experience": 4.0,
            "education_degrees": ["BACHELOR"],
            "skill_names": ["Python"],
            "title": "后端工程师",
            "project_ids": [],
        },
        "chunks": [
            {
                "chunk_id": chunk_id,
                "chunk_index": 0,
                "score": 0.7,
                "quote": chunk_text,
                "start_offset": 0,
                "end_offset": len(chunk_text),
            }
        ],
    }


def build_recall(candidates: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    items = candidates if candidates is not None else [build_candidate()]
    chunks = sum(len(item.get("chunks") or []) for item in items)
    return {
        "schema_version": "1.0",
        "query": {"job_id": JOB_ID, "limit": len(items), "include_chunks": True},
        "filter": {
            "cities": ["合肥"],
            "min_years": 3,
            "degrees": [],
            "must_have_skills": [],
            "pushed_down": True,
        },
        "candidates": copy.deepcopy(items),
        "stats": {
            "candidates_fused": len(items),
            "returned": len(items),
            "chunks_attached": chunks,
            "per_vector_hits": {},
            "degraded_reason": None,
        },
    }


def evidence(
    *,
    quote: str = QUOTE,
    chunk_id: str = CHUNK_ID,
    chunk_text: str = CHUNK_TEXT,
    start_offset: int | None = None,
    end_offset: int | None = None,
) -> dict[str, Any]:
    start = CHUNK_TEXT.index(quote) if start_offset is None and quote in chunk_text else (start_offset or 0)
    end = start + len(quote) if end_offset is None else end_offset
    return {
        "chunk_id": chunk_id,
        "quote": quote,
        "start_offset": start,
        "end_offset": end,
    }


def met_evaluation(candidate_id: str = CAND_ID) -> dict[str, Any]:
    """一份合法精判：req-001 MET（证据可回查）、req-002 UNKNOWN。"""

    return {
        "candidate_id": candidate_id,
        "requirement_verdicts": [
            {
                "requirement_id": "req-001",
                "verdict": "MET",
                "rationale": "原文明确写了负责 Python 后端服务开发",
                "evidences": [evidence()],
            },
            {
                "requirement_id": "req-002",
                "verdict": "UNKNOWN",
                "rationale": "片段只提到 Qdrant 改造，不足以判定熟练度",
                "evidences": [],
            },
        ],
        "summary": "具备 Python 后端经验，向量检索经验不足以下结论。",
    }


class ScriptedLLM(LLMClient):
    """按顺序吐出预设 payload；用尽后重复最后一个，并记录每次调用。"""

    backend_name = "scripted"

    def __init__(self, payloads: list[dict[str, Any]]) -> None:
        if not payloads:
            raise ValueError("ScriptedLLM 至少需要一个 payload")
        self._payloads = copy.deepcopy(payloads)
        self.calls: list[str] = []

    def complete_json(self, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        index = min(len(self.calls), len(self._payloads) - 1)
        self.calls.append(user_prompt)
        return copy.deepcopy(self._payloads[index])


class FakeRecallService:
    """只实现服务层用到的方法：build_params / recall。"""

    def __init__(self, *, job: dict[str, Any] | None = None, recall: dict[str, Any] | None = None) -> None:
        self.job = job or build_job()
        self.recall_payload = recall or build_recall()
        self.recall_calls = 0
        self.params_seen: list[Any] = []

    def build_params(self, **kwargs: Any) -> Any:
        return SimpleNamespace(
            job=self.job,
            job_id=kwargs.get("job_id") or self.job["job_id"],
            include_chunks=True,
            kwargs=kwargs,
        )

    def recall(self, params: Any) -> dict[str, Any]:
        self.recall_calls += 1
        self.params_seen.append(params)
        return copy.deepcopy(self.recall_payload)
