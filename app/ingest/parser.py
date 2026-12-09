"""简历文本 → candidate JSON：LLM 结构化输出 + 契约校验（ADR-0003 §2.1）。"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from typing import Any

from app.clients.llm import TASK_MARKER_RESUME, LLMClient
from app.contracts import validate_candidate

logger = logging.getLogger(__name__)

PARSER_VERSION = "parser-0.1.0"
MAX_INPUT_CHARS = 12000

# 招聘平台导出的文件名长这样：【采购工程师_合肥 8-11K】储女士 3年.pdf
# 取第一个「_」到空格之间的片段当城市；取不到就返回空串（调用方决定兜底文案）。
_CITY_IN_FILENAME = re.compile(r"【[^】]*?_([^\s】0-9_]+)")


def city_from_filename(filename: str) -> str:
    """从投放文件名里取城市（真实简历正文常常不写现居城市）。"""
    match = _CITY_IN_FILENAME.search(filename or "")
    return match.group(1).strip() if match else ""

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


def _clamp(value: Any, limit: int) -> Any:
    """超长字符串按契约上限截断（LLM 会把「技能名」写成半页外设清单）。"""
    if isinstance(value, str):
        return value.strip()[:limit]
    return value


_DEGREES = {"ASSOCIATE", "BACHELOR", "MASTER", "DOCTOR", "OTHER"}
_DEGREE_ALIASES = {
    "本科": "BACHELOR",
    "学士": "BACHELOR",
    "硕士": "MASTER",
    "研究生": "MASTER",
    "博士": "DOCTOR",
    "大专": "ASSOCIATE",
    "专科": "ASSOCIATE",
    "高中": "OTHER",
    "中专": "OTHER",
}
_SKILL_LEVELS = {"BEGINNER", "INTERMEDIATE", "ADVANCED", "EXPERT"}
_CLAIM_FIELDS = {"education", "experience", "skill", "project", "certificate", "language", "other"}
_CLAIM_STATUSES = {"MET", "PARTIALLY_MET", "UNMET", "UNKNOWN"}
_YEAR_MONTH = re.compile(r"(\d{4})\D{0,3}(\d{1,2})?")
_PROJECT_ID = re.compile(r"^proj-[A-Za-z0-9_-]{1,48}$")
_CLAIM_ID = re.compile(r"^claim-[A-Za-z0-9_-]{1,48}$")

# 平台导出文件名：【FAE 产品应用工程师_合肥 150-160元_天】刘仁洋 27年应届生.pdf
_FILENAME_PARTS = re.compile(r"^【(?P<position>[^_】]+)_[^】]*】(?P<name>[^\s（(]+)")


def _filename_parts(filename: str) -> tuple[str, str]:
    match = _FILENAME_PARTS.search(filename or "")
    if not match:
        return "", ""
    return match.group("position").strip(), match.group("name").strip()


def position_from_filename(filename: str) -> str:
    return _filename_parts(filename)[0]


def name_from_filename(filename: str) -> str:
    return _filename_parts(filename)[1]


def _clamp(value: Any, limit: int) -> Any:
    """超长字符串按契约上限截断（LLM 会把「技能名」写成半页外设清单）。"""
    if isinstance(value, str):
        return value.strip()[:limit]
    return value


def _month(value: Any) -> str | None:
    """把 2020-3 / 2020.03 / 2020年3月 统一成契约要求的 YYYY-MM。"""
    if not isinstance(value, str):
        return None
    match = _YEAR_MONTH.search(value)
    if not match:
        return None
    year = int(match.group(1))
    month = int(match.group(2) or 1)
    if not 1950 <= year <= 2100:
        return None
    return f"{year:04d}-{min(max(month, 1), 12):02d}"


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"true", "1", "yes", "y", "是", "至今", "now", "present"}
    return bool(value)


def _clean_education(raw: Any) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for edu in raw or []:
        if not isinstance(edu, dict):
            continue
        degree = str(edu.get("degree") or "").strip()
        degree = _DEGREE_ALIASES.get(degree, degree.upper())
        item: dict[str, Any] = {
            "degree": degree if degree in _DEGREES else "OTHER",
            "school": _clamp(edu.get("school"), 64) or "未填写",
            "major": _clamp(edu.get("major"), 64) or "未填写",
        }
        # LLM 会把「至今」写成 0、把入学年份写成 202（少一位），契约只认 1950–2100。
        for key in ("start_year", "end_year"):
            value = edu.get(key)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                continue
            if 1950 <= int(value) <= 2100:
                item[key] = int(value)
        items.append(item)
    if not items:
        items = [{"degree": "OTHER", "school": "未填写", "major": "未填写"}]
    return items[:10]


def _clean_skills(raw: Any) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for skill in raw or []:
        if not isinstance(skill, dict):
            continue
        name = _clamp(skill.get("name"), 48)
        if not name:
            continue
        level = str(skill.get("level") or "").strip().upper()
        item: dict[str, Any] = {
            "name": name,
            "level": level if level in _SKILL_LEVELS else "INTERMEDIATE",
        }
        years = skill.get("years")
        if isinstance(years, (int, float)) and not isinstance(years, bool) and 0 <= years <= 40:
            item["years"] = float(years)
        last = skill.get("last_used_year")
        if isinstance(last, int) and not isinstance(last, bool) and 1990 <= last <= 2100:
            item["last_used_year"] = last
        items.append(item)
    return items[:50]


def _clean_experiences(raw: Any) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for exp in raw or []:
        if not isinstance(exp, dict):
            continue
        start = _month(exp.get("start"))
        if not start:
            # 没有可解析的起始月份就没有时间线，留下只会污染工作年限计算。
            continue
        is_current = _as_bool(exp.get("is_current"))
        end = None if is_current else _month(exp.get("end"))
        if end is None:
            is_current = True  # 契约：is_current=true 时 end 必须为 null
        item: dict[str, Any] = {
            "company": _clamp(exp.get("company"), 80) or "未填写公司",
            "title": _clamp(exp.get("title"), 64) or "未填写职位",
            "start": start,
            "end": end,
            "is_current": is_current,
        }
        description = _clamp(exp.get("description"), 800)
        if description:
            item["description"] = description
        highlights = [
            _clamp(h, 300)
            for h in (exp.get("highlights") or [])
            if isinstance(h, str) and _clamp(h, 300)
        ]
        if highlights:
            item["highlights"] = highlights[:10]
        items.append(item)
    return items[:30]


def _clean_projects(raw: Any) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for index, project in enumerate(raw or [], start=1):
        if not isinstance(project, dict):
            continue
        project_id = str(project.get("project_id") or "").strip()
        if not _PROJECT_ID.match(project_id):
            project_id = f"proj-auto{index}"
        item: dict[str, Any] = {
            "project_id": project_id,
            "name": _clamp(project.get("name"), 80) or "未命名项目",
            "role": _clamp(project.get("role"), 64) or "参与",
        }
        description = _clamp(project.get("description"), 800)
        if description:
            item["description"] = description
        tech_stack = [
            _clamp(tech, 40)
            for tech in (project.get("tech_stack") or [])
            if isinstance(tech, str) and _clamp(tech, 40)
        ]
        if tech_stack:
            item["tech_stack"] = tech_stack[:20]
        highlights = [
            _clamp(h, 300)
            for h in (project.get("highlights") or [])
            if isinstance(h, str) and _clamp(h, 300)
        ]
        if highlights:
            item["highlights"] = highlights[:10]
        items.append(item)
    return items[:30]


def _clean_claims(raw: Any) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for index, claim in enumerate(raw or [], start=1):
        if not isinstance(claim, dict):
            continue
        statement = _clamp(claim.get("statement"), 300)
        if not statement:
            continue
        claim_id = str(claim.get("claim_id") or "").strip()
        if not _CLAIM_ID.match(claim_id):
            claim_id = f"claim-auto{index}"
        field = str(claim.get("field") or "other").strip().lower()
        status = str(claim.get("status") or "UNKNOWN").strip().upper()
        item: dict[str, Any] = {
            "claim_id": claim_id,
            "field": field if field in _CLAIM_FIELDS else "other",
            "statement": statement,
            "status": status if status in _CLAIM_STATUSES else "UNKNOWN",
            "evidences": [e for e in (claim.get("evidences") or []) if isinstance(e, dict)][:5],
        }
        note = _clamp(claim.get("note"), 300)
        if note:
            item["note"] = note
        items.append(item)
    return items[:50]


def _clamp_candidate(candidate: dict[str, Any]) -> None:
    """把 LLM 自由发挥的字段压回契约：先是长度上限，再是枚举/时间格式，最后补必填。"""
    basic = candidate.get("basic") or {}
    for key, limit in (("name", 64), ("target_title", 64), ("city", 32)):
        if key in basic:
            basic[key] = _clamp(basic[key], limit)
    basic["education"] = _clean_education(basic.get("education"))
    links = basic.get("links")
    if isinstance(links, dict):
        basic["links"] = {
            key: _clamp(value, 200)
            for key, value in links.items()
            if key in ("github", "blog", "portfolio") and isinstance(value, str)
        } or None
        if basic["links"] is None:
            basic.pop("links")
    candidate["basic"] = basic

    candidate["skills"] = _clean_skills(candidate.get("skills"))
    candidate["experiences"] = _clean_experiences(candidate.get("experiences"))
    candidate["projects"] = _clean_projects(candidate.get("projects"))
    candidate["claims"] = _clean_claims(candidate.get("claims")) or [_default_claim()]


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
    _clamp_candidate(candidate)

    original_meta = candidate.get("meta") or {}
    candidate["meta"] = {
        "source_file": _clamp(source_file, 200) or "resume.pdf",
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
    # 契约要求 basic.city 非空，但真实简历（尤其是平台导出的）经常只字未提城市。
    # 先用文件名里的投放城市兜底，再不行写「未填写」——它不会命中任何城市硬过滤，
    # 相当于把「不知道」如实记录下来，而不是编一个城市。
    basic = candidate.setdefault("basic", {})
    if not str(basic.get("city") or "").strip():
        basic["city"] = city_from_filename(source_file) or "未填写"
    # 真实简历经常只写「个人简历」当抬头、不写求职意向；这两项契约要求非空，
    # 优先用投放文件名里的岗位名 / 候选人姓名兜底（不同岗位的同一份简历因此可区分）。
    if not str(basic.get("target_title") or "").strip():
        basic["target_title"] = position_from_filename(source_file) or "未填写岗位"
    if not str(basic.get("name") or "").strip():
        basic["name"] = name_from_filename(source_file) or "未填写姓名"
    validate_candidate(candidate)
    return candidate
