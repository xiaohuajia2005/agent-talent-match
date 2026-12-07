# -*- coding: utf-8 -*-
"""run_evaluation.py 的 live 前置检查与全零守卫（P7 缺陷修复）。"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _load_script_module(name: str):
    path = ROOT / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"script_{name}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def runner(monkeypatch):
    monkeypatch.setenv("RUN_EVALUATION", "1")
    return _load_script_module("run_evaluation")


def _fake_recall_service(predictions: list[str]):
    class FakeService:
        @classmethod
        def from_settings(cls, settings):
            return cls()

        def build_params(self, **kwargs):
            return kwargs

        def recall(self, params):
            return {"candidates": [{"candidate_id": cid} for cid in predictions]}

    return FakeService


def test_live_preflight_failure_exits_nonzero_and_writes_nothing(runner, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(runner, "_probe_qdrant", lambda url, timeout=None: (False, "连接被拒绝"))
    monkeypatch.setattr(runner, "_probe_embedding", lambda url, model, timeout=None: (True, "ok"))

    out_dir = tmp_path / "reports"
    rc = runner.main(["--live", "--out", str(out_dir)])

    captured = capsys.readouterr()
    assert rc != 0
    assert rc == runner.EXIT_PREFLIGHT
    assert "Qdrant" in captured.err
    assert "docker compose up -d" in captured.err
    assert not out_dir.exists() or list(out_dir.iterdir()) == []


def test_live_preflight_reports_embedding_down(runner, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(runner, "_probe_qdrant", lambda url, timeout=None: (True, "ok"))
    monkeypatch.setattr(runner, "_probe_embedding", lambda url, model, timeout=None: (False, "连接被拒绝"))

    rc = runner.main(["--live", "--out", str(tmp_path / "reports")])

    captured = capsys.readouterr()
    assert rc == runner.EXIT_PREFLIGHT
    assert "Embedding" in captured.err
    assert "ollama serve" in captured.err
    assert not (tmp_path / "reports").exists() or list((tmp_path / "reports").iterdir()) == []


def test_live_success_writes_provenance_fields(runner, tmp_path, monkeypatch):
    monkeypatch.setattr(
        runner, "_probe_qdrant", lambda url, timeout=None: (True, "http://q:6333/collections 可达，现有 collection 3 个")
    )
    monkeypatch.setattr(runner, "_probe_embedding", lambda url, model, timeout=None: (True, "ok"))
    monkeypatch.setattr(
        "app.match.recall.RecallService", _fake_recall_service(["cand-0001"])
    )

    out_dir = tmp_path / "reports"
    rc = runner.main(["--live", "--out", str(out_dir)])

    assert rc == runner.EXIT_OK
    files = list(out_dir.glob("eval_*.json"))
    assert len(files) == 1
    payload = json.loads(files[0].read_text(encoding="utf-8"))
    provenance = payload["provenance"]
    for key in (
        "run_id",
        "backend",
        "qdrant_endpoint",
        "golden_set",
        "golden_set_path",
        "golden_count",
        "zero_guard",
    ):
        assert key in provenance, key
    assert provenance["backend"] == "live"
    assert provenance["zero_guard"] is False
    assert provenance["golden_set"]["records"] == len(payload_expected_records())
    assert provenance["golden_count"] == len(payload_expected_records())
    assert provenance["golden_set_path"].endswith("golden_set.sample.json")
    assert provenance["run_id"] and provenance["qdrant_endpoint"]
    assert payload["mode"] == "live"
    assert payload["metrics"]["macro"]["recall"] > 0


def test_live_all_zero_triggers_guard_and_nonzero_exit(runner, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(runner, "_probe_qdrant", lambda url, timeout=None: (True, "ok"))
    monkeypatch.setattr(runner, "_probe_embedding", lambda url, model, timeout=None: (True, "ok"))
    monkeypatch.setattr("app.match.recall.RecallService", _fake_recall_service([]))

    out_dir = tmp_path / "reports"
    rc = runner.main(["--live", "--out", str(out_dir)])

    captured = capsys.readouterr()
    assert rc == runner.EXIT_ZERO_GUARD
    assert "全零" in captured.err
    payload = json.loads(next(out_dir.glob("eval_*.json")).read_text(encoding="utf-8"))
    assert payload["provenance"]["zero_guard"] is True
    assert payload["metrics"]["macro"]["f1"] == 0.0


def test_offline_metrics_unchanged_and_provenance_present(runner, tmp_path, monkeypatch):
    monkeypatch.delenv("RUN_EVALUATION", raising=False)
    out_dir = tmp_path / "reports"
    rc = runner.main(["--out", str(out_dir)])

    assert rc == runner.EXIT_OK
    payload = json.loads(next(out_dir.glob("eval_*.json")).read_text(encoding="utf-8"))
    macro = payload["metrics"]["macro"]
    assert round(macro["recall"], 4) == 0.6250
    assert round(macro["precision"], 4) == 0.3542
    assert round(macro["f1"], 4) == 0.4250
    assert payload["provenance"]["backend"] == "offline"
    assert payload["provenance"]["zero_guard"] is False


def payload_expected_records() -> list:
    dataset = json.loads((ROOT / "eval" / "golden_set.sample.json").read_text(encoding="utf-8"))
    return dataset["records"]
