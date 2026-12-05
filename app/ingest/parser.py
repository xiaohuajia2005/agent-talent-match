"""简历文本 → candidate JSON：LLM 结构化输出 + 契约校验（ADR-0003 §2.1）。"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from app.clients.llm import TASK_MARKER_RESUME, LLMClient
from app.contracts import validate_candidate

logger = logging.getLogger(__name__)

PARSER_VERSION = "parser-0.1.0"
MAX_INPUT_CHARS = 12000

SYSTEM_PROMPT = f"""你是严谨的{TASK_MARKER_RESUME}。要求：
1. 只输出一个 JSON 对象，字段必须符合给定结构，不要输出解释文字；
2. 禁止编造简历中不存在的经历、技能、学历；
3. 无法从原文确认的事实，不要写成 MET；claims 中拿不到证据的一律 status=UNKNOWN、evidences=[]；
4. years_experience 为数字（如 3.5），没有明确年限时按经历区间估算并保留一位小数；
5. experiences 中 is_current=true 时 end 必须为 null；
6. 输出语言与原文一致。
7. claims[].evidences 必须是对象数组，且本阶段一律输出 []（简历解析阶段不产出证据，
   证据由后续 evidence/verify 环节按 chunk 回查生成）；禁止把证据写成字符串。"""

USER_PROMPT_TEMPLATE = """请把下面的简历文本解析为候选人 JSON。

结构要求（字段名必须完全一致）：
{{
  "basic": {{"name": "", "target_title": "", "city": "", "years_experience": 0,
            "education": [{{"degree": "BACHELOR|MASTER|DOCTOR|ASSOCIATE|OTHER",
                            "school": "", "major": "", "start_year": 0, "end_year": 0}}]}},
  "skills": [{{"name": "", "level": "BEGINNER|INTERMEDIATE|ADVANCED|EXPERT", "years": 0}}],
  "experiences": [{{"company": "", "title": "", "start": "YYYY-MM", "end": null, "is_current": true, "description": ""}}],
  "projects": [{{"project_id": "proj-xxx", "name": "", "role": "", "description": "", "tech_stack": []}}],
  "claims": [{{"claim_id": "claim-xxx", "field": "education|experience|skill|project|other",
               "statement": "", "status": "MET|PARTIALLY_MET|UNMET|UNKNOWN", "evidences": []}}],
  "meta": {{"language": "zh|en|mixed"}}
}}

候选人文档 ID：{doc_id}

简历文本：
<<<
{text}
>>>"""


def build_user_prompt(text: str, doc_id: str) -> str:
    clipped = text[:MAX_INPUT_CHARS]
    return USER_PROMPT_TEMPLATE.format(doc_id=doc_id, text=clipped)


_TOP_LEVEL_KEYS = {
    "basic",
    "skills",
    "experiences",
    "projects",
    "claims",
    "vector_ref",
    "meta",
}


def _default_claim() -> dict[str, Any]:
    return {
        "claim_id": "claim-none",
        "field": "other",
        "statement": "未从简历中抽取到可验证的事实断言。",
        "status": "UNKNOWN",
        "evidences": [],
        "note": "解析器兜底，未生成任何证据",
    }


def _sanitize_claims(claims: list[Any]) -> list[Any]:
    """真实 LLM 常把 evidences 写成字符串数组（如 ["个人简介：3 年后端..."])。

    证据对象必须带 chunk_id / 偏移，简历解析阶段无法产出，所以这里做两件事：
    1. 丢弃非对象形式的 evidence（不做字符串到对象的臆造转换）；
    2. MET / PARTIALLY_MET 但已无证据的断言，按 ADR-0002 降级为 UNKNOWN（保留 note）。
    """

    cleaned: list[Any] = []
    for claim in claims:
        if not isinstance(claim, dict):
            continue
        evidences = [e for e in (claim.get("evidences") or []) if isinstance(e, dict)]
        claim["evidences"] = evidences
        if claim.get("status") in ("MET", "PARTIALLY_MET") and not evidences:
            claim["status"] = "UNKNOWN"
            note = claim.get("note")
            claim["note"] = (note + "；" if isinstance(note, str) and note else "") + (
                "解析阶段无结构化证据，按 ADR-0002 降级为 UNKNOWN"
            )[:300]
        cleaned.append(claim)
    return cleaned


def normalize_candidate(
    payload: dict[str, Any],
    *,
    doc_id: str,
    source_file: str,
    parser_version: str = PARSER_VERSION,
) -> dict[str, Any]:
    """只保留契约允许的顶层字段，补齐身份与元信息，其余交给 schema 判定。"""
    candidate: dict[str, Any] = {"schema_version": "1.0", "candidate_id": doc_id}
    for key in _TOP_LEVEL_KEYS:
        if key in payload:
            candidate[key] = payload[key]

    candidate.setdefault("skills", [])
    candidate.setdefault("experiences", [])
    candidate.setdefault("projects", [])
    if not candidate.get("claims"):
        candidate["claims"] = [_default_claim()]
    else:
        candidate["claims"] = _sanitize_claims(list(candidate["claims"]))
        if not candidate["claims"]:
            candidate["claims"] = [_default_claim()]

    basic = candidate.get("basic") or {}
    if "years_experience" in basic and isinstance(basic["years_experience"], str):
        try:
            basic["years_experience"] = float(basic["years_experience"])
        except ValueError:
            basic["years_experience"] = 0.0
    candidate["basic"] = basic

    original_meta = candidate.get("meta") or {}
    candidate["meta"] = {
        "source_file": source_file,
        "parser_version": parser_version,
        "parsed_at": datetime.now(timezone.utc).isoformat(),
        "language": original_meta.get("language") or "zh",
    }
    return candidate


def parse_candidate(
    text: str,
    *,
    doc_id: str,
    source_file: str,
    llm: LLMClient,
    parser_version: str = PARSER_VERSION,
) -> dict[str, Any]:
    payload = llm.complete_json(SYSTEM_PROMPT, build_user_prompt(text, doc_id))
    candidate = normalize_candidate(
        payload, doc_id=doc_id, source_file=source_file, parser_version=parser_version
    )
    validate_candidate(candidate)
    return candidate
