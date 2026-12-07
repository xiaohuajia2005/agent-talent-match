"""P5 展示层纯函数单测：验收「页面能正确展示分数 / 证据」。"""

from __future__ import annotations

import json

from app.web import display


def test_verdict_and_recommendation_labels() -> None:
    assert display.verdict_label("MET").endswith("满足")
    assert "部分" in display.verdict_label("PARTIALLY_MET")
    assert "STRONG_MATCH" in display.recommendation_label("STRONG_MATCH")
    assert display.recommendation_label("UNKNOWN_CODE") == "UNKNOWN_CODE"


def test_score_band_matches_live_metrics_thresholds() -> None:
    assert display.score_band(100.0) == "MATCH"
    assert display.score_band(85) == "MATCH"
    assert display.score_band(84.99) == "PARTIAL"
    assert display.score_band(60) == "PARTIAL"
    assert display.score_band(59.99) == "LOW"
    assert display.score_band(None) == "UNKNOWN"


def test_recall_rows_and_filter_line() -> None:
    payload = {
        "filter": {
            "cities": ["杭州", "上海"],
            "min_years": 3,
            "degrees": ["BACHELOR"],
            "must_have_skills": ["Python"],
            "pushed_down": True,
        },
        "candidates": [
            {
                "rank": 1,
                "candidate_id": "cand-abc",
                "rrf_score": 0.0656,
                "vectors_matched": 4,
                "vector_scores": {"skill_vec": 0.639},
                "payload": {
                    "city": "杭州",
                    "years_experience": 6,
                    "education_degrees": ["BACHELOR"],
                    "skill_names": ["Python", "Qdrant", "FastAPI", "Redis", "Kafka"],
                },
            }
        ],
    }

    rows = display.recall_rows(payload)

    assert rows[0]["候选人"] == "cand-abc"
    assert rows[0]["技能（前 4）"].count("、") == 3
    assert "Qdrant Filter" in display.recall_filter_line(payload)


def test_draft_and_verdict_rows_carry_evidence_counts() -> None:
    draft = {
        "candidates": [
            {
                "candidate_id": "cand-abc",
                "needs_manual_check": False,
                "summary": "满足大部分要求",
                "verdict_counts": {"MET": 3, "PARTIALLY_MET": 1, "UNMET": 0, "UNKNOWN": 1},
                "requirement_verdicts": [
                    {
                        "requirement_id": "req-001",
                        "verdict": "MET",
                        "rationale": "6 年后端经验",
                        "evidences": [
                            {"chunk_id": "cand-abc-c0", "quote": "6 年后端开发经验", "start_offset": 61, "end_offset": 70, "verified": True}
                        ],
                    }
                ],
            }
        ]
    }

    rows = display.draft_candidate_rows(draft)
    verdict_rows = display.verdict_rows(draft["candidates"][0], {"req-001": "3 年以上 Python 经验"})
    evidence_rows = display.evidence_rows(draft["candidates"][0]["requirement_verdicts"][0])

    assert rows[0]["满足"] == 3
    assert verdict_rows[0]["要求原文"].startswith("3 年以上")
    assert verdict_rows[0]["已验证"] == 1
    assert evidence_rows[0]["已回查"] == "✅"


def test_report_rows_render_scores_and_requirements() -> None:
    report = {
        "report_id": "rep-abc12345",
        "job_id": "job-x",
        "thread_id": "thread-1",
        "approval_status": "APPROVED",
        "approved_at": "2026-12-05T08:51:43+00:00",
        "summary": {
            "candidates": 1,
            "best_candidate_id": "cand-abc",
            "best_score": 100.0,
            "average_score": 79.41,
            "recommendation": "STRONG_MATCH",
        },
        "candidates": [
            {
                "rank": 1,
                "candidate_id": "cand-abc",
                "total_score": 100.0,
                "recommendation": "STRONG_MATCH",
                "needs_manual_check": False,
                "risk_flags": [],
                "stats": {"coverage": 1.0, "evidences": 8, "verified_evidences": 8},
                "requirement_scores": [
                    {
                        "requirement_id": "req-001",
                        "requirement_text": "3 年以上 Python 经验",
                        "type": "MUST_HAVE",
                        "weight": 0.35,
                        "verdict": "MET",
                        "points": 35.0,
                        "evidences": [{"chunk_id": "cand-abc-c0", "verified": True}],
                    }
                ],
            }
        ],
    }

    head = display.report_header(report)
    cand_rows = display.report_candidate_rows(report)
    req_rows = display.report_requirement_rows(report["candidates"][0])

    assert head["best_score"] == "100.00"
    assert head["recommendation"].startswith("🟢")
    assert cand_rows[0]["证据"] == "8/8"
    assert req_rows[0]["类型"] == "必备"
    assert req_rows[0]["判定"].startswith("✅")


def test_load_eval_artifacts_filters_and_sorts(tmp_path) -> None:
    (tmp_path / "eval_20260101T000000Z.json").write_text(
        json.dumps({"mode": "live", "k": 10, "metrics": {"macro": {"recall": 1.0}}}), encoding="utf-8"
    )
    (tmp_path / "live_metrics_20260101T000001Z.json").write_text(
        json.dumps({"reports": 1, "unknown_ratio": 0.1}), encoding="utf-8"
    )
    (tmp_path / "other.json").write_text("{}", encoding="utf-8")
    (tmp_path / "broken.json").write_text("{not json", encoding="utf-8")

    items = display.load_eval_artifacts(tmp_path)

    names = [i["name"] for i in items]
    assert "other.json" not in names
    assert all(name.startswith(("eval_", "live_metrics_")) for name in names)
    kinds = {i["kind"] for i in items}
    assert kinds == {"eval", "metrics"}


def test_eval_and_metrics_tables() -> None:
    eval_payload = {
        "mode": "live",
        "k": 10,
        "metrics": {
            "macro": {"recall": 1.0, "precision": 0.5, "f1": 0.6667},
            "micro": {"recall": 1.0, "precision": 0.5, "f1": 0.6667},
            "per_query": [
                {
                    "query_id": "q-1",
                    "job_id": "job-x",
                    "expected": ["cand-a"],
                    "predicted_top_k": ["cand-a", "cand-b"],
                    "tp": 1,
                    "fp": 1,
                    "fn": 0,
                    "recall": 1.0,
                    "precision": 0.5,
                    "f1": 0.6667,
                }
            ],
        },
    }
    metric_rows = display.eval_metric_rows(eval_payload)
    per_query = display.eval_per_query_rows(eval_payload)

    assert metric_rows[0]["口径"].startswith("macro")
    assert per_query[0]["命中"] == 1

    snapshot = {
        "reports": 1,
        "candidates": 2,
        "score": {"avg": 79.41, "max": 100.0, "min": 58.83},
        "unknown_ratio": 0.1,
        "degraded_ratio": 0.0,
        "evidence_hit_rate": 1.0,
        "needs_manual_check_ratio": 0.0,
        "counts": {"requirements": 10, "unknown": 1, "evidences": 13, "verified_evidences": 13},
    }
    rows = display.metrics_snapshot_rows(snapshot)
    values = {r["指标"]: r["值"] for r in rows}

    assert values["证据命中率"] == "100%"
    assert values["报告数 / 候选数"] == "1 / 2"
