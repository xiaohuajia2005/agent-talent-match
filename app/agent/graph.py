"""匹配精判图（P3，ADR-0005 §2.2）。

    recall → evaluate → aggregate_draft → human_review(中断) ─┬ approve → finalize
                                                              └ re_evaluate → evaluate
"""

from __future__ import annotations

import logging
from functools import partial
from typing import Any

from langgraph.graph import END, StateGraph

from app.agent.nodes import (
    aggregate_node,
    evaluate_node,
    finalize_node,
    human_review_node,
    recall_node,
    route_after_review,
)
from app.agent.state import (
    NODE_AGGREGATE,
    NODE_EVALUATE,
    NODE_FINALIZE,
    NODE_HUMAN_REVIEW,
    NODE_RECALL,
    MatchGraphState,
)
from app.clients.llm import LLMClient, build_llm_client
from app.config import Settings, get_settings

logger = logging.getLogger(__name__)


def build_match_graph(
    *,
    checkpointer: Any,
    llm: LLMClient | None = None,
    settings: Settings | None = None,
) -> Any:
    """编译图；human_review 用 interrupt_before 挂起，恢复走 update_state + invoke(None)。"""

    settings = settings or get_settings()
    llm = llm or build_llm_client(settings)

    graph = StateGraph(MatchGraphState)
    graph.add_node(NODE_RECALL, partial(recall_node, settings=settings))
    graph.add_node(
        NODE_EVALUATE, partial(evaluate_node, llm=llm, settings=settings)
    )
    graph.add_node(NODE_AGGREGATE, partial(aggregate_node, settings=settings))
    graph.add_node(NODE_HUMAN_REVIEW, human_review_node)
    graph.add_node(NODE_FINALIZE, partial(finalize_node, settings=settings))

    graph.set_entry_point(NODE_RECALL)
    graph.add_edge(NODE_RECALL, NODE_EVALUATE)
    graph.add_edge(NODE_EVALUATE, NODE_AGGREGATE)
    graph.add_edge(NODE_AGGREGATE, NODE_HUMAN_REVIEW)
    graph.add_conditional_edges(
        NODE_HUMAN_REVIEW,
        route_after_review,
        {NODE_EVALUATE: NODE_EVALUATE, NODE_FINALIZE: NODE_FINALIZE},
    )
    graph.add_edge(NODE_FINALIZE, END)

    compiled = graph.compile(
        checkpointer=checkpointer,
        interrupt_before=[NODE_HUMAN_REVIEW],
    )
    logger.info("匹配精判图已编译：interrupt_before=%s", [NODE_HUMAN_REVIEW])
    return compiled
