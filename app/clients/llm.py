"""LLM 抽象层 + 多后端降级链（ADR-0003 §2.5）。

降级顺序固定：qwen3-flash -> seed-2.0-lite -> deepseek-flash，全部 OpenAI 兼容协议。
单元测试通过 MOCK_LLM=true 走 MockLLM，零网络零 token。
"""

from __future__ import annotations

import copy
import json
import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

from app.config import Settings, get_settings
from app.errors import AppError, ErrorCode

logger = logging.getLogger(__name__)

# 任务标记：MockLLM 靠系统提示里的串区分任务（简历 / 岗位 / 精判），
# 也让真实后端的提示词自解释（避免同一个模型在多套 schema 间串味）。
TASK_MARKER_RESUME = "简历结构化解析器"
TASK_MARKER_JOB = "岗位结构化解析器"
TASK_MARKER_EVALUATE = "招聘精判器"


@dataclass(frozen=True)
class LLMBackend:
    """一个 OpenAI 兼容后端。"""

    name: str
    model: str
    base_url: str
    api_key: str

    @property
    def configured(self) -> bool:
        return bool(self.base_url and self.api_key)


class LLMClient(ABC):
    """只暴露一个能力：给定提示词，返回结构化 JSON。"""

    backend_name: str = "unknown"

    @abstractmethod
    def complete_json(self, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        raise NotImplementedError


def _parse_json_object(content: str | None) -> dict[str, Any]:
    if not content:
        raise ValueError("LLM 返回空内容")
    text = content.strip()
    if text.startswith("```"):
        # 容忍被包进 markdown 代码块的情况
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:]
        text = text.strip()
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError(f"LLM 返回的不是 JSON 对象：{type(data).__name__}")
    return data


class OpenAICompatLLM(LLMClient):
    """用 openai SDK 访问任意 OpenAI 兼容端点（qwen / seed / deepseek 通用）。"""

    def __init__(
        self,
        backend: LLMBackend,
        *,
        temperature: float = 0.0,
        timeout: float = 60.0,
        max_retries: int = 1,
    ) -> None:
        from openai import OpenAI

        self.backend = backend
        self.backend_name = backend.name
        self._temperature = temperature
        self._client = OpenAI(
            api_key=backend.api_key or "not-needed",
            base_url=backend.base_url,
            timeout=timeout,
            max_retries=max_retries,
        )

    def complete_json(self, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        response = self._client.chat.completions.create(
            model=self.backend.model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=self._temperature,
            response_format={"type": "json_object"},
        )
        content = response.choices[0].message.content
        return _parse_json_object(content)


# Mock 返回一份"结构合法但信息不足"的候选人，claims 全部 UNKNOWN，
# 既满足 candidate.schema.json 的 required，又不伪造任何证据（遵守 ADR-0002）。
MOCK_RESUME_PAYLOAD: dict[str, Any] = {
    "schema_version": "1.0",
    "candidate_id": "cand-mock000000",
    "basic": {
        "name": "示例候选人",
        "target_title": "后端工程师",
        "city": "合肥",
        "years_experience": 3.0,
        "education": [
            {
                "degree": "BACHELOR",
                "school": "示例大学",
                "major": "计算机科学与技术",
                "start_year": 2017,
                "end_year": 2021,
            }
        ],
    },
    "skills": [
        {"name": "Python", "level": "ADVANCED", "years": 3.0},
        {"name": "FastAPI", "level": "INTERMEDIATE", "years": 2.0},
    ],
    "experiences": [
        {
            "company": "示例科技",
            "title": "后端开发工程师",
            "start": "2021-07",
            "end": None,
            "is_current": True,
            "description": "模拟数据：负责服务端接口开发。",
            "highlights": [],
        }
    ],
    "projects": [
        {
            "project_id": "proj-mock01",
            "name": "示例匹配平台",
            "role": "后端开发",
            "description": "模拟数据：参与检索服务开发。",
            "tech_stack": ["Python"],
            "highlights": [],
        }
    ],
    "claims": [
        {
            "claim_id": "claim-mock01",
            "field": "experience",
            "statement": "模拟数据，未做事实抽取。",
            "status": "UNKNOWN",
            "evidences": [],
            "note": "MOCK_LLM 模式，未调用真实模型",
        }
    ],
    "meta": {
        "source_file": "mock.pdf",
        "parser_version": "mock-0.0.0",
        "parsed_at": "2026-12-05T00:00:00+08:00",
        "language": "zh",
    },
}


# Mock 岗位：结构合法、hard_filters 齐全，claims 全 UNKNOWN（不伪造证据）。
MOCK_JOB_PAYLOAD: dict[str, Any] = {
    "schema_version": "1.0",
    "job_id": "job-mock0001",
    "basic": {
        "title": "后端工程师",
        "company": "示例科技有限公司",
        "city": "合肥",
        "seniority": "MID",
        "employment_type": "FULL_TIME",
        "salary_range": {"min": 15, "max": 25, "currency": "CNY", "period": "MONTH"},
    },
    "requirements": [
        {
            "requirement_id": "req-001",
            "text": "2 年以上 Python 后端开发经验。",
            "category": "EXPERIENCE",
            "type": "MUST_HAVE",
            "min_years": 2,
            "weight": 0.4,
        },
        {
            "requirement_id": "req-002",
            "text": "熟悉 FastAPI 与 Qdrant 等向量检索组件。",
            "category": "SKILL",
            "type": "MUST_HAVE",
            "min_years": 1,
            "weight": 0.4,
        },
        {
            "requirement_id": "req-003",
            "text": "本科及以上学历，计算机相关专业。",
            "category": "EDUCATION",
            "type": "MUST_HAVE",
            "weight": 0.2,
        },
    ],
    "responsibilities": [
        "负责简历解析与检索服务开发",
        "维护向量索引与召回链路",
    ],
    "hard_filters": {
        "cities": ["合肥", "杭州"],
        "min_years": 2,
        "degrees": ["BACHELOR", "MASTER"],
        "must_have_skills": ["Python"],
        "pushdown_targets": {
            "cities": "payload.basic.city",
            "min_years": "payload.basic.years_experience",
            "degrees": "payload.education_degrees",
            "must_have_skills": "payload.skill_names",
        },
    },
    "claims": [
        {
            "claim_id": "claim-101",
            "field": "experience",
            "statement": "模拟数据，未做事实抽取。",
            "status": "UNKNOWN",
            "evidences": [],
            "note": "MOCK_LLM 模式，未调用真实模型",
        }
    ],
    "meta": {
        "source": "mock/jd.txt",
        "parser_version": "mock-0.0.0",
        "parsed_at": "2026-12-05T00:00:00+08:00",
        "language": "zh",
    },
}


# Mock 精判：结构合法但全部 UNKNOWN——既能让 P3 全链路离线跑通，
# 又不伪造任何证据（ADR-0002/ADR-0005）。真实判定必须由真实后端给出。
MOCK_EVALUATION_PAYLOAD: dict[str, Any] = {
    "candidate_id": "cand-mock000000",
    "requirement_verdicts": [
        {
            "requirement_id": "req-000",
            "verdict": "UNKNOWN",
            "rationale": "MOCK_LLM 模式未做真实精判",
            "evidences": [],
        }
    ],
    "summary": "MOCK_LLM 模式：未做真实精判，全部要求按 UNKNOWN 处理。",
}


class MockLLM(LLMClient):
    """零网络、零 token 的确定性替身；按系统提示里的任务标记返回对应 payload。

    可注入自定义 payload 用于测试异常路径（返回缺字段、伪造证据、证据对不上原文等）。
    """

    def __init__(
        self,
        payload: dict[str, Any] | None = None,
        *,
        job_payload: dict[str, Any] | None = None,
        evaluation_payload: dict[str, Any] | None = None,
    ) -> None:
        self.backend_name = "mock"
        self._resume_payload = copy.deepcopy(
            payload if payload is not None else MOCK_RESUME_PAYLOAD
        )
        self._job_payload = copy.deepcopy(
            job_payload if job_payload is not None else MOCK_JOB_PAYLOAD
        )
        self._evaluation_payload = copy.deepcopy(
            evaluation_payload
            if evaluation_payload is not None
            else MOCK_EVALUATION_PAYLOAD
        )
        # 便于断言"重试了几次"，不参与协议
        self.calls: list[str] = []

    def complete_json(self, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        system_prompt = system_prompt or ""
        if TASK_MARKER_EVALUATE in system_prompt:
            self.calls.append("evaluate")
            return copy.deepcopy(self._evaluation_payload)
        if TASK_MARKER_JOB in system_prompt:
            self.calls.append("job")
            return copy.deepcopy(self._job_payload)
        self.calls.append("resume")
        return copy.deepcopy(self._resume_payload)


class FallbackLLMClient(LLMClient):
    """按顺序尝试后端，任一成功即返回；全失败抛 502，绝不返回空对象。"""

    def __init__(self, clients: list[LLMClient]) -> None:
        if not clients:
            raise ValueError("FallbackLLMClient 至少需要一个后端")
        self._clients = clients
        self.backend_name = "fallback(" + "->".join(c.backend_name for c in clients) + ")"

    @property
    def backends(self) -> list[LLMClient]:
        return list(self._clients)

    def complete_json(self, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        attempts: list[str] = []
        for client in self._clients:
            try:
                result = client.complete_json(system_prompt, user_prompt)
                if attempts:
                    logger.warning(
                        "LLM 降级成功：%s（前序失败 %s）", client.backend_name, attempts
                    )
                return result
            except Exception as exc:  # noqa: BLE001 - 降级链需要吞掉所有后端异常
                detail = f"{client.backend_name}: {type(exc).__name__}: {exc}"
                attempts.append(detail)
                logger.warning("LLM 后端失败，尝试下一个：%s", detail)

        raise AppError(
            ErrorCode.LLM_ALL_BACKENDS_FAILED,
            "所有 LLM 后端均调用失败",
            status_code=502,
            details={"attempts": attempts},
        )


def build_backends(settings: Settings) -> list[LLMBackend]:
    backends: list[LLMBackend] = []
    # 统一覆盖：只配一组 LLM_* 时优先用它，减少 .env 里重复三套的负担
    if settings.llm_base_url and settings.llm_api_key:
        backends.append(
            LLMBackend(
                name="llm-env",
                model=settings.llm_model or settings.llm_primary_model,
                base_url=settings.llm_base_url,
                api_key=settings.llm_api_key,
            )
        )
    backends.extend(
        [
            LLMBackend(
                name="qwen3-flash",
                model=settings.llm_primary_model,
                base_url=settings.llm_primary_base_url,
                api_key=settings.llm_primary_api_key,
            ),
            LLMBackend(
                name="seed-2.0-lite",
                model=settings.llm_secondary_model,
                base_url=settings.llm_secondary_base_url,
                api_key=settings.llm_secondary_api_key,
            ),
            LLMBackend(
                name="deepseek-flash",
                model=settings.llm_tertiary_model,
                base_url=settings.llm_tertiary_base_url,
                api_key=settings.llm_tertiary_api_key,
            ),
        ]
    )
    return backends


def build_llm_client(settings: Settings | None = None) -> LLMClient:
    settings = settings or get_settings()
    if settings.mock_llm:
        logger.info("MOCK_LLM=true，使用 MockLLM（零 token）")
        return MockLLM()

    backends = [b for b in build_backends(settings) if b.configured]
    if not backends:
        raise AppError(
            ErrorCode.LLM_NOT_CONFIGURED,
            "未配置任何 LLM 后端（需要 *_BASE_URL 与 *_API_KEY）",
            status_code=500,
            details={"hint": "开发/测试请设置 MOCK_LLM=true"},
        )

    clients: list[LLMClient] = [
        OpenAICompatLLM(
            backend,
            temperature=settings.llm_temperature,
            timeout=settings.llm_timeout_seconds,
            max_retries=settings.llm_max_retries,
        )
        for backend in backends
    ]
    return FallbackLLMClient(clients)
