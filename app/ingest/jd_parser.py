"""自由文本 JD → job JSON：LLM 结构化输出 + 确定性兜底 + 契约校验（ADR-0004 §2.5）。

与简历解析共用同一套 LLMClient（含 MOCK_LLM 开关与三级降级链），
因此该路径可以完全离线单测，不消耗 token。
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from typing import Any

from app.clients.llm import TASK_MARKER_JOB, LLMClient
from app.contracts import validate_job
from app.ingest.qdrant_store import PUSHDOWN_CONTRACT

logger = logging.getLogger(__name__)

PARSER_VERSION = "jd-parser-0.1.0"
DEFAULT_MAX_INPUT_CHARS = 12000

SYSTEM_PROMPT = f"""你是严谨的{TASK_MARKER_JOB}。要求：
1. 只输出一个 JSON 对象，字段必须符合给定结构，不要输出解释文字；
2. 禁止编造 JD 中不存在的职责、技能、学历、薪资；
3. 把"必须/要求/需具备"类条件标为 MUST_HAVE，"优先/加分/熟悉者优先"标为 NICE_TO_HAVE；
4. hard_filters 只收可机械判定的条件：城市、最低年限、可接受学历、必须具备的技能关键词；
5. claims 中无法从原文确认的断言一律 status=UNKNOWN、evidences=[]，禁止伪造证据；
6. requirement 的 weight 为 0~1 之间的小数，同一岗位内之和约等于 1；
7. 输出语言与原文一致。"""

USER_PROMPT_TEMPLATE = """请把下面的岗位描述（JD）解析为结构化岗位 JSON。

结构要求（字段名必须完全一致）：
{{
  "basic": {{"title": "", "company": "", "city": "", "seniority": "JUNIOR|MID|SENIOR|STAFF|PRINCIPAL",
            "employment_type": "FULL_TIME|PART_TIME|INTERN|CONTRACT",
            "salary_range": {{"min": 0, "max": 0, "currency": "CNY|USD|EUR", "period": "MONTH|YEAR|DAY"}}}},
  "requirements": [{{"requirement_id": "req-001", "text": "", "category": "SKILL|EXPERIENCE|EDUCATION|CERTIFICATE|RESPONSIBILITY|OTHER",
                    "type": "MUST_HAVE|NICE_TO_HAVE", "min_years": 0, "weight": 0.2}}],
  "responsibilities": [""],
  "hard_filters": {{"cities": [], "min_years": 0, "degrees": ["BACHELOR"], "must_have_skills": []}},
  "claims": [{{"claim_id": "claim-101", "field": "experience|skill|education|responsibility|other",
               "statement": "", "status": "MET|PARTIALLY_MET|UNMET|UNKNOWN", "evidences": []}}],
  "meta": {{"language": "zh|en|mixed"}}
}}

岗位文档 ID：{job_id}

JD 原文：
<<<
{text}
>>>"""

# 技能词表：只用于 hard_filters.must_have_skills 的确定性回填，不做语义推断
SKILL_VOCAB: tuple[str, ...] = (
    "Python", "Java", "Go", "C++", "C#", "Rust", "Scala", "Ruby", "PHP", "Kotlin",
    "JavaScript", "TypeScript", "React", "Vue", "FastAPI", "Django", "Flask", "Spring",
    "MySQL", "PostgreSQL", "Redis", "MongoDB", "Kafka", "RabbitMQ", "Elasticsearch",
    "Docker", "Kubernetes", "Linux", "Git", "Spark", "Flink", "Hive", "Airflow",
    "Qdrant", "Milvus", "Faiss", "Pinecone", "Weaviate", "pgvector",
    "PyTorch", "TensorFlow", "LangChain", "LangGraph", "LLM", "RAG",
)

DEGREE_ENUM = ("ASSOCIATE", "BACHELOR", "MASTER", "DOCTOR", "OTHER")

_TOP_LEVEL_KEYS = {
    "basic",
    "requirements",
    "responsibilities",
    "hard_filters",
    "claims",
    "vector_ref",
    "meta",
}

_REQ_ID_RE = re.compile(r"^req-[A-Za-z0-9_-]{1,48}$")
_CLAIM_ID_RE = re.compile(r"^claim-[A-Za-z0-9_-]{1,48}$")


def _clip(text: str, limit: int) -> str:
    return (text or "")[:limit]


def build_user_prompt(text: str, job_id: str, *, max_chars: int = DEFAULT_MAX_INPUT_CHARS) -> str:
    return USER_PROMPT_TEMPLATE.format(job_id=job_id, text=_clip(text, max_chars))


def _default_claim() -> dict[str, Any]:
    return {
        "claim_id": "claim-none",
        "field": "other",
        "statement": "未从 JD 中抽取到可验证的事实断言。",
        "status": "UNKNOWN",
        "evidences": [],
        "note": "解析器兜底，未生成任何证据",
    }


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number


def _normalize_requirements(raw: Any) -> list[dict[str, Any]]:
    items = raw if isinstance(raw, list) else []
    normalized: list[dict[str, Any]] = []
    used_ids: set[str] = set()

    for index, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            continue
        req = dict(item)

        req_id = str(req.get("requirement_id") or "")
        if not _REQ_ID_RE.match(req_id) or req_id in used_ids:
            req_id = f"req-{index:03d}"
            suffix = 1
            while req_id in used_ids:
                req_id = f"req-{index:03d}-{suffix}"
                suffix += 1
        used_ids.add(req_id)
        req["requirement_id"] = req_id

        req["text"] = str(req.get("text") or "").strip()
        if not req["text"]:
            continue

        req["category"] = str(req.get("category") or "OTHER").upper()
        req["type"] = "MUST_HAVE" if str(req.get("type") or "").upper() == "MUST_HAVE" else "NICE_TO_HAVE"

        years = _as_float(req.get("min_years"), 0.0)
        req["min_years"] = max(0.0, min(40.0, years))

        weight = _as_float(req.get("weight"), 0.0)
        req["weight"] = max(0.0, min(1.0, weight))
        normalized.append(req)

    total = sum(r["weight"] for r in normalized)
    if total > 1.0 + 1e-6:
        for req in normalized:
            req["weight"] = round(req["weight"] / total, 4)

    return normalized


def _normalize_claims(raw: Any) -> list[dict[str, Any]]:
    items = raw if isinstance(raw, list) else []
    claims: list[dict[str, Any]] = []
    used_ids: set[str] = set()

    for index, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            continue
        claim = dict(item)
        claim_id = str(claim.get("claim_id") or "")
        if not _CLAIM_ID_RE.match(claim_id) or claim_id in used_ids:
            claim_id = f"claim-{100 + index}"
        used_ids.add(claim_id)
        claim["claim_id"] = claim_id
        claim["statement"] = str(claim.get("statement") or "").strip()
        if not claim["statement"]:
            continue
        claim.setdefault("field", "other")
        claim.setdefault("status", "UNKNOWN")
        claim.setdefault("evidences", [])
        claims.append(claim)

    return claims or [_default_claim()]


def _derive_skills(requirements: list[dict[str, Any]]) -> list[str]:
    """从 MUST_HAVE + SKILL 要求里按词表回填技能关键词；抽不到就留空，不猜。"""
    haystack = " ".join(
        r["text"] for r in requirements if r.get("type") == "MUST_HAVE" and r.get("category") == "SKILL"
    ).lower()
    if not haystack:
        return []
    hits: list[str] = []
    for skill in SKILL_VOCAB:
        if skill.lower() in haystack and skill not in hits:
            hits.append(skill)
    return hits[:20]


def _derive_min_years(requirements: list[dict[str, Any]]) -> float:
    years = [
        _as_float(r.get("min_years"), 0.0)
        for r in requirements
        if r.get("type") == "MUST_HAVE" and r.get("category") == "EXPERIENCE"
    ]
    return round(max(years) if years else 0.0, 2)


def _derive_degrees(requirements: list[dict[str, Any]]) -> list[str]:
    needs_degree = any(
        r.get("type") == "MUST_HAVE" and r.get("category") == "EDUCATION" for r in requirements
    )
    # 宁可放宽到全部学历枚举，也不因枚举收窄造成误杀（ADR-0004 §2.5）
    return list(DEGREE_ENUM) if needs_degree else []


def normalize_job(
    payload: dict[str, Any],
    *,
    job_id: str,
    source: str,
    parser_version: str = PARSER_VERSION,
) -> dict[str, Any]:
    """只保留契约允许的字段，补齐身份、hard_filters 下推映射与 meta；合法性交给 schema。"""
    job: dict[str, Any] = {"schema_version": "1.0", "job_id": job_id}
    for key in _TOP_LEVEL_KEYS:
        if key in payload:
            job[key] = payload[key]

    job.setdefault("basic", {})
    job.setdefault("responsibilities", [])

    requirements = _normalize_requirements(payload.get("requirements"))
    job["requirements"] = requirements or [
        {
            "requirement_id": "req-001",
            "text": "JD 未解析出明确要求，需人工复核。",
            "category": "OTHER",
            "type": "NICE_TO_HAVE",
            "min_years": 0.0,
            "weight": 1.0,
        }
    ]

    raw_filters = payload.get("hard_filters") if isinstance(payload.get("hard_filters"), dict) else {}
    basic = job.get("basic") or {}

    cities = [str(c).strip() for c in raw_filters.get("cities") or [] if str(c).strip()]
    if not cities and basic.get("city"):
        cities = [str(basic["city"]).strip()]

    min_years = raw_filters.get("min_years")
    min_years = (
        max(0.0, min(40.0, _as_float(min_years, 0.0)))
        if min_years is not None
        else _derive_min_years(requirements)
    )

    degrees = [
        str(d).upper() for d in raw_filters.get("degrees") or [] if str(d).upper() in DEGREE_ENUM
    ]
    if not degrees:
        degrees = _derive_degrees(requirements)

    skills = [str(s).strip() for s in raw_filters.get("must_have_skills") or [] if str(s).strip()]
    if not skills:
        skills = _derive_skills(requirements)

    job["hard_filters"] = {
        "cities": cities,
        "min_years": round(float(min_years), 2),
        "degrees": degrees,
        "must_have_skills": skills,
        # 字段名由服务端填死，LLM 不允许决定下推目标（ADR-0004 §2.2）
        "pushdown_targets": {key: f"payload.{value}" for key, value in PUSHDOWN_CONTRACT.items()},
    }

    job["claims"] = _normalize_claims(payload.get("claims"))

    original_meta = payload.get("meta") if isinstance(payload.get("meta"), dict) else {}
    job["meta"] = {
        "source": source or "jd/inline",
        "parser_version": parser_version,
        "parsed_at": datetime.now(timezone.utc).isoformat(),
        "language": original_meta.get("language") or "zh",
    }
    return job


def parse_job(
    text: str,
    *,
    job_id: str,
    source: str,
    llm: LLMClient,
    parser_version: str = PARSER_VERSION,
    max_input_chars: int = DEFAULT_MAX_INPUT_CHARS,
) -> dict[str, Any]:
    """自由文本 JD → 合法 job JSON；不合法直接 422，绝不写库。"""
    payload = llm.complete_json(SYSTEM_PROMPT, build_user_prompt(text, job_id, max_chars=max_input_chars))
    job = normalize_job(payload, job_id=job_id, source=source, parser_version=parser_version)
    validate_job(job)
    return job
