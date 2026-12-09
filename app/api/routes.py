"""HTTP 层（P1 摄取 + P2 召回 + P3 精判会话 + P4 报告查询）。

P4 边界：只新增报告查询与 approve 落库；打分逻辑在 app/report/scoring.py（纯函数），
对外不提供改分、改证据、重算报告等写接口。
"""

from __future__ import annotations

import hashlib
import logging
from functools import lru_cache
from typing import Any

from fastapi import APIRouter, Body, Depends, File, Path, Query, Response, UploadFile
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from app import __version__
from app.agent.service import MatchAgentService
from app.auth.deps import get_current_user, get_current_user_allow_query_token
from app.config import get_settings
from app.contracts import validate_recall_request, validate_recall_response
from app.errors import AppError, ErrorCode
from app.ingest.evidence import verify_evidence
from app.ingest.pipeline import IngestPipeline
from app.match.recall import RecallService
from app.report.service import ReportService
from app.report.store import resolve_db_path
from app.storage import StorageError, get_storage
from app.talent.catalog import QdrantCatalog, sync_profiles
from app.talent.roster import build_rows, group_by_initial, latest_scores, profile_from_payload
from app.talent.store import TalentStore

logger = logging.getLogger(__name__)
router = APIRouter()

# P7 鉴权分层：
# - router：公开端点（/healthz）；
# - protected：所有业务端点（简历 / 岗位 / 召回 / 精判 / 报告 / 人才库 / 证据），统一要登录；
# - browser：浏览器直接 GET 的端点（简历原件 302），除请求头外还接受 ?token=。
protected = APIRouter(dependencies=[Depends(get_current_user)])
browser = APIRouter(dependencies=[Depends(get_current_user_allow_query_token)])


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
@protected.post("/resumes/parse", tags=["ingest"])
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


@protected.post("/resumes/ingest", tags=["ingest"])
async def ingest_resume_endpoint(file: UploadFile = File(...)) -> dict[str, Any]:
    """解析 + 多路向量化 + 原文分块，写入 Qdrant；顺带把原件与档案落到人才库。

    原件（P7）：先传对象存储拿 object_key；上云失败或未配置 S3_* 时降级存本地 BLOB，
    解析与 Qdrant 入库逻辑完全不受影响。
    """
    data = await _read_upload(file)
    filename = file.filename or "resume.pdf"
    result = get_pipeline().ingest_resume(data, filename)
    _save_talent_record(result["candidate_id"], data, filename)
    return result


# ---------- 岗位摄取 ----------
class JobTextRequest(BaseModel):
    job_text: str = Field(..., min_length=20, max_length=20000, description="原始 JD 文本")
    job_id: str | None = Field(
        None, pattern=r"^job-[A-Za-z0-9_-]{1,48}$", description="可选；缺省按内容哈希生成"
    )


def _looks_like_job(body: dict[str, Any]) -> bool:
    return {"job_id", "basic", "requirements"} <= set(body.keys())


@protected.post("/jobs/parse", tags=["ingest"])
def parse_job_endpoint(payload: JobTextRequest) -> dict[str, Any]:
    """自由文本 JD → 结构化 job JSON（不写库，便于先看解析质量）。"""
    job = get_pipeline().parse_job_text(payload.job_text, job_id=payload.job_id)
    return {"job_id": job["job_id"], "parsed_from_text": True, "job": job}


@protected.post("/jobs/ingest", tags=["ingest"])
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


@protected.post("/match/recall", tags=["match"])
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


@protected.post("/evidence/verify", tags=["evidence"])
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


@protected.post("/match/analyze/{job_id}", tags=["match"])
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


@protected.get("/match/sessions/{thread_id}", tags=["match"])
def session_endpoint(
    thread_id: str = Path(..., pattern=THREAD_ID_PATTERN, description="会话 ID"),
) -> dict[str, Any]:
    """查询会话状态与草稿报告（跨 HTTP 请求从 checkpoint 恢复）。"""
    return get_agent_service().get_session(thread_id)


@protected.post("/match/review/{thread_id}", tags=["match"])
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


@protected.get("/match/reports/{report_id}", tags=["match"])
def report_detail_endpoint(
    report_id: str = Path(..., pattern=REPORT_ID_PATTERN, description="报告 ID"),
) -> dict[str, Any]:
    """单条正式 MatchReport：分项得分 + 证据 + 总分（只读，来自独立业务库）。"""
    return get_report_service().get(report_id)


@protected.get("/match/reports", tags=["match"])
def report_list_endpoint(
    job_id: str = Query(..., pattern=JOB_ID_PATTERN, description="按岗位过滤（必填）"),
    limit: int | None = Query(None, ge=1, le=100, description="返回条数，默认 REPORT_LIST_DEFAULT_LIMIT"),
) -> dict[str, Any]:
    """按岗位批量查询报告：按 approved_at 倒序，默认 20 条。"""
    return get_report_service().list_by_job(job_id, limit=limit)

# ---------- 人才库与岗位目录（UI 改造新增，只读 + 人工备注）----------
CANDIDATE_ID_PATTERN = r"^cand-[a-z0-9]{8,24}$"


@lru_cache(maxsize=1)
def get_talent_store() -> TalentStore:
    """人才档案 / 简历原件 / 备注库；测试中 monkeypatch 本函数注入临时 sqlite。"""
    return TalentStore(resolve_db_path())


@lru_cache(maxsize=1)
def get_catalog() -> QdrantCatalog:
    """Qdrant 目录读取；测试中 monkeypatch 本函数即可脱离真实向量库。"""
    return QdrantCatalog()


def _persist_resume(
    candidate_id: str,
    data: bytes,
    filename: str,
    *,
    content_type: str = "application/pdf",
) -> dict[str, Any]:
    """把简历原件落到「云端优先、本地兜底」。

    优先级：S3 上传成功 → 只存 object_key（BLOB 清空）；
    没配 S3_* 或上传抛 StorageError → 存本地 BLOB，行为与 P6 完全一致。
    """
    store = get_talent_store()
    storage = get_storage()
    if storage is not None:
        try:
            stored = storage.upload_file(data, filename, content_type=content_type)
            return store.save_resume_ref(
                candidate_id,
                filename=filename,
                content_type=content_type,
                size_bytes=len(data),
                sha256=hashlib.sha256(data).hexdigest(),
                object_key=stored.key,
                public_url=stored.public_url,
                storage_backend=stored.backend,
            )
        except StorageError as exc:
            logger.warning("简历上云失败，降级为本地 BLOB（%s）：%s", candidate_id, exc)
    return store.save_resume(candidate_id, data, filename=filename, content_type=content_type)


def _save_talent_record(candidate_id: str, data: bytes, filename: str) -> None:
    """摄取成功后落人才档案与 PDF 原件；失败只记日志，不影响摄取结果。"""
    store = get_talent_store()
    _persist_resume(candidate_id, data, filename)
    try:
        catalog = get_catalog()
        payload = next(
            (item for item in catalog.candidate_points() if item.get("doc_id") == candidate_id),
            None,
        )
        text = catalog.resume_text(candidate_id, limit=1)
        profile = profile_from_payload(payload or {"doc_id": candidate_id}, text)
        profile["source_file"] = profile.get("source_file") or filename
        store.upsert_profile(profile)
    except Exception:  # noqa: BLE001 - 建档失败不阻断摄取主链路
        logger.warning("人才档案落库失败：%s", candidate_id, exc_info=True)


@protected.get("/jobs", tags=["talent"])
def jobs_endpoint() -> dict[str, Any]:
    """岗位目录：给首页岗位列表用（只读 Qdrant 岗位集合）。"""
    jobs = get_catalog().job_options()
    return {"jobs": jobs, "count": len(jobs)}


@protected.get("/jobs/{job_id}", tags=["talent"])
def job_detail_endpoint(job_id: str = Path(..., pattern=JOB_ID_PATTERN)) -> dict[str, Any]:
    """单个岗位：结构化字段 + 入库原文（JD 二级页用）。"""
    catalog = get_catalog()
    job = next((item for item in catalog.job_options() if item.get("job_id") == job_id), None)
    if job is None:
        raise AppError(
            ErrorCode.TALENT_NOT_FOUND,
            f"岗位不存在：{job_id}",
            status_code=404,
        )
    job["text"] = catalog.job_text(job_id)
    return {"job": job}


def _report_candidate_detail(report_id: str | None, candidate_id: str) -> dict[str, Any] | None:
    if not report_id:
        return None
    try:
        report = get_report_service().get(report_id)
    except AppError:
        return None
    for candidate in report.get("candidates") or []:
        if candidate.get("candidate_id") == candidate_id:
            detail = dict(candidate)
            detail["report_id"] = report.get("report_id")
            detail["job_id"] = report.get("job_id")
            detail["job_snapshot"] = report.get("job_snapshot")
            detail["approval_status"] = report.get("approval_status")
            detail["created_at"] = report.get("created_at")
            return detail
    return None


@protected.get("/talent", tags=["talent"])
def talent_list_endpoint() -> dict[str, Any]:
    """人才库列表：姓名首字母排序，附投递岗位、校招/社招、性别、LLM 评分与匹配度。"""
    store = get_talent_store()
    catalog_error = ""
    try:
        sync_profiles(store, get_catalog())
    except Exception as exc:  # noqa: BLE001 - 向量库不可达时退化为本地档案
        catalog_error = f"Qdrant 不可达，仅展示本地档案：{exc}"
        logger.warning("人才库同步失败，退化为本地档案", exc_info=True)

    job_titles: dict[str, str] = {}
    try:
        job_titles = {item["job_id"]: item["title"] for item in get_catalog().job_options()}
    except Exception:  # noqa: BLE001 - 岗位标题缺失时退化为 job_id
        logger.warning("岗位标题读取失败", exc_info=True)

    reports = get_report_service().store.list_all(limit=500)
    rows = build_rows(store.list_profiles(), latest_scores(reports), job_titles, store.notes())
    return {
        "candidates": rows,
        "count": len(rows),
        "groups": [{"initial": key, "count": len(items)} for key, items in group_by_initial(rows)],
        "warning": catalog_error,
    }


@protected.get("/talent/{candidate_id}", tags=["talent"])
def talent_detail_endpoint(candidate_id: str = Path(..., pattern=CANDIDATE_ID_PATTERN)) -> dict[str, Any]:
    """人才详情：档案 + 最近一次 LLM 判定明细 + 人工备注 + 原件元信息。"""
    store = get_talent_store()
    profile = store.get_profile(candidate_id)
    if profile is None:
        # 直接命中详情链接（未先开列表）时，先按需补一次档再判断
        try:
            sync_profiles(store, get_catalog())
        except Exception:  # noqa: BLE001 - 向量库不可达时按 404 处理
            logger.warning("详情补档失败：%s", candidate_id, exc_info=True)
        profile = store.get_profile(candidate_id)
    if profile is None:
        raise AppError(
            ErrorCode.TALENT_NOT_FOUND,
            f"人才库中没有该候选人：{candidate_id}",
            status_code=404,
        )
    reports = get_report_service().store.list_all(limit=500)
    score = latest_scores(reports).get(candidate_id) or {}
    return {
        "candidate": profile,
        "score": score,
        "report_detail": _report_candidate_detail(score.get("report_id"), candidate_id),
        "note": store.get_note(candidate_id) or {"candidate_id": candidate_id, "note": "", "updated_at": ""},
        "resume": store.resume_meta(candidate_id),
    }


class NoteRequest(BaseModel):
    note: str = Field(default="", max_length=4000, description="HR 人工备注")


@protected.put("/talent/{candidate_id}/note", tags=["talent"])
def talent_note_endpoint(
    payload: NoteRequest,
    candidate_id: str = Path(..., pattern=CANDIDATE_ID_PATTERN),
) -> dict[str, Any]:
    """写入人工备注（一人一条，后写覆盖）。"""
    return get_talent_store().set_note(candidate_id, payload.note)


@protected.post("/talent/{candidate_id}/resume", tags=["talent"])
async def talent_resume_upload_endpoint(
    file: UploadFile = File(...),
    candidate_id: str = Path(..., pattern=CANDIDATE_ID_PATTERN),
) -> dict[str, Any]:
    """补传简历原件（历史数据未入库时用），只存原件，不重新解析。

    与摄取同一条落库路径：能上云就上云，上不去才写本地 BLOB。
    """
    data = await _read_upload(file)
    return _persist_resume(
        candidate_id,
        data,
        file.filename or "resume.pdf",
        content_type=file.content_type or "application/pdf",
    )


@browser.get("/talent/{candidate_id}/resume", tags=["talent"])
def talent_resume_endpoint(candidate_id: str = Path(..., pattern=CANDIDATE_ID_PATTERN)) -> Response:
    """简历原件：云端形态返回 302 跳到对象存储，本地形态仍直接回流。

    鉴权（P7）：checked by `get_current_user_allow_query_token`，因为这个端点由浏览器
    直接 GET（iframe / 下载按钮），带不了自定义请求头，所以额外接受 `?token=`。

    - 有 object_key 且有公开域名 → 302 到公开地址（永久、最省事）；
    - 有 object_key 但没公开域名 → 302 到现场生成的 presigned URL（15 分钟）；
    - 没 object_key（未上云 / 老数据）→ 保持原行为，从 sqlite BLOB inline 返回。
    """
    record = get_talent_store().get_resume(candidate_id)
    if record is None:
        raise AppError(
            ErrorCode.TALENT_NOT_FOUND,
            f"该候选人还没有入库的简历原件：{candidate_id}",
            status_code=404,
        )

    object_key = record.get("object_key") or ""
    if object_key:
        target = record.get("public_url") or ""
        if not target:
            storage = get_storage()
            if storage is not None:
                try:
                    target = storage.generate_presigned_url(object_key)
                except StorageError as exc:
                    logger.warning("presign 失败（%s）：%s", candidate_id, exc)
        if target:
            # 302 而不是 307：浏览器对 iframe 里的 GET 重定向一律跟随
            return RedirectResponse(target, status_code=302, headers={"Cache-Control": "private, max-age=60"})
        raise AppError(
            ErrorCode.STORAGE_UNAVAILABLE,
            f"简历在对象存储里，但当前无法生成访问地址：{candidate_id}",
            status_code=503,
        )

    return Response(
        content=record["content"],
        media_type=record.get("content_type") or "application/pdf",
        headers={"Content-Disposition": f'inline; filename="{record.get("filename") or "resume.pdf"}"'},
    )


# 路由组挂载：公开 / 需登录 / 浏览器直连（允许 ?token=）
router.include_router(protected)
router.include_router(browser)
