"""P5 演示前端 → FastAPI 的纯 HTTP 客户端。

原则：
- 这里**不实现任何业务规则**：召回、精判、审批、报告、评测口径都在后端；
- 只做三件事：拼请求、把后端的 `{"error": {...}}` 翻译成人话、给 UI 一份稳定的返回值；
- 不 import streamlit，单测可以直接打桩（见 tests/test_web_api_client.py）。
"""

from __future__ import annotations

import time
from typing import Any, Callable

import requests

from app.web.config import WebConfig


class ApiError(RuntimeError):
    """后端调用失败：携带 HTTP 状态、错误码与给人看的提示。"""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        code: str | None = None,
        details: dict[str, Any] | None = None,
        hint: str | None = None,
        url: str | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.code = code
        self.details = details or {}
        self.hint = hint
        self.url = url

    def __str__(self) -> str:  # pragma: no cover - 便于日志阅读
        prefix = f"[{self.status_code} {self.code}] " if self.status_code or self.code else ""
        return f"{prefix}{self.message}" + (f"（{self.hint}）" if self.hint else "")

    def user_text(self) -> str:
        text = self.message
        if self.hint:
            text += f"\n\n提示：{self.hint}"
        if self.details.get("violations"):
            first = self.details["violations"][:3]
            text += "\n\n契约违规：" + "；".join(str(v) for v in first)
        return text


# 后端错误码 → 演示场景下最可能的原因
_ERROR_HINTS: dict[str, str] = {
    "CONTRACT_VALIDATION_FAILED": "输入不满足契约。检查 JD 是否含公司名，或简历文本是否可解析。",
    "LLM_NOT_CONFIGURED": "后端没有可用 LLM：在项目根目录 .env 填 LLM_BASE_URL / LLM_API_KEY / LLM_MODEL。",
    "LLM_ALL_BACKENDS_FAILED": "所有 LLM 后端都失败了：确认 api.deepseek.com 可访问、Key 未过期。",
    "EMBEDDING_FAILED": "Embedding 调用失败：确认 Ollama 已启动（ollama serve）且已 pull bge-m3。",
    "EMBEDDING_DIM_MISMATCH": "Embedding 维度不是 1024：换回 bge-m3，或调整集合维度（需重建集合）。",
    "QDRANT_UNAVAILABLE": "Qdrant 连不上：先启动 qdrant.exe，并确认 .env 里的 QDRANT_URL 指向它（本地默认端口 6333）。",
    "REPORT_NOT_FOUND": "报告不存在：只有 approve 之后才会生成正式报告。",
    "SESSION_NOT_PAUSED": "会话不在待审状态：可能已审批过，刷新会话状态再操作。",
    "REPORT_BUILD_FAILED": "报告构建失败：看后端日志（报告契约校验未通过）。",
    "BAD_REQUEST": "请求参数不合法，检查必填项。",
}


# 401 的默认处理器：`cache.py` 里的 @st.cache_data 函数只拿得到 token 字符串，
# 没法逐层传回调，所以在入口启动时注册一个全局的。
_UNAUTHORIZED_HANDLER: Callable[[], None] | None = None


def set_unauthorized_handler(handler: Callable[[], None] | None) -> None:
    """入口调用：注入「token 过期」的统一处理（清会话 + 提示 + rerun）。"""
    global _UNAUTHORIZED_HANDLER
    _UNAUTHORIZED_HANDLER = handler


class MatchApi:
    """对 FastAPI 的最小封装；`session` 参数用于单测注入假传输层。

    P7：后端所有业务接口都要 Bearer token。token 来源优先级：
    构造参数 > WebConfig.api_token（环境变量 ATM_API_TOKEN）> 登录后由 `login()` 写入。
    P8：token 由 `token_provider` 每次请求现取；带 token 的请求返回 401 时调用
    `on_unauthorized`（或全局注册的那个），把用户送回登录页。
    """

    def __init__(
        self,
        base_url: str | None = None,
        *,
        timeout: float | None = None,
        session: requests.Session | None = None,
        config: WebConfig | None = None,
        public_base_url: str | None = None,
        token: str | None = None,
        token_provider: Callable[[], str] | None = None,
        on_unauthorized: Callable[[], None] | None = None,
    ) -> None:
        self.config = config or WebConfig.from_env()
        self.base_url = (base_url or self.config.api_base_url).rstrip("/")
        # 浏览器直接发起的请求（简历 PDF 的 iframe）要用浏览器能访问的地址：
        # 隧道/云端场景下服务端的 127.0.0.1 在访客机器上指向他自己，必然打不开。
        self.public_base_url = (
            public_base_url or (base_url and base_url.rstrip("/")) or self.config.public_api_base_url
        ).rstrip("/")
        self.timeout = float(timeout or self.config.api_timeout)
        self._session = session or requests.Session()
        # P8：每次请求都重新问一次「当前 token 是谁」，登录/退出后不用重建客户端
        self._token_provider = token_provider
        self._on_unauthorized = on_unauthorized
        self.token = (token or self.config.api_token or "").strip()

    # ---------- 鉴权 ----------
    @property
    def token(self) -> str:
        if self._token_provider is not None:
            try:
                provided = str(self._token_provider() or "").strip()
            except Exception:  # noqa: BLE001 - 会话没起来时不能让请求直接炸
                provided = ""
            if provided:
                return provided
        return self._token

    @token.setter
    def token(self, value: str) -> None:
        self._token = str(value or "").strip()

    @property
    def authed(self) -> bool:
        return bool(self.token)

    def _auth_headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"} if self.token else {}

    def login(self, username: str, password: str) -> dict[str, Any]:
        """登录并记住 token（失败抛 ApiError，不会留下半截状态）。"""
        body = self._request(
            "POST", "/auth/login", json={"username": username, "password": password}
        )
        token = str(body.get("access_token") or "")
        if not token:
            raise ApiError("后端没有返回 access_token", status_code=500, url=self._url("/auth/login"))
        self.token = token
        return body

    def me(self) -> dict[str, Any]:
        return self._request("GET", "/auth/me")

    def register(self, username: str, password: str, invite_code: str) -> dict[str, Any]:
        """凭邀请码注册（不需要 token）；成功后码即作废。"""
        return self._request(
            "POST",
            "/auth/register",
            json={"username": username, "password": password, "invite_code": invite_code},
        )

    def users(self) -> dict[str, Any]:
        return self._request("GET", "/users")

    def create_invitation(self, *, expires_in_days: int | None = None, count: int = 1) -> dict[str, Any]:
        body: dict[str, Any] = {"count": count}
        if expires_in_days:
            body["expires_in_days"] = expires_in_days
        return self._request("POST", "/invitations", json=body)

    def set_user_status(self, user_id: int, is_active: bool) -> dict[str, Any]:
        return self._request(
            "PATCH", f"/users/{user_id}/status", json={"is_active": is_active}
        )

    # ---------- P10 生命周期：改密 / 重置 / 改名 ----------
    def change_password(self, old_password: str, new_password: str) -> dict[str, Any]:
        """改自己的密码；成功后服务端把 token 版本 +1，这枚 token 已经废了。"""
        return self._request(
            "PATCH",
            "/auth/password",
            json={"old_password": old_password, "new_password": new_password},
        )

    def reset_user_password(self, user_id: int, new_password: str | None = None) -> dict[str, Any]:
        """管理员重置口令：不传新密码就由后端生成 8 位临时口令，明文在响应里。"""
        body: dict[str, Any] = {}
        if new_password:
            body["new_password"] = new_password
        return self._request("PATCH", f"/users/{user_id}/reset_password", json=body)

    def update_profile(self, user_id: int, display_name: str) -> dict[str, Any]:
        """改显示名（本人或管理员），`username` 不受影响。"""
        return self._request(
            "PATCH", f"/users/{user_id}/profile", json={"display_name": display_name}
        )

    # ---------- 传输层 ----------
    def _url(self, path: str) -> str:
        return f"{self.base_url}{path}"

    def _handle(self, resp: requests.Response, url: str) -> dict[str, Any]:
        try:
            payload = resp.json()
        except ValueError:
            payload = None
        if resp.status_code < 400:
            return payload if isinstance(payload, dict) else {"data": payload}

        error = (payload or {}).get("error") or {}
        code = error.get("code")
        message = error.get("message") or f"HTTP {resp.status_code}"
        return_error = ApiError(
            message,
            status_code=resp.status_code,
            code=code,
            details=error.get("details") or {},
            hint=_ERROR_HINTS.get(code or ""),
            url=url,
        )
        raise return_error

    def _request(self, method: str, path: str, *, timeout: float | None = None, **kwargs: Any) -> dict[str, Any]:
        url = self._url(path)
        headers = dict(kwargs.pop("headers", None) or {})
        headers.update(self._auth_headers())
        try:
            resp = self._session.request(
                method, url, timeout=timeout or self.timeout, headers=headers or None, **kwargs
            )
        except requests.Timeout as exc:
            raise ApiError(
                f"请求超时（>{timeout or self.timeout:.0f}s）：{method} {path}",
                hint="真实 LLM / bge-m3 首次加载较慢；可调大 ATM_WEB_TIMEOUT 或先手动预热。",
                url=url,
            ) from exc
        except requests.ConnectionError as exc:
            raise ApiError(
                f"连不上后端：{self.base_url}",
                hint="按 README「演示启动顺序」先起 Qdrant → Ollama → FastAPI（uvicorn app.main:app --port 8080）。",
                url=url,
            ) from exc
        except requests.RequestException as exc:  # pragma: no cover - 兜底
            raise ApiError(f"请求失败：{exc}", url=url) from exc
        # 401 且这次确实带了 token：说明 token 过期/被吊销。交给入口注入的处理器清会话 + 回登录页；
        # 没带 token 的 401（登录口令错）不算过期，照常把 ApiError 抛给表单显示。
        if resp.status_code == 401 and headers.get("Authorization"):
            handler = self._on_unauthorized or _UNAUTHORIZED_HANDLER
            if handler is not None:
                handler()
        return self._handle(resp, url)

    # ---------- 运维 / 状态 ----------
    def healthz(self, *, timeout: float = 5.0) -> dict[str, Any]:
        return self._request("GET", "/healthz", timeout=timeout)

    def qdrant_summary(self, *, timeout: float = 5.0) -> dict[str, Any]:
        """只读探针：集合列表 + 各集合 points。失败抛 ApiError，由页面降级展示。"""
        url = f"{self.config.qdrant_url}/collections"
        try:
            resp = self._session.request("GET", url, timeout=timeout)
        except requests.RequestException as exc:
            raise ApiError(
                f"Qdrant 连不上：{self.config.qdrant_url}",
                hint="启动 C:\\Users\\qianzhou\\qdrant\\qdrant.exe（或你本机路径）。",
                url=url,
            ) from exc
        if resp.status_code >= 400:
            raise ApiError(f"Qdrant 返回 HTTP {resp.status_code}", status_code=resp.status_code, url=url)
        try:
            names = [item.get("name") for item in (resp.json().get("result") or {}).get("collections", [])]
        except ValueError as exc:
            raise ApiError("Qdrant 返回了非 JSON 响应", url=url) from exc
        counts: dict[str, int | None] = {}
        for name in names:
            if not name:
                continue
            detail_url = f"{self.config.qdrant_url}/collections/{name}"
            try:
                detail = self._session.request("GET", detail_url, timeout=timeout).json()
                counts[name] = (detail.get("result") or {}).get("points_count")
            except (requests.RequestException, ValueError):  # pragma: no cover
                counts[name] = None
        return {"ok": True, "url": self.config.qdrant_url, "collections": counts}

    def ollama_status(self, *, timeout: float = 5.0) -> dict[str, Any]:
        url = f"{self.config.ollama_url}/api/tags"
        try:
            resp = self._session.request("GET", url, timeout=timeout)
        except requests.RequestException as exc:
            raise ApiError(
                f"Ollama 连不上：{self.config.ollama_url}",
                hint="运行 ollama serve；模型不存在时先 ollama pull bge-m3。",
                url=url,
            ) from exc
        if resp.status_code >= 400:
            raise ApiError(f"Ollama 返回 HTTP {resp.status_code}", status_code=resp.status_code, url=url)
        try:
            models = [m.get("name") for m in (resp.json().get("models") or [])]
        except ValueError as exc:
            raise ApiError("Ollama 返回了非 JSON 响应", url=url) from exc
        model = self.config.embedding_model
        installed = any(m and m.split(":")[0] == model for m in models)
        return {"ok": True, "url": self.config.ollama_url, "models": models, "model": model, "installed": installed}

    def embedding_probe(self, *, timeout: float | None = None) -> dict[str, Any]:
        """一次最小 embedding 调用，验证 /v1/embeddings 可用且维度正确。"""
        url = f"{self.config.ollama_url}/v1/embeddings"
        started = time.perf_counter()
        try:
            resp = self._session.request(
                "POST",
                url,
                json={"model": self.config.embedding_model, "input": ["链路自检"]},
                timeout=timeout or self.config.probe_timeout,
            )
        except requests.RequestException as exc:
            raise ApiError(f"Embedding 自检失败：{exc}", hint="确认 Ollama 已启动并加载 bge-m3。", url=url) from exc
        if resp.status_code >= 400:
            raise ApiError(
                f"Embedding 端点 HTTP {resp.status_code}",
                hint="Ollama 需要 0.3.6 及以上才提供 /v1/embeddings。",
                url=url,
            )
        data = resp.json().get("data") or []
        dims = [len(item.get("embedding") or []) for item in data]
        return {
            "ok": True,
            "dims": dims,
            "elapsed": round(time.perf_counter() - started, 2),
            "model": self.config.embedding_model,
        }

    # ---------- 摄取 ----------
    def ingest_resume(self, filename: str, content: bytes, *, timeout: float | None = None) -> dict[str, Any]:
        content_type = "application/pdf" if filename.lower().endswith(".pdf") else "application/octet-stream"
        return self._request(
            "POST",
            "/resumes/ingest",
            files={"file": (filename, content, content_type)},
            timeout=timeout,
        )

    def parse_job(self, job_text: str, job_id: str | None = None) -> dict[str, Any]:
        body: dict[str, Any] = {"job_text": job_text}
        if job_id:
            body["job_id"] = job_id
        return self._request("POST", "/jobs/parse", json=body)

    def ingest_job(self, job: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", "/jobs/ingest", json=job)

    def ingest_job_text(self, job_text: str, job_id: str | None = None) -> dict[str, Any]:
        body: dict[str, Any] = {"job_text": job_text}
        if job_id:
            body["job_id"] = job_id
        return self._request("POST", "/jobs/ingest", json=body)

    # ---------- 召回 / 精判 / 审批 / 报告 ----------
    def recall(
        self,
        *,
        job: dict[str, Any] | None = None,
        job_text: str | None = None,
        job_id: str | None = None,
        limit: int = 10,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"limit": limit}
        if job is not None:
            body["job"] = job
        if job_text:
            body["job_text"] = job_text
        if job_id:
            body["job_id"] = job_id
        return self._request("POST", "/match/recall", json=body)

    def analyze(
        self,
        job_id: str,
        *,
        job: dict[str, Any] | None = None,
        job_text: str | None = None,
        thread_id: str | None = None,
        limit: int | None = None,
        eval_top_n: int | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {}
        if job is not None:
            body["job"] = job
        if job_text:
            body["job_text"] = job_text
        if thread_id:
            body["thread_id"] = thread_id
        if limit:
            body["limit"] = limit
        if eval_top_n:
            body["eval_top_n"] = eval_top_n
        return self._request("POST", f"/match/analyze/{job_id}", json=body)

    def session(self, thread_id: str) -> dict[str, Any]:
        return self._request("GET", f"/match/sessions/{thread_id}")

    def review(self, thread_id: str, decision: str, feedback: str | None = None) -> dict[str, Any]:
        if decision not in {"approve", "re_evaluate"}:
            raise ValueError("decision 只能是 approve 或 re_evaluate（契约 review_request.schema.json）")
        body: dict[str, Any] = {"decision": decision}
        if feedback:
            body["feedback"] = feedback
        return self._request("POST", f"/match/review/{thread_id}", json=body)

    def report(self, report_id: str) -> dict[str, Any]:
        return self._request("GET", f"/match/reports/{report_id}")

    def reports(self, job_id: str, limit: int = 20) -> dict[str, Any]:
        return self._request("GET", "/match/reports", params={"job_id": job_id, "limit": limit})
    # ---------- 岗位目录 / 人才库（UI 改造新增，只读 + 人工备注）----------
    def jobs(self) -> dict[str, Any]:
        """岗位目录：首页岗位列表用。"""
        return self._request("GET", "/jobs")

    def job(self, job_id: str) -> dict[str, Any]:
        """单个岗位 + JD 原文：岗位二级页用。"""
        return self._request("GET", f"/jobs/{job_id}")

    def talent(self) -> dict[str, Any]:
        """人才库列表（姓名首字母排序，含评分与匹配度）。"""
        return self._request("GET", "/talent")

    def talent_detail(self, candidate_id: str) -> dict[str, Any]:
        """人才详情：LLM 判定明细 + 人工备注 + 简历原件元信息。"""
        return self._request("GET", f"/talent/{candidate_id}")

    def save_note(self, candidate_id: str, note: str) -> dict[str, Any]:
        """写入人工备注（一人一条，覆盖式）。"""
        return self._request("PUT", f"/talent/{candidate_id}/note", json={"note": note})

    def upload_resume(self, candidate_id: str, filename: str, content: bytes) -> dict[str, Any]:
        """补传简历原件：只存原始字节，不重新解析。"""
        files = {"file": (filename, content, "application/pdf")}
        return self._request("POST", f"/talent/{candidate_id}/resume", files=files)

    def resume_url(self, candidate_id: str) -> str:
        """给 iframe / 下载按钮用的原件地址。

        浏览器直接发起的 GET 带不了 Authorization 头，所以把 token 放 query
        （后端 `/talent/{id}/resume` 专门接受 `?token=`，见 app/auth/deps.py）。
        """
        url = f"{self.public_base_url}/talent/{candidate_id}/resume"
        return f"{url}?token={self.token}" if self.token else url

    def resume_bytes(self, candidate_id: str) -> bytes:
        """读取简历原件字节（供 st.pdf 在线预览）。"""
        url = self._url(f"/talent/{candidate_id}/resume")
        try:
            resp = self._session.get(url, timeout=self.timeout, headers=self._auth_headers() or None)
        except requests.RequestException as exc:
            raise ApiError(f"下载简历原件失败：{exc}", url=url) from exc
        if resp.status_code >= 400:
            try:
                payload = resp.json()
            except ValueError:
                payload = {}
            error = (payload or {}).get("error") or {}
            raise ApiError(
                error.get("message") or f"HTTP {resp.status_code}",
                status_code=resp.status_code,
                code=error.get("code"),
                hint=_ERROR_HINTS.get(error.get("code") or ""),
                url=url,
            )
        return resp.content
