"""前端缓存与长任务反馈的单测（不启动 Streamlit 服务）。

覆盖两件事，都是这次性能补丁的核心断言：
1. `app/web/cache.py` 的 `@st.cache_data` 真的把重复调用挡在 HTTP 之外；
2. `app/web/progress.py` 的 `run_with_status` 会带「已等 Ns」刷新状态，并把返回值/异常原样透出。
"""

from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.web import cache  # noqa: E402
from app.web import progress  # noqa: E402
from app.web.api_client import ApiError  # noqa: E402

BASE = "http://127.0.0.1:8080"


class FakeApi:
    """记录调用次数，返回固定 payload。"""

    def __init__(self, calls: dict[str, int], fail: bool = False) -> None:
        self.calls = calls
        self.fail = fail

    def _hit(self, name: str, payload: dict[str, Any]) -> dict[str, Any]:
        self.calls[name] = self.calls.get(name, 0) + 1
        if self.fail:
            raise ApiError("boom", status_code=500, code="BAD_REQUEST")
        return payload

    def jobs(self) -> dict[str, Any]:
        return self._hit("jobs", {"jobs": [{"job_id": "job-1"}]})

    def job(self, job_id: str) -> dict[str, Any]:
        return self._hit("job", {"job": {"job_id": job_id}})

    def talent(self) -> dict[str, Any]:
        return self._hit("talent", {"candidates": [{"candidate_id": "cand-1"}]})

    def talent_detail(self, candidate_id: str) -> dict[str, Any]:
        return self._hit("talent_detail", {"candidate": {"candidate_id": candidate_id}})

    def reports(self, job_id: str, limit: int = 20) -> dict[str, Any]:
        return self._hit("reports", {"reports": [{"report_id": "rep-1"}], "limit": limit})

    def report(self, report_id: str) -> dict[str, Any]:
        return self._hit("report", {"report_id": report_id})

    def session(self, thread_id: str) -> dict[str, Any]:
        return self._hit("session", {"thread_id": thread_id})


@pytest.fixture(autouse=True)
def _clean_cache():
    cache.invalidate()
    yield
    cache.invalidate()


def _patch_api(monkeypatch, api: FakeApi) -> None:
    monkeypatch.setattr(cache, "_api", lambda base_url, timeout, token="": api)


# ---------------------------------------------------------------- 缓存命中
def test_jobs_cached_within_ttl(monkeypatch) -> None:
    calls: dict[str, int] = {}
    _patch_api(monkeypatch, FakeApi(calls))

    first = cache.jobs(BASE, 30.0)
    second = cache.jobs(BASE, 30.0)

    assert first == second == {"jobs": [{"job_id": "job-1"}]}
    assert calls["jobs"] == 1  # 第二次直接命中缓存，没有 HTTP


def test_invalidate_forces_refetch(monkeypatch) -> None:
    calls: dict[str, int] = {}
    _patch_api(monkeypatch, FakeApi(calls))

    cache.jobs(BASE, 30.0)
    cache.invalidate()
    cache.jobs(BASE, 30.0)

    assert calls["jobs"] == 2


def test_cache_key_includes_base_url(monkeypatch) -> None:
    calls: dict[str, int] = {}
    _patch_api(monkeypatch, FakeApi(calls))

    cache.jobs(BASE, 30.0)
    cache.jobs("https://other.example.com", 30.0)

    assert calls["jobs"] == 2  # 换后端地址不能串缓存


def test_keyed_reads_do_not_share_entries(monkeypatch) -> None:
    calls: dict[str, int] = {}
    _patch_api(monkeypatch, FakeApi(calls))

    cache.job(BASE, 30.0, "job-1")
    cache.job(BASE, 30.0, "job-1")
    cache.job(BASE, 30.0, "job-2")

    assert calls["job"] == 2


def test_errors_are_not_cached(monkeypatch) -> None:
    calls: dict[str, int] = {}
    _patch_api(monkeypatch, FakeApi(calls, fail=True))

    for _ in range(2):
        with pytest.raises(ApiError):
            cache.talent(BASE, 30.0)

    assert calls["talent"] == 2  # 失败不写缓存，下次还会重试


def test_probe_cache_can_be_cleared_independently(monkeypatch) -> None:
    calls: dict[str, int] = {}
    _patch_api(monkeypatch, FakeApi(calls))

    cache.jobs(BASE, 30.0)
    cache.invalidate_probes()
    cache.jobs(BASE, 30.0)

    # 只清探针，不动列表缓存
    assert calls["jobs"] == 1


# ---------------------------------------------------------------- 长任务反馈
class FakeStatus:
    def __init__(self) -> None:
        self.updates: list[str] = []
        self.lines: list[str] = []

    def update(self, label: str | None = None, **kwargs: Any) -> None:
        if label:
            self.updates.append(label)

    def write(self, text: str) -> None:
        self.lines.append(str(text))


def test_run_with_status_returns_value_and_ticks() -> None:
    box = FakeStatus()

    def slow() -> str:
        time.sleep(0.6)
        return "done"

    result = progress.run_with_status(box, slow, label="正在请求 LLM", tick=0.1)

    assert result == "done"
    assert box.updates, "长任务期间必须刷新状态文本"
    assert any("已等" in label for label in box.updates)
    assert "正在请求 LLM" in box.updates[0]


def test_run_with_status_reraises() -> None:
    box = FakeStatus()

    def boom() -> None:
        raise ApiError("模型挂了", status_code=502)

    with pytest.raises(ApiError):
        progress.run_with_status(box, boom, label="正在精判", tick=0.05)


def test_stage_marks_done_with_checkmark() -> None:
    box = FakeStatus()
    progress.stage(box, "多路召回", done=True)
    progress.stage(box, "正在请求 LLM")
    assert box.lines[0].startswith("✅")
    assert box.lines[1].startswith("⏳")
