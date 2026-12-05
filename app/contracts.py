"""契约加载与校验：LLM 输出、payload 都必须过 schema，杜绝"跑通就行"。"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

from app.config import get_settings
from app.errors import AppError, ErrorCode

PROJECT_ROOT = Path(__file__).resolve().parents[1]

CANDIDATE = "candidate.schema.json"
JOB = "job.schema.json"
REPORT = "match_report.schema.json"
EVIDENCE = "evidence.schema.json"
PAYLOAD = "qdrant_payload.schema.json"
RECALL_REQUEST = "recall_request.schema.json"
RECALL_RESPONSE = "recall_response.schema.json"
SESSION = "session.schema.json"
REVIEW_REQUEST = "review_request.schema.json"
MATCH_REPORT_V1 = "report.schema.json"


def contracts_dir() -> Path:
    path = Path(get_settings().contracts_dir)
    return path if path.is_absolute() else PROJECT_ROOT / path


@lru_cache(maxsize=1)
def _load_all() -> tuple[dict[str, dict], Registry]:
    schemas: dict[str, dict] = {}
    for path in sorted(contracts_dir().glob("*.schema.json")):
        schemas[path.name] = json.loads(path.read_text(encoding="utf-8"))

    if not schemas:
        raise RuntimeError(f"未找到任何 schema：{contracts_dir()}")

    resources = [
        (doc["$id"], Resource.from_contents(doc, default_specification=DRAFT202012))
        for doc in schemas.values()
        if "$id" in doc
    ]
    return schemas, Registry().with_resources(resources)


def get_schema(name: str) -> dict:
    schemas, _ = _load_all()
    if name not in schemas:
        raise RuntimeError(f"schema 不存在：{name}（目录 {contracts_dir()}）")
    return schemas[name]


def get_validator(name: str) -> Draft202012Validator:
    schemas, registry = _load_all()
    if name not in schemas:
        raise RuntimeError(f"schema 不存在：{name}（目录 {contracts_dir()}）")
    return Draft202012Validator(
        schemas[name], registry=registry, format_checker=FormatChecker()
    )


def _first_errors(validator: Draft202012Validator, instance: Any, limit: int = 8) -> list[str]:
    errors = sorted(validator.iter_errors(instance), key=lambda e: list(e.absolute_path))
    messages = []
    for err in errors[:limit]:
        location = ".".join(str(p) for p in err.absolute_path) or "$"
        messages.append(f"{location}: {err.message}")
    return messages


def validate(instance: Any, schema_name: str, *, label: str = "") -> None:
    """校验失败统一抛 422，禁止把非法结构写进库或返回给上游。"""
    validator = get_validator(schema_name)
    if validator.is_valid(instance):
        return
    messages = _first_errors(validator, instance)
    raise AppError(
        ErrorCode.CONTRACT_VALIDATION_FAILED,
        f"{label or schema_name} 不符合契约：{messages[0] if messages else '未知错误'}",
        status_code=422,
        details={"schema": schema_name, "violations": messages},
    )


def validate_candidate(candidate: dict) -> None:
    validate(candidate, CANDIDATE, label="candidate")


def validate_job(job: dict) -> None:
    validate(job, JOB, label="job")


def validate_payload(payload: dict) -> None:
    validate(payload, PAYLOAD, label="qdrant_payload")


def validate_recall_request(payload: dict) -> None:
    validate(payload, RECALL_REQUEST, label="recall_request")


def validate_recall_response(payload: dict) -> None:
    validate(payload, RECALL_RESPONSE, label="recall_response")


def validate_session(payload: dict) -> None:
    validate(payload, SESSION, label="session")


def validate_review_request(payload: dict) -> None:
    validate(payload, REVIEW_REQUEST, label="review_request")


def validate_report(payload: dict) -> None:
    """正式 MatchReport 入库前后的唯一闸门（ADR-0006）。"""

    validate(payload, MATCH_REPORT_V1, label="report")


def reload_contracts() -> None:
    """测试或热更新时清缓存。"""
    _load_all.cache_clear()
