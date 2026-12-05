"""会话服务层（P3，ADR-0005 §2.1/§2.5）。

职责边界：
- 唯一触库点：调用 P2 的 RecallService 取召回结果，再注入图；
- 图只消费注入的 recall，不持有任何 Qdrant 客户端；
- 会话视图对外是稳定契约（session.schema.json），不直接暴露 LangGraph 内部结构。
"""

from __future__ import annotations

import logging
from typing import Any
from uuid import uuid4

from app.agent.checkpointer import get_checkpointer
from app.agent.graph import build_match_graph
from app.agent.state import (
    NODE_FINALIZE,
    NODE_HUMAN_REVIEW,
    build_initial_state,
)
from app.clients.llm import build_llm_client
from app.config import Settings, get_settings
from app.contracts import validate_review_request, validate_session
from app.errors import AppError, ErrorCode
from app.match.recall import RecallService
from app.report.service import ReportService

logger = logging.getLogger(__name__)

THREAD_PREFIX = "thread-"
MAX_EVENTS = 64


def new_thread_id() -> str:
    return THREAD_PREFIX + uuid4().hex[:12]


def thread_config(thread_id: str, *, recursion_limit: int = 25) -> dict[str, Any]:
    """thread_id 是会话隔离的唯一依据（checkpoint 的 configurable 键）。"""

    return {
        "configurable": {"thread_id": thread_id},
        "recursion_limit": max(5, int(recursion_limit)),
    }


def _empty_draft(thread_id: str, job_id: str) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "thread_id": thread_id,
        "job_id": job_id,
        "status": "DRAFT",
        "candidates": [],
        "stats": {
            "candidates": 0,
            "requirements": 0,
            "MET": 0,
            "PARTIALLY_MET": 0,
            "UNMET": 0,
            "UNKNOWN": 0,
            "evidences": 0,
            "verified_evidences": 0,
        },
        "notes": ["会话尚未产出草稿。"],
    }


class MatchAgentService:
    """启动 / 查询 / 审批三个动作，全部围绕同一个已编译的图。"""

    def __init__(
        self,
        *,
        graph: Any,
        recall_service: Any,
        settings: Settings | None = None,
        report_service: ReportService | None = None,
    ) -> None:
        self.graph = graph
        self.recall_service = recall_service
        self.settings = settings or get_settings()
        # 不在这里建库：只有真正 approve 或显式注入报告服务时才触达报告表，
        # 避免只跑 P3 流程的单元测试凭空生成 data/app.sqlite。
        self._report_service = report_service

    @property
    def report_service(self) -> ReportService:
        if self._report_service is None:
            self._report_service = ReportService.from_settings(self.settings)
        return self._report_service

    @classmethod
    def from_settings(
        cls,
        settings: Settings | None = None,
        *,
        checkpointer: Any | None = None,
        llm: Any | None = None,
        report_service: ReportService | None = None,
    ) -> "MatchAgentService":
        settings = settings or get_settings()
        llm = llm or build_llm_client(settings)
        graph = build_match_graph(
            checkpointer=checkpointer or get_checkpointer(settings),
            llm=llm,
            settings=settings,
        )
        return cls(
            graph=graph,
            recall_service=RecallService.from_settings(settings),
            settings=settings,
            report_service=report_service,
        )

    # ------------------------------------------------------------ 启动
    def start(
        self,
        *,
        job_id: str,
        job: dict[str, Any] | None = None,
        job_text: str | None = None,
        thread_id: str | None = None,
        limit: int | None = None,
        top_k_per_vector: int | None = None,
        chunks_per_candidate: int | None = None,
        eval_top_n: int | None = None,
    ) -> dict[str, Any]:
        """先做 P2 召回（唯一触库），再把结果注入图并跑到 human_review 挂起。"""

        if job is None and not (job_text and job_text.strip()):
            raise AppError(
                ErrorCode.BAD_REQUEST,
                "启动精判需要 job 或 job_text：图内不查库，岗位素材必须随请求提供",
                status_code=422,
                details={"fields": ["job", "job_text"]},
            )

        params = self.recall_service.build_params(
            job=job,
            job_text=job_text,
            job_id=job_id,
            top_k_per_vector=top_k_per_vector,
            limit=limit,
            # 精判必须有原文片段，这里强制打开，避免"无证据草稿"
            include_chunks=True,
            chunks_per_candidate=chunks_per_candidate,
        )
        if params.job_id != job_id:
            raise AppError(
                ErrorCode.BAD_REQUEST,
                f"路径参数 job_id={job_id} 与岗位对象内的 job_id={params.job_id} 不一致",
                status_code=422,
            )

        recall_result = self.recall_service.recall(params)

        tid = thread_id or new_thread_id()
        config = thread_config(
            tid, recursion_limit=self.settings.langgraph_recursion_limit
        )
        state = build_initial_state(
            thread_id=tid,
            job_id=job_id,
            job=params.job,
            recall=recall_result,
            max_retries=self.settings.match_max_retries,
            eval_top_n=eval_top_n or self.settings.match_eval_top_n,
        )

        try:
            self.graph.invoke(state, config)
        except AppError:
            raise
        except Exception as exc:  # noqa: BLE001 - 统一转 500，保留原因
            logger.exception("精判图执行失败：thread=%s", tid)
            raise AppError(
                ErrorCode.AGENT_RUN_FAILED,
                f"精判图执行失败：{type(exc).__name__}: {exc}",
                status_code=500,
                details={"thread_id": tid},
            ) from exc

        logger.info(
            "精判已挂起待审：thread=%s job=%s 召回候选=%d",
            tid,
            job_id,
            len(recall_result.get("candidates") or []),
        )
        return self.get_session(tid)

    # ------------------------------------------------------------ 查询
    def get_session(self, thread_id: str) -> dict[str, Any]:
        config = thread_config(thread_id)
        snapshot = self.graph.get_state(config)
        values = dict(snapshot.values or {})
        if not values:
            raise AppError(
                ErrorCode.SESSION_NOT_FOUND,
                f"会话不存在：{thread_id}",
                status_code=404,
                details={"thread_id": thread_id},
            )
        next_nodes = list(snapshot.next or ())
        view = self._to_view(thread_id, values, next_nodes)
        # P4：正式报告已落库时回填 report_id（只读注入，不写回 checkpoint）。
        # 不按 status 过滤：approve 后若会话定为 NEEDS_MANUAL_CHECK（存在降级候选人），
        # 报告同样已入库，此时也必须能查到 report_id，否则前端拿不到刚生成的报告。
        if self._report_service is not None:
            report_id = self._report_service.report_id_for_thread(thread_id)
            if report_id:
                view["report_id"] = report_id
        validate_session(view)
        return view

    # ------------------------------------------------------------ 审批
    def submit_review(
        self,
        thread_id: str,
        *,
        decision: str,
        feedback: str | None = None,
    ) -> dict[str, Any]:
        if decision == "re_evaluate" and not (feedback and feedback.strip()):
            raise AppError(
                ErrorCode.BAD_REQUEST,
                "decision=re_evaluate 时必须提供非空 feedback",
                status_code=422,
                details={"field": "feedback"},
            )
        validate_review_request(
            {
                "schema_version": "1.0",
                "decision": decision,
                **({"feedback": feedback} if feedback is not None else {}),
            }
        )

        config = thread_config(thread_id)
        snapshot = self.graph.get_state(config)
        values = dict(snapshot.values or {})
        if not values:
            raise AppError(
                ErrorCode.SESSION_NOT_FOUND,
                f"会话不存在：{thread_id}",
                status_code=404,
                details={"thread_id": thread_id},
            )
        if NODE_HUMAN_REVIEW not in list(snapshot.next or ()):
            raise AppError(
                ErrorCode.SESSION_NOT_PAUSED,
                f"会话当前不处于待审状态（next={list(snapshot.next or ())}）",
                status_code=409,
                details={
                    "thread_id": thread_id,
                    "next": list(snapshot.next or ()),
                    "hint": f"只有挂在 {NODE_HUMAN_REVIEW} 之前的会话才能提交 review",
                },
            )

        self.graph.update_state(
            config,
            {"hr_decision": decision, "hr_feedback": feedback},
        )
        try:
            self.graph.invoke(None, config)
        except AppError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.exception("人工门控恢复失败：thread=%s", thread_id)
            raise AppError(
                ErrorCode.AGENT_RUN_FAILED,
                f"恢复会话失败：{type(exc).__name__}: {exc}",
                status_code=500,
                details={"thread_id": thread_id},
            ) from exc

        logger.info("review 已处理：thread=%s decision=%s", thread_id, decision)

        if decision == "approve":
            self._publish_report(thread_id)

        return self.get_session(thread_id)

    # ------------------------------------------------------------ 报告
    def _publish_report(self, thread_id: str) -> None:
        """approve 且 finalize 完成后落库；re_evaluate 与重评上限终止一律不落库。

        图已经定稿，这里失败就抛 500 让人看见（宁可报错也不产生"看起来通过但没报告"）。
        """

        config = thread_config(thread_id)
        values = dict(self.graph.get_state(config).values or {})
        draft = values.get("draft") or {}
        job = values.get("job") or {}
        job_id = str(values.get("job_id") or draft.get("job_id") or "")
        if not draft:
            raise AppError(
                ErrorCode.REPORT_BUILD_FAILED,
                "无法生成报告：会话缺少草稿",
                status_code=500,
                details={"thread_id": thread_id},
            )
        self.report_service.publish(
            thread_id=thread_id,
            job_id=job_id,
            job=job,
            draft=draft,
        )

    # ------------------------------------------------------------ 视图
    @staticmethod
    def _to_view(
        thread_id: str, values: dict[str, Any], next_nodes: list[str]
    ) -> dict[str, Any]:
        draft = dict(values.get("draft") or _empty_draft(thread_id, str(values.get("job_id") or "")))
        if NODE_HUMAN_REVIEW in next_nodes:
            # 图挂在 human_review 之前：草稿已生成，尚未定稿
            status = "AWAITING_REVIEW"
        elif not next_nodes:
            status = draft.get("status") or "FINALIZED"
        else:
            status = "AWAITING_REVIEW" if NODE_FINALIZE in next_nodes else "FINALIZED"

        events = list(values.get("events") or [])[-MAX_EVENTS:]
        view = {
            "schema_version": "1.0",
            "thread_id": thread_id,
            "job_id": str(values.get("job_id") or draft.get("job_id") or ""),
            "status": status,
            "next": next_nodes,
            "retry_count": int(values.get("retry_count") or 0),
            "max_retries": int(values.get("max_retries") or 0),
            "retry_exhausted": bool(values.get("retry_exhausted")),
            "needs_manual_check": bool(values.get("needs_manual_check")),
            "draft": draft,
            "events": events,
        }
        if values.get("recall_summary"):
            view["recall_summary"] = values["recall_summary"]
        return view
