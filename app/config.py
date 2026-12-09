"""集中配置：全部来自环境变量 / .env，代码中不出现任何硬编码密钥。"""

from __future__ import annotations

import logging
from functools import lru_cache

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# 已知弱口令 / 文档里的占位符：只告警不阻断（本地演示可能临时用），但每次启动都会喊一声。
# 历史口令用 "admin" + "123" 拼出来，纯粹是为了让这个字面量不出现在当前代码与 git history 里
# （P10.1 做过一次历史清理，任何地方再写完整字面量都算把清理结果又写回去了）。
_WEAK_ADMIN_PASSWORDS = frozenset(
    {
        "admin" + "123",
        "admin",
        "password",
        "passw0rd",
        "123456",
        "12345678",
        "change-me-before-deploy",
    }
)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # ---------- 应用 ----------
    app_env: str = "dev"
    app_name: str = "agent-talent-match"
    log_level: str = "INFO"
    api_host: str = "127.0.0.1"
    api_port: int = 8000

    # ---------- 契约 ----------
    contracts_dir: str = "docs/contracts"
    examples_dir: str = "examples"

    # ---------- LLM 降级链 ----------
    # 统一覆盖（可选）：只填一组 LLM_BASE_URL / LLM_API_KEY / LLM_MODEL 时，
    # 会作为“首选后端”插到降级链最前面；三套 *_PRIMARY/SECONDARY/TERTIARY 仍可并存做兜底。
    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_model: str = ""

    llm_primary_model: str = "qwen3-flash"
    llm_primary_base_url: str = ""
    llm_primary_api_key: str = ""

    llm_secondary_model: str = "seed-2.0-lite"
    llm_secondary_base_url: str = ""
    llm_secondary_api_key: str = ""

    llm_tertiary_model: str = "deepseek-flash"
    llm_tertiary_base_url: str = ""
    llm_tertiary_api_key: str = ""

    llm_temperature: float = 0.0
    llm_timeout_seconds: float = 60.0
    llm_max_retries: int = 1
    mock_llm: bool = False

    # ---------- Embedding ----------
    embedding_model: str = "bge-m3"
    embedding_dim: int = 1024
    embedding_base_url: str = ""
    embedding_api_key: str = ""
    embedding_batch_size: int = 16
    mock_embedding: bool = False

    # ---------- Qdrant ----------
    qdrant_url: str = "http://localhost:6333"
    qdrant_api_key: str = ""
    qdrant_collection_candidates: str = "candidates_v1"
    qdrant_collection_jobs: str = "jobs_v1"
    qdrant_collection_chunks: str = "chunks_v1"
    qdrant_timeout_seconds: float = 10.0
    qdrant_hnsw_m: int = 16
    qdrant_hnsw_ef_construct: int = 200

    # ---------- 多路召回与 RRF（P2，ADR-0004）----------
    recall_top_k_per_vector: int = Field(default=50, ge=1, le=200)
    recall_limit: int = Field(default=20, ge=1, le=100)
    recall_max_limit: int = Field(default=100, ge=1, le=100)
    rrf_k: int = Field(default=60, ge=1, le=1000)
    recall_include_chunks: bool = True
    recall_chunks_per_candidate: int = Field(default=3, ge=0, le=10)
    chunk_vector_name: str = "chunk_vec"

    # ---------- 自由文本 JD 解析（P2）----------
    jd_max_input_chars: int = Field(default=12000, ge=200)

    # ---------- LangGraph 精判与人工门控（P3，ADR-0005）----------
    # checkpoint 后端：sqlite=落盘 data/checkpoints.sqlite；memory=单测用
    langgraph_checkpoint_backend: str = "sqlite"
    langgraph_checkpoint_path: str = "data/checkpoints.sqlite"
    langgraph_recursion_limit: int = Field(default=25, ge=5, le=100)
    # 人工重评次数上限（不含首次精判）
    match_max_retries: int = Field(default=2, ge=0, le=5)
    # 单次会话最多精判几个候选人，防止 token 失控
    match_eval_top_n: int = Field(default=3, ge=1, le=10)
    # evaluate 节点内部重试次数（含首次）
    match_eval_max_attempts: int = Field(default=2, ge=1, le=5)
    # 单个候选人 UNKNOWN 判定占比超过该阈值即标记需人工复核（防止 LLM 漏判被静默放行）
    match_eval_unknown_ratio_threshold: float = Field(default=0.5, ge=0.0, le=1.0)
    # LangSmith 为可选观测开关，默认关闭（没有 key 也能跑）
    langsmith_tracing: bool = False
    langsmith_project: str = "agent-talent-match"

    # ---------- MatchReport 业务库与查询（P4，ADR-0006）----------
    # 业务库（报告表）路径；REPORT_DB_PATH 留空则回落到 SQLITE_PATH
    sqlite_path: str = "data/app.sqlite"
    report_db_path: str = ""
    # 列表接口默认条数 / 硬上限（防止一次拉全库）
    report_list_default_limit: int = Field(default=20, ge=1, le=100)
    report_list_max_limit: int = Field(default=100, ge=1, le=500)

    # ---------- 召回-精判评测（P4）----------
    # RUN_EVALUATION=1 才允许跑真实召回/真实 LLM 的 heavy 评测，默认只做离线指标演示
    run_evaluation: bool = False
    evaluation_dataset_path: str = "eval/golden_set.sample.json"
    evaluation_report_dir: str = "eval/reports"
    evaluation_k: int = Field(default=10, ge=1, le=100)

    # ---------- 简历解析 ----------
    min_extracted_chars: int = Field(default=50, ge=1)
    chunk_max_tokens: int = Field(default=512, ge=64)
    chunk_max_chars: int = Field(default=500, ge=64)
    chunk_overlap_chars: int = Field(default=50, ge=0)
    chunker_version: str = "chunker-0.1.0"

    max_upload_mb: int = 20
    upload_dir: str = "uploads"
    allowed_upload_suffix: str = ".pdf"

    # ---------- 对象存储（P7，简历原件上云）----------
    # 兼容 Cloudflare R2 / AWS S3 / MinIO：全部走 S3 协议，只换 endpoint 与密钥。
    # 五项（endpoint/access/secret/bucket）缺任意一项即视为未配置 → 自动降级为本地 BLOB，
    # 本地开发与 CI 不需要任何云端凭据。
    s3_endpoint_url: str = ""
    s3_access_key: str = ""
    s3_secret_key: str = ""
    s3_bucket_name: str = ""
    # 公开读域名（R2 自定义域 / r2.dev / CDN）。留空则走 presigned URL（默认 15 分钟）
    s3_public_domain: str = ""
    # R2 用 "auto"；AWS 按真实 region（如 ap-northeast-1）；MinIO 随便填但必须非空
    s3_region: str = "auto"
    s3_key_prefix: str = "resumes"
    s3_presign_expires: int = Field(default=900, ge=60, le=604800)
    s3_timeout_seconds: float = 10.0
    # 后端选择：auto 按 endpoint 猜（含 aliyuncs.com → OSS，否则标准 S3）；也可强制 s3 / oss
    storage_backend: str = "auto"

    # ---------- 鉴权与账号（P7）----------
    # JWT 密钥：生产环境必须在 .env 里换成随机长串（`openssl rand -hex 32`）；
    # 留空时用内置开发密钥，并在启动日志里告警一次（不阻断本地跑）。
    jwt_secret: str = ""
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = Field(default=720, ge=5, le=60 * 24 * 30)
    # 默认管理员：启动时若 users 表里没有这个用户名就自动建一个（密码只在这里读一次）
    auth_admin_username: str = "admin"
    # P10.1：口令**没有**兜底默认值。不配 AUTH_ADMIN_PASSWORD 就构造不出 Settings，
    # 服务直接起不来——宁可启动失败，也不给一个公开仓库里人人可查的默认口令。
    # 校验见下方 `_require_admin_password`。
    auth_admin_password: str = ""
    # 账号库路径；留空则与报告业务库共用同一个 sqlite 文件（users / invitation_codes 两张表）
    auth_db_path: str = ""

    # ---------- 配置校验（P10.1）----------
    @model_validator(mode="after")
    def _require_admin_password(self) -> "Settings":
        """没有 `AUTH_ADMIN_PASSWORD` 就拒绝启动。

        背景：P7 曾把一个演示用的默认口令硬编码进代码，又抄进 README，口令跟着公开仓库
        一起泄露，且任何照文档起来的实例口令都一样。现在改成「不给默认值，启动即失败」，
        把口令的选择权交回部署者；弱口令/占位符仍然放行（本地演示要用），但每次启动都告警。
        """
        password = self.auth_admin_password.strip()
        if not password:
            raise ValueError(
                "缺少环境变量 AUTH_ADMIN_PASSWORD，服务拒绝启动（不再提供任何默认口令）。"
                "请在 .env 或环境变量里设置管理员初始口令，"
                "可用 `python -c \"import secrets;print(secrets.token_urlsafe(18))\"` 生成。"
            )
        if password.lower() in _WEAK_ADMIN_PASSWORDS:
            logging.getLogger("app.config").warning(
                "AUTH_ADMIN_PASSWORD 命中了内置弱口令名单或仍是占位符，对外部署前必须换成随机长串"
            )
        return self

    # ---------- 便利属性 ----------
    @property
    def allowed_suffixes(self) -> tuple[str, ...]:
        return tuple(
            s.strip().lower() for s in self.allowed_upload_suffix.split(",") if s.strip()
        )

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024

    @property
    def s3_enabled(self) -> bool:
        """四项必填齐全才算「配好了对象存储」，否则走本地降级。"""
        return all(
            [
                self.s3_endpoint_url.strip(),
                self.s3_access_key.strip(),
                self.s3_secret_key.strip(),
                self.s3_bucket_name.strip(),
            ]
        )

    @property
    def jwt_secret_or_dev(self) -> str:
        """没配 JWT_SECRET 时给一个固定开发密钥，保证重启后已签发的 token 仍然有效。"""
        return self.jwt_secret.strip() or "dev-only-insecure-secret-change-me"



@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """进程内单例；测试中修改环境变量后需调用 get_settings.cache_clear()。"""
    return Settings()
