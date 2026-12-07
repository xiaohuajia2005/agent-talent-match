"""人才库视图数据装配：把「Qdrant 候选人 / 报告分数 / 岗位标题 / 人工备注」拼成列表行。

刻意保持只读：本模块不做任何向量写入或打分，只把已有事实对齐到前端表格需要的列。
"""

from __future__ import annotations

import logging
import re
from typing import Any, Iterable

from app.talent.store import TalentStore

logger = logging.getLogger(__name__)

_GENDER_RE = re.compile(r"性别[:：]\s*(男|女)")
_SCHOOL_HINTS = ("应届", "在校", "校招", "实习经历", "校园")
_NAME_BAD_CHARS = ("@", "：", ":", "|", "/", "\\", "（", "(")


def initial_of(name: str) -> str:
    """姓名首字母：中文取拼音首字母，英文取大写首字母，其余归入 #。"""
    text = (name or "").strip()
    if not text:
        return "#"
    first = text[0]
    if first.isascii() and first.isalnum():
        return first.upper()
    try:  # pragma: no cover - 依赖第三方纯 py 库，缺失时走兜底
        from pypinyin import lazy_pinyin

        letter = lazy_pinyin(first)[0][:1].upper()
        return letter if letter.isalpha() else "#"
    except Exception:  # noqa: BLE001
        return "#"


def guess_name(text: str) -> str:
    """从简历正文首行猜姓名：首行短、无联系方式、无冒号时视为姓名。"""
    for raw_line in (text or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if len(line) <= 20 and not any(ch in line for ch in _NAME_BAD_CHARS):
            return line
        return ""
    return ""


def parse_gender(text: str) -> str:
    match = _GENDER_RE.search(text or "")
    return match.group(1) if match else ""


def derive_employment_type(years: float | None, text: str = "") -> str:
    """校招/社招：有工作年限且超过 1 年判社招；应届/在校关键词优先判校招。"""
    if any(hint in (text or "") for hint in _SCHOOL_HINTS):
        return "校招"
    if years is None:
        return ""
    return "校招" if float(years) <= 1.0 else "社招"


def _coverage(stats: dict[str, Any] | None) -> float | None:
    if not stats:
        return None
    value = stats.get("coverage")
    if isinstance(value, (int, float)):
        return float(value)
    scored, requirements = stats.get("scored"), stats.get("requirements")
    if isinstance(scored, (int, float)) and isinstance(requirements, (int, float)) and requirements:
        return float(scored) / float(requirements)
    return None


def latest_scores(reports: Iterable[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """每个候选人取最近一份报告里的分数与匹配度。"""
    best: dict[str, dict[str, Any]] = {}
    for report in reports:
        job_id = report.get("job_id") or ""
        created = report.get("approved_at") or report.get("created_at") or ""
        snapshot = report.get("job_snapshot") or {}
        snapshot_title = snapshot.get("title") or (snapshot.get("basic") or {}).get("title") or ""
        for candidate in report.get("candidates") or []:
            cid = candidate.get("candidate_id")
            if not cid:
                continue
            current = best.get(cid)
            if current and str(current.get("created_at")) >= str(created):
                continue
            best[cid] = {
                "report_id": report.get("report_id"),
                "job_id": job_id,
                "job_title": snapshot_title,
                "created_at": created,
                "total_score": candidate.get("total_score"),
                "coverage": _coverage(candidate.get("stats")),
                "recommendation": candidate.get("recommendation"),
                "needs_manual_check": bool(candidate.get("needs_manual_check")),
            }
    return best


def build_rows(
    profiles: Iterable[dict[str, Any]],
    scores: dict[str, dict[str, Any]],
    job_titles: dict[str, str],
    notes: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for profile in profiles:
        cid = profile.get("candidate_id")
        score = scores.get(cid) or {}
        note = notes.get(cid) or {}
        job_id = score.get("job_id") or ""
        # 岗位可能已从库里下线：先查目录标题，再退回报快照标题，最后才显示占位
        job_title = job_titles.get(job_id) or score.get("job_title") or ""
        if not job_title:
            job_title = "岗位已下线" if job_id else "未投递"
        rows.append(
            {
                "candidate_id": cid,
                "name": profile.get("name") or "未解析姓名",
                "initial": initial_of(profile.get("name") or ""),
                "job_title": job_title,
                "job_id": job_id,
                "employment_type": profile.get("employment_type") or "—",
                "gender": profile.get("gender") or "—",
                "llm_score": score.get("total_score"),
                "match_pct": (round(float(score["coverage"]) * 100, 1) if score.get("coverage") is not None else None),
                "recommendation": score.get("recommendation") or "",
                "needs_manual_check": bool(score.get("needs_manual_check")),
                "city": profile.get("city") or "",
                "target_title": profile.get("target_title") or "",
                "years_experience": profile.get("years_experience"),
                "education": profile.get("education") or "",
                "skills": profile.get("skills") or [],
                "source_file": profile.get("source_file") or "",
                "report_id": score.get("report_id"),
                "note": note.get("note") or "",
                "note_updated_at": note.get("updated_at") or "",
            }
        )
    rows.sort(key=lambda row: (row["initial"], row["name"]))
    return rows


def group_by_initial(rows: Iterable[dict[str, Any]]) -> list[tuple[str, list[dict[str, Any]]]]:
    groups: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        groups.setdefault(row.get("initial") or "#", []).append(row)
    return [(key, groups[key]) for key in sorted(groups)]


def profile_from_payload(payload: dict[str, Any], text: str = "") -> dict[str, Any]:
    """Qdrant 候选人 payload → 人才档案；缺失字段留空，不编造。"""
    basic = payload.get("basic") or {}
    years = basic.get("years_experience")
    name = guess_name(text) or str(payload.get("title") or "").strip()
    return {
        "candidate_id": payload.get("doc_id") or "",
        "name": name,
        "gender": parse_gender(text),
        "employment_type": derive_employment_type(years, text),
        "target_title": payload.get("title") or "",
        "city": basic.get("city") or "",
        "years_experience": years,
        "education": "、".join(payload.get("education_degrees") or []),
        "skills": payload.get("skill_names") or [],
        "source_file": payload.get("source_file") or "",
    }
