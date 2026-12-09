"""简历解析规范化：真实 LLM 输出与契约之间的兜底（P1 硬化）。"""

from __future__ import annotations

from app.ingest.parser import city_from_filename, normalize_candidate, parse_candidate


def _payload(**claim: object) -> dict:
    base = {
        "basic": {
            "name": "张伟",
            "target_title": "后端工程师",
            "city": "杭州",
            "years_experience": 6,
            "education": [
                {
                    "degree": "BACHELOR",
                    "school": "浙江工业大学",
                    "major": "计算机科学与技术",
                    "start_year": 2015,
                    "end_year": 2019,
                }
            ],
        },
        "skills": [{"name": "Python", "level": "ADVANCED"}],
        "experiences": [],
        "projects": [],
        "claims": [claim],
        "meta": {"language": "zh"},
    }
    return base


def _normalize(payload: dict) -> dict:
    return normalize_candidate(payload, doc_id="cand-abc1234567", source_file="resume.pdf")


def test_string_evidences_are_dropped_and_status_downgraded() -> None:
    payload = _payload(
        claim_id="claim-001",
        field="experience",
        statement="6 年后端开发经验",
        status="MET",
        evidences=["个人简介：6 年后端开发经验"],
    )

    claim = _normalize(payload)["claims"][0]

    assert claim["evidences"] == []
    assert claim["status"] == "UNKNOWN"
    assert "ADR-0002" in claim["note"]


def test_object_evidences_are_kept() -> None:
    evidence = {
        "chunk_id": "cand-abc1234567-c0",
        "doc_id": "cand-abc1234567",
        "source_type": "resume",
        "quote": "6 年后端开发经验",
        "start_offset": 0,
        "end_offset": 10,
        "verified": False,
    }
    payload = _payload(
        claim_id="claim-001",
        field="experience",
        statement="6 年后端开发经验",
        status="MET",
        evidences=[evidence],
    )

    claim = _normalize(payload)["claims"][0]

    assert claim["evidences"] == [evidence]
    assert claim["status"] == "MET"


def test_unmet_claim_keeps_status_when_evidences_are_strings() -> None:
    payload = _payload(
        claim_id="claim-002",
        field="skill",
        statement="没有 Rust 经验",
        status="UNMET",
        evidences=["未提及 Rust"],
    )

    claim = _normalize(payload)["claims"][0]

    assert claim["evidences"] == []
    assert claim["status"] == "UNMET"


def test_all_claims_invalid_falls_back_to_default_claim() -> None:
    payload = _payload()
    payload["claims"] = ["oops"]

    claims = _normalize(payload)["claims"]

    assert len(claims) == 1
    assert claims[0]["claim_id"] == "claim-none"
    assert claims[0]["status"] == "UNKNOWN"


# ---------- P10.1：真实简历缺城市时的兜底 ----------
class _StubLLM:
    """只吐固定 payload 的假 LLM，用来测 parse_candidate 的兜底，不联网。"""

    def __init__(self, payload: dict) -> None:
        self._payload = payload

    def complete_json(self, system_prompt: str, user_prompt: str) -> dict:  # noqa: ARG002
        return self._payload


def test_city_from_filename_reads_platform_bracket() -> None:
    assert city_from_filename("【采购工程师_合肥 8-11K】储女士 3年.pdf") == "合肥"
    assert city_from_filename("【FAE 产品应用工程师_合肥 150-160元_天】刘仁洋 27年应届生.pdf") == "合肥"
    assert city_from_filename("张三-简历.pdf") == ""


def test_parse_candidate_fills_city_from_filename_when_llm_omits_it() -> None:
    payload = _payload(claim_id="claim-001", field="skill", statement="熟悉 Python", status="UNKNOWN")
    payload["basic"]["city"] = ""

    candidate = parse_candidate(
        "简历正文（这份正文里没写城市）",
        doc_id="cand-abc1234567",
        source_file="【采购工程师_合肥 8-11K】储女士 3年.pdf",
        llm=_StubLLM(payload),
    )

    assert candidate["basic"]["city"] == "合肥"


def test_parse_candidate_uses_placeholder_when_city_is_unknown() -> None:
    payload = _payload(claim_id="claim-002", field="skill", statement="熟悉 Python", status="UNKNOWN")
    payload["basic"]["city"] = ""

    candidate = parse_candidate(
        "简历正文",
        doc_id="cand-abc1234567",
        source_file="张三-简历.pdf",
        llm=_StubLLM(payload),
    )

    assert candidate["basic"]["city"] == "未填写"
    # 契约仍然通过：city 非空
    assert candidate["basic"]["name"] == "张伟"


# ---------- P10.2：真实简历里 LLM 的脏字段，压回契约 ----------
def test_education_year_zero_and_degree_alias_are_normalized() -> None:
    payload = _payload(claim_id="claim-001", field="education", statement="本科", status="UNKNOWN")
    payload["basic"]["education"] = [
        {"degree": "本科", "school": "合肥工业大学", "major": "", "start_year": 2018, "end_year": 0}
    ]

    education = _normalize(payload)["basic"]["education"][0]

    assert education["degree"] == "BACHELOR"
    assert education["major"] == "未填写"
    assert education["start_year"] == 2018
    assert "end_year" not in education


def test_empty_education_list_gets_placeholder_item() -> None:
    payload = _payload(claim_id="claim-001", field="other", statement="无学历信息", status="UNKNOWN")
    payload["basic"]["education"] = []

    education = _normalize(payload)["basic"]["education"]

    assert education == [{"degree": "OTHER", "school": "未填写", "major": "未填写"}]


def test_experience_month_normalized_and_missing_end_becomes_current() -> None:
    payload = _payload(claim_id="claim-001", field="experience", statement="在合肥做采购", status="UNKNOWN")
    payload["experiences"] = [
        {"company": "", "title": "", "start": "2020年3月", "end": "", "is_current": False},
        {"company": "某厂", "title": "采购", "start": "不知道", "is_current": True},
    ]

    experiences = _normalize(payload)["experiences"]

    # 起始月无法解析的那条被丢弃，只留下时间线可用的
    assert len(experiences) == 1
    assert experiences[0]["start"] == "2020-03"
    assert experiences[0]["end"] is None
    assert experiences[0]["is_current"] is True
    assert experiences[0]["company"] == "未填写公司"
    assert experiences[0]["title"] == "未填写职位"


def test_project_role_and_id_are_filled() -> None:
    payload = _payload(claim_id="claim-001", field="project", statement="做过项目", status="UNKNOWN")
    payload["projects"] = [
        {"project_id": "1", "name": "选课系统", "role": "", "tech_stack": ["Python", ""]},
    ]

    project = _normalize(payload)["projects"][0]

    assert project["project_id"] == "proj-auto1"
    assert project["role"] == "参与"
    assert project["tech_stack"] == ["Python"]


def test_overlong_skill_name_is_truncated_and_blank_dropped() -> None:
    payload = _payload(claim_id="claim-001", field="skill", statement="会 MCU 外设", status="UNKNOWN")
    payload["skills"] = [{"name": "MCU 外设驱动" + "×" * 80, "level": "ADVANCED"}, {"name": "  "}]

    skills = _normalize(payload)["skills"]

    assert len(skills) == 1
    assert len(skills[0]["name"]) == 48


def test_parse_candidate_fills_target_title_from_filename() -> None:
    payload = _payload(claim_id="claim-001", field="skill", statement="熟悉 Python", status="UNKNOWN")
    payload["basic"]["target_title"] = ""

    candidate = parse_candidate(
        "简历正文",
        doc_id="cand-abc1234567",
        source_file="【采购工程师_合肥 8-11K】储女士 3年.pdf",
        llm=_StubLLM(payload),
    )

    assert candidate["basic"]["target_title"] == "采购工程师"
