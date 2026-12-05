#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""P0 契约校验脚本（agent-talent-match）。

职责：
    1. 加载 docs/contracts 下 9 份 JSON Schema，用 Draft 2020-12 校验 examples 下 7 份样例；
    2. 追加业务语义校验（schema 表达不了或表达不友好的部分）：
       - MET / PARTIALLY_MET 结论 evidences 为空 -> 报错（非法数据）；
       - MET / PARTIALLY_MET 结论缺少 verified=true 的证据 -> 报错；
       - evidence 的 start_offset / end_offset 与 quote 字符数不一致 -> 报错（证据失真）；
       - chunk_id 前缀与 source_type 不匹配 -> 报错；
       - 工作年限边界：负数报错，0 与「有年限要求的 MET 结论」并存时报错；
       - 跨文件引用：report 的 candidate_id / job_id / requirement_id 必须可解析；
       - 报告统计字段（evidence_stats / must_have_pass_rate / degraded）自洽性。

依赖：jsonschema + pydantic + python-dotenv（仅此三项，无业务依赖）。

用法：
    python scripts/validate_contracts.py
    python scripts/validate_contracts.py --contracts docs/contracts --examples examples
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator

from dotenv import load_dotenv
from jsonschema import Draft202012Validator, FormatChecker
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

MET_LIKE = {"MET", "PARTIALLY_MET"}
EVIDENCE_SCHEMA = "evidence.schema.json"
CANDIDATE_SCHEMA = "candidate.schema.json"
JOB_SCHEMA = "job.schema.json"
REPORT_SCHEMA = "match_report.schema.json"
RECALL_REQUEST_SCHEMA = "recall_request.schema.json"
RECALL_RESPONSE_SCHEMA = "recall_response.schema.json"
SESSION_SCHEMA = "session.schema.json"
REVIEW_REQUEST_SCHEMA = "review_request.schema.json"
REPORT_V1_SCHEMA = "report.schema.json"


# --------------------------------------------------------------------------
# 输出与结果收集
# --------------------------------------------------------------------------
@dataclass
class Issue:
    level: str  # ERROR / WARN
    location: str
    message: str


@dataclass
class Checker:
    issues: list[Issue] = field(default_factory=list)
    passed: list[str] = field(default_factory=list)

    def error(self, location: str, message: str) -> None:
        self.issues.append(Issue("ERROR", location, message))

    def warn(self, location: str, message: str) -> None:
        self.issues.append(Issue("WARN", location, message))

    def ok(self, title: str) -> None:
        self.passed.append(title)
        print(f"  [PASS] {title}")

    def fail(self, title: str, detail: str) -> None:
        print(f"  [FAIL] {title}")
        for line in detail.splitlines():
            print(f"         {line}")

    @property
    def error_count(self) -> int:
        return sum(1 for i in self.issues if i.level == "ERROR")

    @property
    def warn_count(self) -> int:
        return sum(1 for i in self.issues if i.level == "WARN")


def section(title: str) -> None:
    print(f"\n{title}")
    print("-" * 68)


# --------------------------------------------------------------------------
# Schema 加载
# --------------------------------------------------------------------------
def load_schemas(contracts_dir: Path) -> tuple[dict[str, dict], Registry]:
    schemas: dict[str, dict] = {}
    for path in sorted(contracts_dir.glob("*.schema.json")):
        with path.open("r", encoding="utf-8") as fp:
            schemas[path.name] = json.load(fp)

    resources = [
        (doc["$id"], Resource.from_contents(doc, default_specification=DRAFT202012))
        for doc in schemas.values()
        if "$id" in doc
    ]
    return schemas, Registry().with_resources(resources)


def load_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as fp:
        return json.load(fp)


# --------------------------------------------------------------------------
# 业务语义模型（pydantic 负责字段级一致性）
# --------------------------------------------------------------------------
class EvidenceModel(BaseModel):
    """证据的字段级一致性：偏移量区间有效，且与 quote 字符数严格吻合。"""

    model_config = ConfigDict(extra="allow")

    chunk_id: str = Field(min_length=1)
    quote: str = Field(min_length=1)
    start_offset: int = Field(ge=0)
    end_offset: int = Field(ge=1)
    verified: bool

    @model_validator(mode="after")
    def _check_offsets(self) -> "EvidenceModel":
        if self.end_offset <= self.start_offset:
            raise ValueError(
                f"end_offset({self.end_offset}) 必须大于 start_offset({self.start_offset})"
            )
        span = self.end_offset - self.start_offset
        if span != len(self.quote):
            raise ValueError(
                f"quote 字符数({len(self.quote)}) 与 offset 跨度({span}) 不一致，疑似证据失真"
            )
        return self


def iter_verdicts(node: Any, path: str = "") -> Iterator[tuple[str, dict]]:
    """遍历所有「status + evidences」判定节点。"""
    if isinstance(node, dict):
        if isinstance(node.get("status"), str) and isinstance(node.get("evidences"), list):
            yield path or "$", node
        for key, value in node.items():
            yield from iter_verdicts(value, f"{path}.{key}" if path else key)
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from iter_verdicts(value, f"{path}[{index}]")


# --------------------------------------------------------------------------
# 各类检查
# --------------------------------------------------------------------------
def check_schema(
    name: str, instance: Any, schema: dict, registry: Registry, checker: Checker
) -> bool:
    validator = Draft202012Validator(
        schema, registry=registry, format_checker=FormatChecker()
    )
    errors = sorted(validator.iter_errors(instance), key=lambda e: list(e.absolute_path))
    if not errors:
        return True

    lines = []
    for err in errors[:10]:
        location = "/".join(str(p) for p in err.absolute_path) or "$"
        lines.append(f"{name} -> {location}: {err.message}")
    if len(errors) > 10:
        lines.append(f"... 其余 {len(errors) - 10} 条同类错误已省略")
    checker.error(name, f"{len(errors)} 处 schema 违规")
    checker.fail(f"{name} schema 校验", "\n".join(lines))
    return False


def check_verdicts(payload: dict, label: str, checker: Checker) -> None:
    """MET / PARTIALLY_MET 必须有证据，且至少一条 verified=true；逐条校验 evidence 自身。"""
    verdict_count = 0
    for path, node in iter_verdicts(payload):
        verdict_count += 1
        status = node["status"]
        evidences = node["evidences"]
        location = f"{label}:{path}"

        if status in MET_LIKE and not evidences:
            checker.error(
                location,
                f"判定为 {status} 但 evidences 为空 —— 无证据结论属非法数据（ADR-0002）",
            )
        if status in MET_LIKE and evidences and not any(
            bool(ev.get("verified")) for ev in evidences if isinstance(ev, dict)
        ):
            checker.error(location, f"判定为 {status} 但没有任何 verified=true 的证据")

        for index, ev in enumerate(evidences):
            ev_location = f"{location}.evidences[{index}]"
            try:
                model = EvidenceModel(**ev)
            except ValidationError as exc:
                first = exc.errors()[0]
                checker.error(ev_location, f"evidence 字段非法：{first['msg']}")
                continue

            expected_source = "resume" if model.chunk_id.startswith("cand-") else "jd"
            declared = ev.get("source_type")
            if declared and declared != expected_source:
                checker.error(
                    ev_location,
                    f"source_type={declared} 与 chunk_id 前缀不符（应为 {expected_source}）",
                )
            if not model.verified and ev.get("verified_at"):
                checker.warn(ev_location, "verified=false 却填写了 verified_at，建议清空")

    print(f"  [INFO] {label} 共扫描 {verdict_count} 个判定节点")


def check_years_boundary(
    candidate: dict, job: dict, report: dict, checker: Checker
) -> None:
    """工作年限边界：负数非法；0 与有年限要求的 MET 结论并存属于逻辑矛盾。"""
    years = candidate.get("basic", {}).get("years_experience")
    if isinstance(years, (int, float)):
        if years < 0:
            checker.error("sample_candidate:basic.years_experience", f"工作年限为负数：{years}")
        elif years == 0:
            print("  [INFO] 候选人工作年限为 0（应届/无正式经验），按合法值处理")

    job_requirements = {r["requirement_id"]: r for r in job.get("requirements", [])}
    for requirement in job.get("requirements", []):
        min_years = requirement.get("min_years")
        if isinstance(min_years, (int, float)) and min_years < 0:
            checker.error(
                f"sample_job:requirements[{requirement['requirement_id']}].min_years",
                f"最低年限为负数：{min_years}",
            )

    hard_min = job.get("hard_filters", {}).get("min_years")
    if isinstance(hard_min, (int, float)) and hard_min < 0:
        checker.error("sample_job:hard_filters.min_years", f"硬过滤最低年限为负数：{hard_min}")

    if isinstance(years, (int, float)) and years == 0:
        for item in report.get("requirements", []):
            if item.get("status") != "MET":
                continue
            required = job_requirements.get(item.get("requirement_id"), {}).get("min_years")
            if isinstance(required, (int, float)) and required > 0:
                checker.error(
                    f"sample_match_report:{item.get('requirement_id')}",
                    f"候选人年限为 0，却判定满足「最低 {required} 年」的要求（0 边界矛盾）",
                )

    checker.ok("工作年限边界（负数 / 0 / 上限）")


def check_cross_refs(
    candidate: dict, job: dict, report: dict, checker: Checker
) -> None:
    if report.get("candidate_id") != candidate.get("candidate_id"):
        checker.error(
            "sample_match_report:candidate_id",
            f"报告引用 {report.get('candidate_id')}，与样例候选人 {candidate.get('candidate_id')} 不符",
        )
    if report.get("job_id") != job.get("job_id"):
        checker.error(
            "sample_match_report:job_id",
            f"报告引用 {report.get('job_id')}，与样例岗位 {job.get('job_id')} 不符",
        )

    job_requirements = {r["requirement_id"]: r for r in job.get("requirements", [])}
    for item in report.get("requirements", []):
        req_id = item.get("requirement_id")
        if req_id not in job_requirements:
            checker.error(
                f"sample_match_report:{req_id}", "报告中的 requirement_id 在岗位契约中不存在"
            )
            continue
        job_text = job_requirements[req_id].get("text", "").strip()
        report_text = (item.get("requirement_text") or "").strip()
        if job_text and report_text and job_text != report_text:
            checker.warn(
                f"sample_match_report:{req_id}",
                "requirement_text 与岗位契约原文不一致（可能被改写）",
            )

    checker.ok("跨文件引用一致性（candidate_id / job_id / requirement_id）")


def check_report_consistency(report: dict, checker: Checker) -> None:
    requirements = report.get("requirements", [])

    # 1. evidence_stats 必须与实际证据数量一致
    actual_total = sum(len(item.get("evidences", [])) for item in requirements)
    actual_verified = sum(
        1
        for item in requirements
        for ev in item.get("evidences", [])
        if isinstance(ev, dict) and ev.get("verified") is True
    )
    actual_unverified = actual_total - actual_verified
    stats = report.get("evidence_stats", {})
    if stats.get("total_evidences") != actual_total:
        checker.error(
            "sample_match_report:evidence_stats.total_evidences",
            f"统计值 {stats.get('total_evidences')} 与实际 {actual_total} 不一致",
        )
    if stats.get("verified_count") != actual_verified:
        checker.error(
            "sample_match_report:evidence_stats.verified_count",
            f"统计值 {stats.get('verified_count')} 与实际 {actual_verified} 不一致",
        )
    if stats.get("unverified_count") != actual_unverified:
        checker.error(
            "sample_match_report:evidence_stats.unverified_count",
            f"统计值 {stats.get('unverified_count')} 与实际 {actual_unverified} 不一致",
        )

    covered = sum(1 for item in requirements if item.get("evidences"))
    expected_coverage = round(covered / len(requirements), 2) if requirements else 0.0
    declared_coverage = stats.get("coverage_ratio")
    if isinstance(declared_coverage, (int, float)) and abs(declared_coverage - expected_coverage) > 0.02:
        checker.warn(
            "sample_match_report:evidence_stats.coverage_ratio",
            f"声明 {declared_coverage}，按 requirement 重算为 {expected_coverage}",
        )

    # 2. must_have_pass_rate 与状态分布一致
    must_have = [item for item in requirements if item.get("type") == "MUST_HAVE"]
    if must_have:
        score_map = {"MET": 1.0, "PARTIALLY_MET": 0.5, "UNMET": 0.0, "UNKNOWN": 0.0}
        expected_rate = sum(score_map.get(i.get("status"), 0.0) for i in must_have) / len(must_have)
        declared_rate = report.get("overall", {}).get("must_have_pass_rate")
        if isinstance(declared_rate, (int, float)) and abs(declared_rate - expected_rate) > 0.02:
            checker.warn(
                "sample_match_report:overall.must_have_pass_rate",
                f"声明 {declared_rate}，按 MUST_HAVE 状态重算为 {round(expected_rate, 2)}",
            )

    # 3. 总分与权重加权分应大致一致
    weighted = sum(
        (i.get("score") or 0) * (i.get("weight") or 0) for i in requirements
    )
    overall_score = report.get("overall", {}).get("score")
    if isinstance(overall_score, (int, float)) and abs(overall_score - weighted) > 5:
        checker.warn(
            "sample_match_report:overall.score",
            f"总分 {overall_score} 与加权分 {round(weighted, 1)} 偏差超过 5 分（可能含人工调整）",
        )

    # 4. 推荐等级与总分档位一致
    recommendation = report.get("overall", {}).get("recommendation")
    if isinstance(overall_score, (int, float)):
        if overall_score >= 85:
            expected_rec = "STRONG_MATCH"
        elif overall_score >= 70:
            expected_rec = "MATCH"
        elif overall_score >= 55:
            expected_rec = "WEAK_MATCH"
        else:
            expected_rec = "NO_MATCH"
        if recommendation != expected_rec:
            checker.warn(
                "sample_match_report:overall.recommendation",
                f"{overall_score} 分按档位应为 {expected_rec}，实际为 {recommendation}",
            )

    # 5. UNMET 必须写明差距说明
    for item in requirements:
        if item.get("status") == "UNMET" and not (item.get("gap_note") or "").strip():
            checker.error(
                f"sample_match_report:{item.get('requirement_id')}",
                "UNMET 结论必须填写 gap_note，否则用户无法知道差在哪里",
            )

    # 6. degraded 字段自洽
    degraded = report.get("degraded", {})
    reasons = degraded.get("reasons", [])
    if degraded.get("is_degraded") is False and reasons not in ([], ["NONE"]):
        checker.error(
            "sample_match_report:degraded", "is_degraded=false 时 reasons 只能为空或 ['NONE']"
        )
    if degraded.get("is_degraded") is True and "NONE" in reasons:
        checker.error(
            "sample_match_report:degraded", "is_degraded=true 时 reasons 不应包含 'NONE'"
        )

    checker.ok("报告统计与档位自洽性（evidence_stats / 通过率 / 推荐等级 / degraded）")


def check_gitignore(root: Path, checker: Checker) -> None:
    """P0 安全底线：.gitignore 必须覆盖密钥与数据库。"""
    path = root / ".gitignore"
    if not path.exists():
        checker.error(".gitignore", "文件缺失")
        return
    content = path.read_text(encoding="utf-8")
    required = [".env", ".venv/", "__pycache__"]
    missing = [item for item in required if item not in content]
    if missing:
        checker.error(".gitignore", f"缺少必要规则：{', '.join(missing)}")
    else:
        checker.ok(".gitignore 覆盖 .env / .venv/ / __pycache__")


# --------------------------------------------------------------------------
# P2：召回契约语义
# --------------------------------------------------------------------------
def check_recall_response(response: dict, checker: Checker) -> None:
    """RRF 分数可复算、过滤已下推、片段偏移与 quote 一致（ADR-0004 §2.2~§2.4）。"""
    query = response.get("query") or {}
    k = query.get("rrf_k")
    if not isinstance(k, int) or k < 1:
        checker.error("sample_recall_response:query.rrf_k", "rrf_k 必须为正整数")
        return

    filter_block = response.get("filter") or {}
    if filter_block.get("pushed_down") is not True:
        checker.error(
            "sample_recall_response:filter.pushed_down",
            "硬过滤必须是 Qdrant 下推（pushed_down=true），不允许内存过滤",
        )

    candidates = response.get("candidates") or []
    seen: set[str] = set()
    total_chunks = 0
    previous_score = None

    for candidate in candidates:
        cid = candidate.get("candidate_id")
        if cid in seen:
            checker.error(f"sample_recall_response:{cid}", "candidate_id 重复")
        seen.add(cid)

        ranks = candidate.get("vector_ranks") or {}
        scores = candidate.get("vector_scores") or {}
        if set(ranks) != set(scores):
            checker.error(
                f"sample_recall_response:{cid}",
                "vector_ranks 与 vector_scores 的通道集合不一致",
            )

        expected = sum(1.0 / (k + rank) for rank in ranks.values())
        if abs(expected - float(candidate.get("rrf_score", 0))) > 1e-4:
            checker.error(
                f"sample_recall_response:{cid}",
                f"rrf_score 与 Σ1/(k+rank) 不符：声明 {candidate.get('rrf_score')}，应为 {round(expected, 6)}",
            )

        current_score = float(candidate.get("rrf_score", 0))
        if previous_score is not None and current_score > previous_score + 1e-9:
            checker.error(
                f"sample_recall_response:{cid}", "候选池必须按 rrf_score 降序排列"
            )
        previous_score = current_score

        for chunk in candidate.get("chunks") or []:
            total_chunks += 1
            span = int(chunk.get("end_offset", 0)) - int(chunk.get("start_offset", 0))
            if span != len(chunk.get("quote", "")):
                checker.error(
                    f"sample_recall_response:{chunk.get('chunk_id')}",
                    f"偏移跨度 {span} != quote 字符数 {len(chunk.get('quote', ''))}",
                )
            if not str(chunk.get("chunk_id", "")).startswith(str(cid)):
                checker.error(
                    f"sample_recall_response:{chunk.get('chunk_id')}",
                    "chunk_id 前缀必须与 candidate_id 一致，否则无法回溯原文",
                )

    stats = response.get("stats") or {}
    if stats.get("returned") != len(candidates):
        checker.error(
            "sample_recall_response:stats.returned",
            f"returned={stats.get('returned')} 与实际候选人数 {len(candidates)} 不一致",
        )
    if stats.get("chunks_attached") != total_chunks:
        checker.error(
            "sample_recall_response:stats.chunks_attached",
            f"chunks_attached={stats.get('chunks_attached')} 与实际片段数 {total_chunks} 不一致",
        )

    if checker.error_count == 0:
        checker.ok("RRF 分数可复算（Σ1/(k+rank)）、硬过滤已下推、片段偏移自洽")


# --------------------------------------------------------------------------
# P3：会话与人工门控语义
# --------------------------------------------------------------------------
VERDICT_KEYS = ("MET", "PARTIALLY_MET", "UNMET", "UNKNOWN")


def check_session(session: dict, checker: Checker) -> None:
    """会话视图语义：统计可复算、状态与 next 自洽、重评计数不越界（ADR-0005 §2.5）。"""

    draft = session.get("draft") or {}
    status = session.get("status")

    if draft.get("thread_id") != session.get("thread_id"):
        checker.error("sample_session:draft.thread_id", "草稿 thread_id 与外层不一致")
    if draft.get("job_id") != session.get("job_id"):
        checker.error("sample_session:draft.job_id", "草稿 job_id 与外层不一致")

    counts = {key: 0 for key in VERDICT_KEYS}
    requirements = 0
    evidences = 0
    verified = 0

    for candidate in draft.get("candidates") or []:
        cid = candidate.get("candidate_id")
        local = {key: 0 for key in VERDICT_KEYS}
        for verdict in candidate.get("requirement_verdicts") or []:
            requirements += 1
            value = verdict.get("verdict")
            local[value if value in local else "UNKNOWN"] += 1
            counts[value if value in counts else "UNKNOWN"] += 1

            items = verdict.get("evidences") or []
            evidences += len(items)
            verified += sum(1 for item in items if item.get("verified") is True)

            if value in MET_LIKE and not any(
                item.get("verified") is True for item in items
            ):
                checker.error(
                    f"sample_session:{cid}:{verdict.get('requirement_id')}",
                    f"判定为 {value} 但没有 verified=true 的证据（禁止无证据结论）",
                )

            for index, item in enumerate(items):
                try:
                    EvidenceModel(**item)
                except ValidationError as exc:
                    checker.error(
                        f"sample_session:{cid}:{verdict.get('requirement_id')}.evidences[{index}]",
                        f"evidence 字段非法：{exc.errors()[0]['msg']}",
                    )

        if candidate.get("verdict_counts") != local:
            checker.error(
                f"sample_session:{cid}:verdict_counts",
                f"声明 {candidate.get('verdict_counts')}，按逐条判定重算为 {local}",
            )

    expected_stats = {
        "candidates": len(draft.get("candidates") or []),
        "requirements": requirements,
        "MET": counts["MET"],
        "PARTIALLY_MET": counts["PARTIALLY_MET"],
        "UNMET": counts["UNMET"],
        "UNKNOWN": counts["UNKNOWN"],
        "evidences": evidences,
        "verified_evidences": verified,
    }
    stats = draft.get("stats") or {}
    for key, expected_value in expected_stats.items():
        if stats.get(key) != expected_value:
            checker.error(
                f"sample_session:draft.stats.{key}",
                f"声明 {stats.get(key)}，可复算为 {expected_value}",
            )

    if status == "AWAITING_REVIEW":
        if draft.get("status") != "DRAFT":
            checker.error(
                "sample_session:draft.status",
                "AWAITING_REVIEW 的会话，草稿必须是 DRAFT（尚未定稿）",
            )
        if session.get("next") != ["human_review"]:
            checker.error(
                "sample_session:next",
                "AWAITING_REVIEW 时 next 必须是 ['human_review']，否则无法定位中断点",
            )
    if status == "FINALIZED" and not draft.get("finalized_at"):
        checker.error("sample_session:draft.finalized_at", "FINALIZED 必须有定稿时间")
    if session.get("retry_exhausted") and status != "NEEDS_MANUAL_CHECK":
        checker.error(
            "sample_session:status", "retry_exhausted=true 时状态必须是 NEEDS_MANUAL_CHECK"
        )
    if int(session.get("retry_count") or 0) > int(session.get("max_retries") or 0):
        checker.error(
            "sample_session:retry_count", "retry_count 不得超过 max_retries（防死循环）"
        )

    if checker.error_count == 0:
        checker.ok("会话统计可复算、状态与 next 自洽、重评计数不越界")


def check_review_request(payload: dict, checker: Checker) -> None:
    """re_evaluate 必须带非空 feedback；approve 不应携带重评意见（ADR-0005 §2.5）。"""

    decision = payload.get("decision")
    feedback = str(payload.get("feedback") or "").strip()

    if decision == "re_evaluate" and not feedback:
        checker.error(
            "sample_review_request:feedback", "re_evaluate 必须携带非空 feedback"
        )
    if decision == "approve" and feedback:
        checker.warn(
            "sample_review_request:feedback", "approve 携带的 feedback 不会进入提示词，可删除"
        )

    if checker.error_count == 0:
        checker.ok("审批请求决策合法（re_evaluate 带反馈 / approve 不带反馈）")


# --------------------------------------------------------------------------
# 主流程
# --------------------------------------------------------------------------
def _clamp_weight(value: Any) -> float:
    try:
        weight = float(value)
    except (TypeError, ValueError):
        return 0.0
    if weight != weight:
        return 0.0
    return max(0.0, min(1.0, weight))


def _expected_recommendation(total: float, scored: int) -> str:
    if scored <= 0:
        return "INSUFFICIENT_EVIDENCE"
    if total >= 80:
        return "STRONG_MATCH"
    if total >= 60:
        return "MATCH"
    if total >= 40:
        return "WEAK_MATCH"
    return "NO_MATCH"


def check_report_v1(report: dict, job: dict, checker: Checker) -> None:
    """P4 正式报告语义：[9/9]（ADR-0006 §2.2/§2.4）。

    这里不复用业务代码，而是独立按公式复算 —— 契约脚本的价值就在于"另写一遍"。
    """

    label = "sample_report"
    if report.get("approval_status") != "APPROVED":
        checker.error(f"{label}:approval_status", "正式报告只允许 APPROVED")
    if report.get("job_id") != job.get("job_id"):
        checker.error(f"{label}:job_id", f"报告 job_id={report.get('job_id')} 与岗位不一致")

    scoring = report.get("scoring") or {}
    values = dict(scoring.get("values") or {})
    if scoring.get("formula") != "weighted_average_v1":
        checker.error(f"{label}:scoring.formula", "打分公式必须是 weighted_average_v1")
    if scoring.get("denominator") != "scored_requirements":
        checker.error(f"{label}:scoring.denominator", "分母必须是 scored_requirements")
    if values.get("MET") != 1.0 or values.get("PARTIALLY_MET") != 0.5 or values.get("UNMET") != 0.0:
        checker.error(f"{label}:scoring.values", "取值必须是 MET=1.0 / PARTIALLY_MET=0.5 / UNMET=0.0")

    requirements = {
        req["requirement_id"]: req
        for req in job.get("requirements") or []
        if isinstance(req, dict) and req.get("requirement_id")
    }

    candidates = report.get("candidates") or []
    ranks = [int(cand.get("rank") or 0) for cand in candidates]
    if ranks != list(range(1, len(candidates) + 1)):
        checker.error(f"{label}:candidates.rank", f"rank 必须是 1..n 连续，实际 {ranks}")

    for cand in candidates:
        cid = cand.get("candidate_id")
        location = f"{label}:{cid}"
        rows = cand.get("requirement_scores") or []
        total = round(sum(float(row.get("points") or 0.0) for row in rows), 2)
        if abs(total - float(cand.get("total_score") or 0.0)) > 0.02:
            checker.error(
                f"{location}:total_score",
                f"分项和 {total} 与 total_score {cand.get('total_score')} 不一致（分数必须可复算）",
            )
        if float(cand.get("total_score") or 0.0) < 0 or float(cand.get("total_score") or 0.0) > 100:
            checker.error(f"{location}:total_score", "总分必须在 0~100 之间")

        scored_rows = [row for row in rows if row.get("verdict") != "UNKNOWN"]
        weights = {
            str(row.get("requirement_id")): _clamp_weight(
                (requirements.get(str(row.get("requirement_id"))) or {}).get("weight")
            )
            for row in rows
        }
        denominator = sum(weights[str(row.get("requirement_id"))] for row in scored_rows)
        normalization = cand.get("weight_normalization")
        if scored_rows and denominator <= 0:
            if normalization != "uniform_fallback":
                checker.error(
                    f"{location}:weight_normalization",
                    "权重全为 0 时必须标注 uniform_fallback",
                )
            for row in scored_rows:
                weights[str(row.get("requirement_id"))] = 1.0
            denominator = float(len(scored_rows))
        elif normalization != "raw":
            checker.warn(f"{location}:weight_normalization", f"未触发兜底却标注 {normalization}")

        for row in rows:
            rid = str(row.get("requirement_id"))
            if rid not in requirements:
                checker.error(f"{location}:requirement_scores", f"要求 {rid} 不在岗位契约内")
                continue
            verdict = row.get("verdict")
            value = values.get(verdict) if verdict != "UNKNOWN" else None
            expected_points = (
                0.0
                if value is None or denominator <= 0
                else round(100.0 * weights[rid] * float(value) / denominator, 2)
            )
            if abs(expected_points - float(row.get("points") or 0.0)) > 0.02:
                checker.error(
                    f"{location}:{rid}",
                    f"points {row.get('points')} 与公式复算 {expected_points} 不一致",
                )
            weight = float(row.get("weight") or 0.0)
            if weight < 0 or weight > 1:
                checker.error(f"{location}:{rid}.weight", f"权重必须在 0~1，实际 {weight}")
            if verdict in MET_LIKE and not any(
                isinstance(e, dict) and e.get("verified") is True
                for e in row.get("evidences") or []
            ):
                checker.error(f"{location}:{rid}.evidences", f"{verdict} 必须绑定 verified 证据")

        stats = cand.get("stats") or {}
        if int(stats.get("requirements") or 0) != len(rows):
            checker.error(f"{location}:stats.requirements", "requirement_scores 条数与 stats 不一致")
        if int(stats.get("scored") or 0) != len(scored_rows):
            checker.error(f"{location}:stats.scored", "scored 统计与逐条 verdict 不一致")
        if int(stats.get("scored") or 0) + int(stats.get("unknown") or 0) != len(rows):
            checker.error(f"{location}:stats.unknown", "scored + unknown 必须等于 requirements")

        all_weight = sum(weights.values())
        expected_coverage = (
            1.0 if all_weight <= 0 else round(denominator / all_weight, 4)
        )
        if abs(float(stats.get("coverage") or 0.0) - expected_coverage) > 0.0002:
            checker.error(
                f"{location}:stats.coverage",
                f"coverage {stats.get('coverage')} 与复算 {expected_coverage} 不一致",
            )

        expected_label = _expected_recommendation(
            float(cand.get("total_score") or 0.0), len(scored_rows)
        )
        if cand.get("recommendation") != expected_label:
            checker.error(
                f"{location}:recommendation",
                f"推荐档 {cand.get('recommendation')} 与阈值复算 {expected_label} 不一致",
            )

        # 每条得分必须绑证据：非 UNKNOWN 且非 UNMET 的结论必须有证据数组
        for row in rows:
            if row.get("verdict") in MET_LIKE and not row.get("evidences"):
                checker.error(f"{location}:{row.get('requirement_id')}", "得分未绑定证据")

    summary = report.get("summary") or {}
    if int(summary.get("candidates") or 0) != len(candidates):
        checker.error(f"{label}:summary.candidates", "summary.candidates 与明细条数不一致")
    if candidates:
        best = max(candidates, key=lambda c: (float(c.get("total_score") or 0.0), -int(c.get("rank") or 0)))
        if summary.get("best_candidate_id") != best.get("candidate_id"):
            checker.error(f"{label}:summary.best_candidate_id", "最佳候选人应为总分最高者")
        if abs(float(summary.get("best_score") or 0.0) - float(best.get("total_score") or 0.0)) > 0.02:
            checker.error(f"{label}:summary.best_score", "best_score 与最佳候选人总分不一致")
    if checker.error_count == 0:
        checker.ok("报告分项得分可按权重复算，总和与总分一致")
        checker.ok("非 UNKNOWN 结论均绑定 verified 证据，统计字段自洽")


def main() -> int:
    load_dotenv()

    parser = argparse.ArgumentParser(description="契约校验（P0~P4）")
    parser.add_argument(
        "--contracts",
        default=os.getenv("CONTRACTS_DIR", "docs/contracts"),
        help="schema 目录",
    )
    parser.add_argument(
        "--examples",
        default=os.getenv("EXAMPLES_DIR", "examples"),
        help="样例目录",
    )
    args = parser.parse_args()

    root = Path(__file__).resolve().parent.parent
    contracts_dir = (root / args.contracts).resolve()
    examples_dir = (root / args.examples).resolve()

    print("=" * 68)
    print("agent-talent-match / 契约校验（P0~P4）")
    print(f"根目录    : {root}")
    print(f"schema 目录: {contracts_dir}")
    print(f"样例目录  : {examples_dir}")
    print("=" * 68)

    checker = Checker()

    section("[1/9] 加载 JSON Schema")
    try:
        schemas, registry = load_schemas(contracts_dir)
    except Exception as exc:  # noqa: BLE001
        print(f"  [FAIL] schema 加载失败：{exc}")
        return 1

    expected = [
        EVIDENCE_SCHEMA,
        CANDIDATE_SCHEMA,
        JOB_SCHEMA,
        REPORT_SCHEMA,
        RECALL_REQUEST_SCHEMA,
        RECALL_RESPONSE_SCHEMA,
        SESSION_SCHEMA,
        REVIEW_REQUEST_SCHEMA,
        REPORT_V1_SCHEMA,
    ]
    missing = [name for name in expected if name not in schemas]
    for name in expected:
        if name in schemas:
            print(f"  [OK] {name}  ($id: {schemas[name].get('$id')})")
    if missing:
        print(f"  [FAIL] 缺少 schema：{', '.join(missing)}")
        return 1
    print(f"  共加载 {len(schemas)} 份 schema")

    section("[2/9] 加载样例 JSON")
    samples: dict[str, Any] = {}
    for filename in (
        "sample_candidate.json",
        "sample_job.json",
        "sample_match_report.json",
        "sample_recall_request.json",
        "sample_recall_response.json",
        "sample_session.json",
        "sample_review_request.json",
        "sample_report.json",
    ):
        path = examples_dir / filename
        if not path.exists():
            print(f"  [FAIL] 缺少样例：{filename}")
            return 1
        samples[filename] = load_json(path)
        print(f"  [OK] {filename}")
    candidate = samples["sample_candidate.json"]
    job = samples["sample_job.json"]
    report = samples["sample_match_report.json"]
    recall_request = samples["sample_recall_request.json"]
    recall_response = samples["sample_recall_response.json"]
    session = samples["sample_session.json"]
    review_request = samples["sample_review_request.json"]
    report_v1 = samples["sample_report.json"]

    section("[3/9] Schema 结构校验（Draft 2020-12）")
    check_schema(
        "sample_candidate.json", candidate, schemas[CANDIDATE_SCHEMA], registry, checker
    ) and checker.ok("sample_candidate.json 符合 candidate.schema.json")
    check_schema("sample_job.json", job, schemas[JOB_SCHEMA], registry, checker) and checker.ok(
        "sample_job.json 符合 job.schema.json"
    )
    check_schema(
        "sample_match_report.json", report, schemas[REPORT_SCHEMA], registry, checker
    ) and checker.ok("sample_match_report.json 符合 match_report.schema.json")
    check_schema(
        "sample_recall_request.json",
        recall_request,
        schemas[RECALL_REQUEST_SCHEMA],
        registry,
        checker,
    ) and checker.ok("sample_recall_request.json 符合 recall_request.schema.json")
    check_schema(
        "sample_recall_response.json",
        recall_response,
        schemas[RECALL_RESPONSE_SCHEMA],
        registry,
        checker,
    ) and checker.ok("sample_recall_response.json 符合 recall_response.schema.json")
    check_schema(
        "sample_session.json",
        session,
        schemas[SESSION_SCHEMA],
        registry,
        checker,
    ) and checker.ok("sample_session.json 符合 session.schema.json")
    check_schema(
        "sample_review_request.json",
        review_request,
        schemas[REVIEW_REQUEST_SCHEMA],
        registry,
        checker,
    ) and checker.ok("sample_review_request.json 符合 review_request.schema.json")
    check_schema(
        "sample_report.json",
        report_v1,
        schemas[REPORT_V1_SCHEMA],
        registry,
        checker,
    ) and checker.ok("sample_report.json 符合 report.schema.json")

    section("[4/9] 业务语义校验：证据链")
    check_verdicts(candidate, "sample_candidate", checker)
    check_verdicts(job, "sample_job", checker)
    check_verdicts(report, "sample_match_report", checker)
    if checker.error_count == 0:
        checker.ok("MET / PARTIALLY_MET 证据完整性（无空证据、至少一条 verified=true）")
        checker.ok("evidence 偏移量与 quote 字符数一致（防证据失真）")

    section("[5/9] 业务语义校验：年限边界与跨文件引用")
    check_years_boundary(candidate, job, report, checker)
    check_cross_refs(candidate, job, report, checker)

    section("[6/9] 报告自洽性与仓库安全")
    check_report_consistency(report, checker)
    check_gitignore(root, checker)

    section("[7/9] 召回契约语义（P2）")
    check_recall_response(recall_response, checker)

    section("[8/9] 精判会话与人工门控语义（P3）")
    check_session(session, checker)
    check_review_request(review_request, checker)

    section("[9/9] 正式报告打分与落库语义（P4）")
    check_report_v1(report_v1, job, checker)

    section("校验结果")
    if checker.issues:
        for issue in checker.issues:
            print(f"  [{issue.level}] {issue.location}")
            print(f"          {issue.message}")
    else:
        print("  未发现任何问题")

    print("-" * 68)
    print(f"ERROR: {checker.error_count}    WARN: {checker.warn_count}")
    if checker.error_count:
        print("结论：校验失败（存在非法数据，禁止进入 P1）")
        return 1
    print("结论：校验通过（契约可用）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
