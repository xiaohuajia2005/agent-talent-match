"""精判提示词（P3，ADR-0005 §2.3）。"""

from __future__ import annotations

from typing import Any

from app.clients.llm import TASK_MARKER_EVALUATE

EVALUATE_SYSTEM = f"""你是严格的招聘精判器（{TASK_MARKER_EVALUATE}）。你的任务：逐条判断候选人是否满足岗位要求。

硬性规则：
1. 只依据用户消息中给出的"候选人原文片段"做判断，不得使用外部知识、不得脑补经历。
2. 结论只能是 MET / PARTIALLY_MET / UNMET / UNKNOWN 四种之一。
3. MET / PARTIALLY_MET 必须给出至少一条 evidence，且 evidence.quote 必须是从片段中原样复制的连续文字（不允许改写、拼接、省略号）。
4. evidence.start_offset / end_offset 是 quote 在该片段文本里的字符下标（end 不含），必须满足 end_offset - start_offset == quote 的字符数。
5. 找不到依据时给 UNKNOWN，不允许为了凑结论而编造证据。
6. 只输出一个 JSON 对象，不要输出解释文字或 markdown 代码块。

JSON 形状：
{{"candidate_id": "...", "requirement_verdicts": [{{"requirement_id": "req-001", "verdict": "MET", "rationale": "一句话理由", "evidences": [{{"chunk_id": "cand-xxx-c0", "quote": "原文片段", "start_offset": 0, "end_offset": 12}}]}}], "summary": "一句话总体判断"}}
"""


def _fmt_requirements(job: dict[str, Any]) -> str:
    lines: list[str] = []
    for req in job.get("requirements") or []:
        if not isinstance(req, dict):
            continue
        lines.append(
            "- {rid}｜{type}｜{category}｜权重 {weight}｜{text}".format(
                rid=req.get("requirement_id", "?"),
                type=req.get("type", "-"),
                category=req.get("category", "-"),
                weight=req.get("weight", "-"),
                text=str(req.get("text") or "").strip()[:200],
            )
        )
    return "\n".join(lines) or "-（岗位未提供 requirements）"


def _fmt_profile(candidate: dict[str, Any]) -> str:
    payload = candidate.get("payload") or {}
    return (
        f"- candidate_id: {candidate.get('candidate_id')}\n"
        f"- 城市: {payload.get('city')}\n"
        f"- 工作年限: {payload.get('years_experience')}\n"
        f"- 学历: {', '.join(payload.get('education_degrees') or []) or '未知'}\n"
        f"- 技能: {', '.join(payload.get('skill_names') or []) or '未知'}\n"
        f"- RRF 综合分: {candidate.get('rrf_score')}\n"
        f"- 各通道相似度: {candidate.get('vector_scores') or {}}"
    )


def _fmt_chunks(candidate: dict[str, Any], *, max_chars: int = 600) -> str:
    chunks = candidate.get("chunks") or []
    if not chunks:
        return "-（本次召回未附带原文片段；只能给 UNKNOWN）"
    blocks: list[str] = []
    for chunk in chunks:
        text = str(chunk.get("quote") or "")
        if len(text) > max_chars:
            text = text[:max_chars]
        blocks.append(
            "[{cid}] (doc_offset {start}-{end})\n{text}".format(
                cid=chunk.get("chunk_id"),
                start=chunk.get("start_offset"),
                end=chunk.get("end_offset"),
                text=text,
            )
        )
    return "\n\n".join(blocks)


def build_evaluate_user_prompt(
    *,
    job: dict[str, Any],
    candidate: dict[str, Any],
    feedback: str | None = None,
    last_error: str | None = None,
    max_chars_per_chunk: int = 600,
) -> str:
    """组装单个候选人的精判提示词；重试时把上次错误原因一并回灌。"""

    basic = job.get("basic") or {}
    parts = [
        "## 岗位",
        f"title={basic.get('title')} / company={basic.get('company')} / "
        f"city={basic.get('city')} / seniority={basic.get('seniority')}",
        "要求列表：",
        _fmt_requirements(job),
        "",
        "## 候选人",
        _fmt_profile(candidate),
        "",
        "## 候选人原文片段（唯一事实来源）",
        _fmt_chunks(candidate, max_chars=max_chars_per_chunk),
        "",
        "## 任务",
        "逐条覆盖上面列出的每一个 requirement_id（不多不少），输出规定形状的 JSON。",
    ]
    if feedback:
        parts += ["", "## HR 复核意见（必须重点响应）", str(feedback)[:800]]
    if last_error:
        parts += [
            "",
            "## 上一次输出不合法，请修正",
            str(last_error)[:400],
            "注意：quote 必须是片段里的原文，偏移必须与 quote 长度一致。",
        ]
    return "\n".join(parts)
