"""P4 评测指标单测：Recall@k / Precision@k / F1 的算法与边界（不触网络）。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from app.evaluation.metrics import evaluate_records, f1_score, precision_at_k, recall_at_k

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "eval" / "golden_set.sample.json"


def test_recall_and_precision_basic() -> None:
    predicted = ["cand-1", "cand-9", "cand-2"]
    expected = ["cand-1", "cand-2"]

    assert recall_at_k(predicted, expected, 10) == 1.0
    assert precision_at_k(predicted, expected, 10) == pytest.approx(2 / 3)


def test_k_truncates_predictions() -> None:
    predicted = ["cand-9", "cand-8", "cand-7", "cand-1"]
    expected = ["cand-1"]

    assert recall_at_k(predicted, expected, 3) == 0.0
    assert recall_at_k(predicted, expected, 4) == 1.0
    assert precision_at_k(predicted, expected, 4) == 0.25


def test_empty_inputs_are_zero_not_crash() -> None:
    assert recall_at_k([], ["cand-1"], 5) == 0.0
    assert precision_at_k([], ["cand-1"], 5) == 0.0
    assert recall_at_k(["cand-1"], [], 5) == 0.0
    assert precision_at_k(["cand-1"], [], 5) == 0.0


def test_duplicates_are_collapsed() -> None:
    assert precision_at_k(["cand-1", "cand-1"], ["cand-1"], 5) == 1.0
    assert recall_at_k(["cand-1", "cand-1"], ["cand-1", "cand-2"], 5) == 0.5


def test_f1_handles_zero_denominator() -> None:
    assert f1_score(0.0, 0.0) == 0.0
    assert f1_score(0.5, 0.5) == 0.5
    assert f1_score(1.0, 0.5) == pytest.approx(2 * 1.0 * 0.5 / 1.5)


def test_evaluate_records_macro_and_micro() -> None:
    records = [
        {"query_id": "q1", "expected_candidates": ["a", "b"], "predicted_candidates": ["a", "x", "b"]},
        {"query_id": "q2", "expected_candidates": ["c", "d"], "predicted_candidates": ["c", "y"]},
    ]

    result = evaluate_records(records, k=10)

    assert result["queries"] == 2
    assert [row["recall"] for row in result["per_query"]] == [1.0, 0.5]
    assert result["micro"]["tp"] == 3
    assert result["micro"]["fp"] == 2
    assert result["micro"]["fn"] == 1
    assert result["micro"]["recall"] == pytest.approx(0.75)
    assert result["micro"]["precision"] == pytest.approx(0.6)
    assert result["macro"]["recall"] == 0.75
    # macro 用的是逐 query 已四舍五入到 4 位的值：(0.6667 + 0.5) / 2
    assert result["macro"]["precision"] == 0.5834


def test_sample_golden_set_metrics_are_stable() -> None:
    dataset = json.loads(SAMPLE.read_text(encoding="utf-8"))

    result = evaluate_records(dataset["records"], k=dataset["k"])

    assert result["queries"] == 4
    assert result["macro"]["recall"] == 0.625
    assert result["macro"]["precision"] == 0.3542
    assert result["macro"]["f1"] == 0.425
    assert (result["micro"]["tp"], result["micro"]["fp"], result["micro"]["fn"]) == (4, 5, 2)


def test_script_writes_json_report(tmp_path: Path) -> None:
    completed = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "run_evaluation.py"),
            "--dataset",
            str(SAMPLE),
            "--out",
            str(tmp_path),
            "--k",
            "10",
        ],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=120,
    )

    assert completed.returncode == 0, completed.stderr
    files = list(tmp_path.glob("eval_*.json"))
    assert len(files) == 1
    payload = json.loads(files[0].read_text(encoding="utf-8"))
    assert payload["mode"] == "offline"
    assert payload["metrics"]["queries"] == 4
    assert payload["metrics"]["micro"]["f1"] == pytest.approx(0.5333)


def test_script_live_requires_switch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("RUN_EVALUATION", raising=False)

    completed = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "run_evaluation.py"),
            "--live",
            "--dataset",
            str(SAMPLE),
            "--out",
            str(tmp_path),
        ],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=120,
        env={k: v for k, v in os.environ.items() if k != "RUN_EVALUATION"},
    )

    assert completed.returncode != 0
    assert "RUN_EVALUATION" in (completed.stdout + completed.stderr)
