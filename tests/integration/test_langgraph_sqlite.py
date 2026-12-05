"""SqliteSaver 集成测试（默认 skip，需 RUN_LANGGRAPH_INTEGRATION=1）。

验证三件事：
1. data 目录不存在时自动创建；
2. checkpoint 落盘到 sqlite，表结构存在；
3. "进程重启"（新 saver + 新图）后仍能按 thread_id 恢复会话并继续审批。
"""

from __future__ import annotations

import os
import sqlite3

import pytest

from app.agent.checkpointer import build_checkpointer, resolve_checkpoint_path
from app.agent.graph import build_match_graph
from app.agent.service import MatchAgentService
from app.clients.llm import MockLLM
from app.config import Settings
from tests.utils.agent_fixtures import FakeRecallService, met_evaluation

RUN_INTEGRATION = os.getenv("RUN_LANGGRAPH_INTEGRATION") == "1"

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not RUN_INTEGRATION,
        reason="需要真实 sqlite checkpoint；设置 RUN_LANGGRAPH_INTEGRATION=1 后运行",
    ),
]


def _service(settings: Settings) -> MatchAgentService:
    graph = build_match_graph(
        checkpointer=build_checkpointer(settings),
        llm=MockLLM(evaluation_payload=met_evaluation()),
        settings=settings,
    )
    return MatchAgentService(
        graph=graph,
        recall_service=FakeRecallService(),
        settings=settings,
    )


def test_default_checkpoint_path_is_data_sqlite() -> None:
    path = resolve_checkpoint_path(Settings())
    assert path.as_posix().endswith("data/checkpoints.sqlite")


def test_sqlite_checkpoint_created_and_resumable(tmp_path) -> None:
    db_path = tmp_path / "data" / "checkpoints.sqlite"
    settings = Settings(
        langgraph_checkpoint_backend="sqlite",
        langgraph_checkpoint_path=str(db_path),
        match_max_retries=2,
    )
    assert not db_path.parent.exists()

    first = _service(settings)
    session = first.start(job_id="job-test0001", job=first.recall_service.job)

    assert db_path.exists(), "checkpoint 文件应自动创建"
    thread_id = session["thread_id"]
    assert session["status"] == "AWAITING_REVIEW"

    with sqlite3.connect(str(db_path)) as conn:
        tables = {row[0] for row in conn.execute("select name from sqlite_master where type='table'")}
    assert {"checkpoints", "writes"} <= tables

    # 模拟进程重启：新 saver / 新图 / 新服务，只靠 sqlite 恢复
    restarted = _service(settings)
    restored = restarted.get_session(thread_id)
    assert restored["status"] == "AWAITING_REVIEW"
    assert restored["draft"]["stats"]["MET"] == 1

    done = restarted.submit_review(thread_id, decision="approve")
    assert done["status"] == "FINALIZED"

    again = _service(settings).get_session(thread_id)
    assert again["status"] == "FINALIZED"
    assert again["draft"]["finalized_at"]
