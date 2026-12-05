"""MatchGraphState：LangGraph 图的完整状态定义（P3，ADR-0005 §2.2）。

约定：
- `recall` 是 P2 recall_response 的原样快照，图内只读、不再触库；
- `candidates` 是 recall 节点归一后的精判输入（已截断到 eval_top_n）；
- `events` 用 operator.add 追加，只用于观测与测试断言。
"""

from __future__ import annotations

import operator
from typing import Annotated, Any, TypedDict

# 状态机里出现过的节点名，测试与观测共用同一份清单
NODE_RECALL = "recall"
NODE_EVALUATE = "evaluate"
NODE_AGGREGATE = "aggregate_draft"
NODE_HUMAN_REVIEW = "human_review"
NODE_FINALIZE = "finalize"

NODE_NAMES: tuple[str, ...] = (
    NODE_RECALL,
    NODE_EVALUATE,
    NODE_AGGREGATE,
    NODE_HUMAN_REVIEW,
    NODE_FINALIZE,
)

DECISION_APPROVE = "approve"
DECISION_RE_EVALUATE = "re_evaluate"
DECISIONS: tuple[str, ...] = (DECISION_APPROVE, DECISION_RE_EVALUATE)


class MatchGraphState(TypedDict, total=False):
    """精判图的全部状态字段。total=False：中断恢复时只带变更键也能合并。"""

    # 标识
    thread_id: str
    job_id: str

    # 输入（图外注入，图内不再查库）
    job: dict[str, Any]
    recall: dict[str, Any]

    # recall 节点产出
    candidates: list[dict[str, Any]]
    recall_summary: dict[str, Any]
    eval_top_n: int  # 本次精判最多评几个候选人（MATCH_EVAL_TOP_N）

    # evaluate 节点产出
    evaluations: list[dict[str, Any]]
    needs_manual_check: bool

    # aggregate_draft 节点产出
    draft: dict[str, Any]

    # 人工门控
    retry_count: int
    max_retries: int
    retry_exhausted: bool
    hr_decision: str | None
    hr_feedback: str | None
    route: str

    # 观测
    events: Annotated[list[str], operator.add]


def build_initial_state(
    *,
    thread_id: str,
    job_id: str,
    job: dict[str, Any],
    recall: dict[str, Any],
    max_retries: int,
    eval_top_n: int | None = None,
) -> MatchGraphState:
    """构造调用图之前的初始状态；recall 由服务层（唯一触库点）预先取好。"""

    state: MatchGraphState = {
        "thread_id": thread_id,
        "job_id": job_id,
        "job": job,
        "recall": recall,
        "retry_count": 0,
        "max_retries": int(max_retries),
        "retry_exhausted": False,
        "needs_manual_check": False,
        "hr_decision": None,
        "hr_feedback": None,
        "events": [],
    }
    if eval_top_n is not None:
        state["eval_top_n"] = int(eval_top_n)
    return state
