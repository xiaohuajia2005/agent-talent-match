"""HTTP 层（P1 摄取 + P2 召回 + P3 精判会话 + P4 报告查询）。

P4 边界：只新增报告查询与 approve 落库；打分逻辑在 app/report/scoring.py（纯函数），
对外不提供改分、改证据、重算报告等写接口。
"""

from __future__ import annotations

import logging
from functools import lru_cache
from typing import Any

from fastapi import APIRouter, Body, File, Path, Query, UploadFile
from pydantic import BaseModel, Field

from app import __version__
from app.agent.service import MatchAgentService
from app.config import get_settings
from app.contracts import validate_recall_request, validate_recall_response
from app.errors import AppError, ErrorCode
from app.ingest.evidence import verify_evidence
from app.ingest.pipeline import IngestPipeline
from app.match.recall import RecallService
from app.report.service import ReportService

logger = logging.getLogger(__name__)
router = APIRouter()


@lru_cache(maxsize=1)
def get_pipeline() -> IngestPipeline:
    """进程内复用；测试中可 monkeypatch 本函数。"""
    return IngestPipeline.from_settings()


@lru_cache(maxsize=1)
def get_recall_service() -> RecallService:
    """进程内复用；测试中可 monkeypatch 本函数。"""
    return RecallService.from_settings()


@lru_cache(maxsize=1)
def get_report_service() -> ReportService:
    """进程内复用；测试中 monkeypatch 本函数（注入临时 sqlite）。"""
    return ReportService.from_settings()


@lru_cache(maxsize=1)
def get_agent_service() -> MatchAgentService:
    """进程内复用同一张图与同一个 checkpointer；测试中 monkeypatch 本函数。"""
    return MatchAgentService.from_settings(report_service=get_report_service())


def _validate_upload(file: UploadFile, data: bytes) -> None:
    settings = get_settings()
    filename = (file.filename or "").lower()
    suffix = "." + filename.rsplit(".", 1)[-1] if "." in filename else ""

    if suffix not in settings.allowed_suffixes:
        raise AppError(
            ErrorCode.UNSUPPORTED_FILE_TYPE,
            f"仅支持 {', '.join(settings.allowed_suffixes)} 文件，收到 {suffix or '未知类型'}",
            status_code=415,
            details={"filename": file.filename},
        )

    if len(data) > settings.max_upload_bytes:
        raise AppError(
            ErrorCode.FILE_TOO_LARGE,
            f"文件超过 {settings.max_upload_mb}MB 上限",
            status_code=413,
            details={"size_bytes": len(data), "limit_bytes": settings.max_upload_bytes},
        )


async def _read_upload(file: UploadFile) -> bytes:
    data = await file.read()
    _validate_upload(file, data)
    return data


class HealthResponse(BaseModel):
    status: str
    app: str
    version: str
    mock_llm: bool
    mock_embedding: bool
    collection_candidates: str
    collection_jobs: str
    collection_chunks: str


@router.get("/healthz", response_model=HealthResponse, tags=["ops"])
def healthz() -> HealthResponse:
    s = get_settings()
    return HealthResponse(
        status="ok",
        app=s.app_name,
        version=__version__,
        mock_llm=s.mock_llm,
        mock_embedding=s.mock_embedding,
        collection_candidates=s.qdrant_collection_candidates,
        collection_jobs=s.qdrant_collection_jobs,
        collection_chunks=s.qdrant_collection_chunks,
    )


# ---------- 简历摄取 ----------
@router.post("/resumes/parse", tags=["ingest"])
async def parse_resume_endpoint(file: UploadFile = File(...)) -> dict[str, Any]:
    """解析简历，返回结构化 candidate 与切分信息，不写库。"""
    data = await _read_upload(file)
    pipeline = get_pipeline()
    parsed = pipeline.parse_resume(data, file.filename or "resume.pdf")

    return {
        "candidate_id": parsed.doc_id,
        "text_chars": len(parsed.text),
        "chunks": [
            {
                "chunk_id": c.chunk_id,
                "index": c.index,
                "start_offset": c.start_offset,
                "end_offset": c.end_offset,
                "length": c.length,
            }
            for c in parsed.chunks
        ],
        "candidate": parsed.candidate,
    }


@router.post("/resumes/ingest", tags=["ingest"])
async def ingest_resume_endpoint(file: UploadFile = File(...)) -> dict[str, Any]:
    """解析 + 多路向量化 + 原文分块，写入 Qdrant。"""
    data = await _read_upload(file)
    return get_pipeline().ingest_resume(data, file.filename or "resume.pdf")


# ---------- 岗位摄取 ----------
class JobTextRequest(BaseModel):
    job_text: str = Field(..., min_length=20, max_length=20000, description="原始 JD 文本")
    job_id: str | None = Field(
        None, pattern=r"^job-[A-Za-z0-9_-]{1,48}$", description="可选；缺省按内容哈希生成"
    )


def _looks_like_job(body: dict[str, Any]) -> bool:
    return {"job_id", "basic", "requirements"} <= set(body.keys())


@router.post("/jobs/parse", tags=["ingest"])
def parse_job_endpoint(payload: JobTextRequest) -> dict[str, Any]:
    """自由文本 JD → 结构化 job JSON（不写库，便于先看解析质量）。"""
    job = get_pipeline().parse_job_text(payload.job_text, job_id=payload.job_id)
    return {"job_id": job["job_id"], "parsed_from_text": True, "job": job}


@router.post("/jobs/ingest", tags=["ingest"])
def ingest_job_endpoint(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """岗位入库，支持两种请求体：

    - 完整结构化 job 对象（含 job_id / basic / requirements）→ 直接校验并写入；
    - `{"job_text": "原始 JD...", "job_id": "job-xxx"?}` → 先 LLM 结构化再写入（P2）。
    """
    pipeline = get_pipeline()

    if _looks_like_job(body):
        return pipeline.ingest_job(body)

    job_text = body.get("job_text")
    if isinstance(job_text, str) and job_text.strip():
        return pipeline.ingest_job_text(job_text, job_id=body.get("job_id"))

    raise AppError(
        ErrorCode.BAD_REQUEST,
        "请求体必须是完整 job 对象，或 {\"job_text\": \"原始 JD 文本\"}",
        status_code=422,
        details={"received_keys": sorted(body.keys())},
    )


# ---------- 召回 ----------
class RecallRequestModel(BaseModel):
    """与 docs/contracts/recall_request.schema.json 对齐；job 与 job_text 二选一。"""

    schema_version: str = "1.0"
    job: dict[str, Any] | None = Field(None, description="结构化岗位对象（job.schema.json）")
    job_text: str | None = Field(
        None, min_length=20, max_length=20000, description="自由文本 JD；与 job 二选一"
    )
    job_id: str | None = Field(None, pattern=r"^job-[A-Za-z0-9_-]{1,48}$")
    top_k_per_vector: int | None = Field(None, ge=1, le=200)
    limit: int | None = Field(None, ge=1, le=100)
    rrf_k: int | None = Field(None, ge=1, le=1000)
    include_chunks: bool | None = None
    chunks_per_candidate: int | None = Field(None, ge=0, le=10)


@router.post("/match/recall", tags=["match"])
def recall_endpoint(payload: RecallRequestModel) -> dict[str, Any]:
    """多路命名向量召回 + RRF 融合；硬过滤在 Qdrant Filter 层下推（ADR-0004）。"""
    if payload.job is None and not (payload.job_text and payload.job_text.strip()):
        raise AppError(
            ErrorCode.BAD_REQUEST,
            "请求必须提供 job（结构化岗位）或 job_text（自由文本 JD）之一",
            status_code=422,
            details={"fields": ["job", "job_text"]},
        )
    # 请求体也要过契约（pydantic 只管类型与范围，schema 管结构）
    validate_recall_request(payload.model_dump(exclude_none=True))

    service = get_recall_service()
    params = service.build_params(
        job=payload.job,
        job_text=payload.job_text,
        job_id=payload.job_id,
        top_k_per_vector=payload.top_k_per_vector,
        limit=payload.limit,
        rrf_k=payload.rrf_k,
        include_chunks=payload.include_chunks,
        chunks_per_candidate=payload.chunks_per_candidate,
    )
    result = service.recall(params)
    validate_recall_response(result)
    return result


# ---------- 证据 ----------
class EvidenceVerifyRequest(BaseModel):
    chunk_text: str = Field(..., min_length=1, description="chunk 原文")
    evidence: dict[str, Any] = Field(..., description="待校验的 evidence 对象")


@router.post("/evidence/verify", tags=["evidence"])
def verify_evidence_endpoint(payload: EvidenceVerifyRequest) -> dict[str, Any]:
    """证据回查：范围 → 长度 → 精确匹配（ADR-0002 §2.3）。"""
    result = verify_evidence(payload.chunk_text, payload.evidence)
    return result.to_dict()


# ---------- 精判会话（P3，ADR-0005）----------
THREAD_ID_PATTERN = r"^thread-[A-Za-z0-9_-]{4,64}$"
JOB_ID_PATTERN = r"^job-[A-Za-z0-9_-]{1,48}$"


class AnalyzeRequestModel(BaseModel):
    """启动精判的请求体。

    图内不查库，岗位素材必须随请求提供：结构化 job 或自由文本 job_text 二选一。
    """

    schema_version: str = "1.0"
    job: dict[str, Any] | None = Field(None, description="结构化岗位对象（job.schema.json）")
    job_text: str | None = Field(
        None, min_length=20, max_length=20000, description="自由文本 JD；与 job 二选一"
    )
    thread_id: str | None = Field(
        None, pattern=THREAD_ID_PATTERN, description="可选；缺省生成 thread-<12hex>"
    )
    limit: int | None = Field(None, ge=1, le=100, description="召回候选人数上限")
    top_k_per_vector: int | None = Field(None, ge=1, le=200)
    chunks_per_candidate: int | None = Field(None, ge=1, le=10)
    eval_top_n: int | None = Field(None, ge=1, le=10, description="本次最多精判几个候选人")


class ReviewRequestModel(BaseModel):
    """与 docs/contracts/review_request.schema.json 对齐。"""

    schema_version: str = "1.0"
    decision: str = Field(..., pattern=r"^(approve|re_evaluate)$")
    feedback: str | None = Field(None, max_length=2000)


@router.post("/match/analyze/{job_id}", tags=["match"])
def analyze_endpoint(
    job_id: str = Path(..., pattern=JOB_ID_PATTERN, description="岗位 ID"),
    payload: AnalyzeRequestModel = Body(...),
) -> dict[str, Any]:
    """启动精判图：P2 召回 → evaluate → 草稿 → 挂在 human_review（等人审）。"""
    if payload.job is None and not (payload.job_text and payload.job_text.strip()):
        raise AppError(
            ErrorCode.BAD_REQUEST,
            "启动精判需要 job（结构化岗位）或 job_text（自由文本 JD）之一；"
            "图内不查库，岗位素材必须随请求提供",
            status_code=422,
            details={"fields": ["job", "job_text"]},
        )

    return get_agent_service().start(
        job_id=job_id,
        job=payload.job,
        job_text=payload.job_text,
        thread_id=payload.thread_id,
        limit=payload.limit,
        top_k_per_vector=payload.top_k_per_vector,
        chunks_per_candidate=payload.chunks_per_candidate,
        eval_top_n=payload.eval_top_n,
    )


@router.get("/match/sessions/{thread_id}", tags=["match"])
def session_endpoint(
    thread_id: str = Path(..., pattern=THREAD_ID_PATTERN, description="会话 ID"),
) -> dict[str, Any]:
    """查询会话状态与草稿报告（跨 HTTP 请求从 checkpoint 恢复）。"""
    return get_agent_service().get_session(thread_id)


@router.post("/match/review/{thread_id}", tags=["match"])
def review_endpoint(
    thread_id: str = Path(..., pattern=THREAD_ID_PATTERN, description="会话 ID"),
    payload: ReviewRequestModel = Body(...),
) -> dict[str, Any]:
    """提交人工决策：approve 定稿；re_evaluate 带反馈重评（≤ MATCH_MAX_RETRIES 次）。"""
    if payload.decision == "re_evaluate" and not (payload.feedback and payload.feedback.strip()):
        raise AppError(
            ErrorCode.BAD_REQUEST,
            "decision=re_evaluate 时必须提供非空 feedback",
            status_code=422,
            details={"field": "feedback"},
        )
    return get_agent_service().submit_review(
        thread_id,
        decision=payload.decision,
        feedback=payload.feedback,
    )


# ---------- 正式报告查询（P4，ADR-0006）----------
REPORT_ID_PATTERN = r"^rep-[a-z0-9]{8,24}$"


@router.get("/match/reports/{report_id}", tags=["match"])
def report_detail_endpoint(
    report_id: str = Path(..., pattern=REPORT_ID_PATTERN, description="报告 ID"),
) -> dict[str, Any]:
    """单条正式 MatchReport：分项得分 + 证据 + 总分（只读，来自独立业务库）。"""
    return get_report_service().get(report_id)


@router.get("/match/reports", tags=["match"])
def report_list_endpoint(
    job_id: str = Query(..., pattern=JOB_ID_PATTERN, description="按岗位过滤（必填）"),
    limit: int | None = Query(None, ge=1, le=100, description="返回条数，默认 REPORT_LIST_DEFAULT_LIMIT"),
) -> dict[str, Any]:
    """按岗位批量查询报告：按 approved_at 倒序，默认 20 条。"""
    return get_report_service().list_by_job(job_id, limit=limit)
