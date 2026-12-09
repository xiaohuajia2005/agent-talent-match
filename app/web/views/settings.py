"""设置（末页）：技术栈、LLM/Embedding 配置、链路状态与连接设置。

首页只放业务信息，运维与配置类内容统一收在这里。
"""

from __future__ import annotations

import streamlit as st

from app.web.api_client import ApiError, MatchApi
from app.web.cache import health as cached_health
from app.web.cache import ollama as cached_ollama
from app.web.cache import qdrant as cached_qdrant
from app.web.components import chips, kpis, page_head, panel_html, section
from app.web.config import WebConfig

STACK = (
    ("FastAPI", "HTTP 契约层，SQLModel/Pydantic 校验"),
    ("Qdrant", "多路命名向量召回 + 硬过滤下推"),
    ("LangGraph", "有状态 Agent 与 HITL 审批闸门"),
    ("bge-m3 / Ollama", "1024 维 embedding，本地推理"),
    ("Streamlit", "演示前端（本页面所在进程）"),
    ("pytest + GitHub Actions", "契约、单测与 CI 门禁"),
)


def _status_line(ok: bool, text: str, detail: str = "") -> str:
    tone = "var(--ok)" if ok else "var(--bad)"
    detail_html = f'<span class="atm-hint"> · {detail}</span>' if detail else ""
    return f'<div class="atm-line"><span class="atm-dot" style="background:{tone}"></span>{text}{detail_html}</div>'


def _render_accounts(api: MatchApi) -> None:
    """账号管理：仅 admin 可用；user 角色这里只显示一行说明。"""
    user = st.session_state.get("api_user") or {}
    if not user:
        try:
            user = api.me().get("user") or {}
            st.session_state["api_user"] = user
        except ApiError:
            user = {}

    if user.get("role") != "admin":
        section("账号与邀请码")
        st.caption(
            f"当前账号 {user.get('username') or '未知'}（{user.get('role') or 'user'}）："
            "只有管理员能生成邀请码、查看用户与停用账号。"
        )
        return

    section("账号与邀请码")
    left, right = st.columns([1.15, 1])
    with left:
        if st.button("刷新用户列表", key="users-refresh"):
            st.session_state.pop("users_cache", None)
        users = st.session_state.get("users_cache")
        if users is None:
            try:
                users = api.users().get("users") or []
                st.session_state["users_cache"] = users
            except ApiError as exc:
                st.error(exc.user_text())
                users = []
        for item in users:
            row, action = st.columns([4, 1])
            row.markdown(
                f"**{item.get('username')}** · {item.get('role')}"
                f" · {'在用' if item.get('is_active') else '已停用'}"
            )
            if item.get("id") == user.get("id"):
                action.caption("当前账号")
                continue
            if action.button("停用" if item.get("is_active") else "启用", key=f"user-toggle-{item['id']}"):
                try:
                    api.set_user_status(int(item["id"]), not item.get("is_active"))
                except ApiError as exc:
                    st.error(exc.user_text())
                else:
                    st.session_state.pop("users_cache", None)
                    st.rerun()

    with right:
        st.caption("邀请码：一次有效，注册成功后立刻作废。")
        days = st.number_input("有效期（天，0 = 永不过期）", min_value=0, max_value=365, value=7)
        if st.button("生成邀请码", type="primary"):
            try:
                body = api.create_invitation(
                    expires_in_days=int(days) or None, count=1
                )
            except ApiError as exc:
                st.error(exc.user_text())
            else:
                code = body["invitations"][0]["code"]
                st.session_state["new_invite"] = code
                st.success(f"已生成：{code}")
        if code := st.session_state.get("new_invite"):
            st.code(code, language=None)


def render(api: MatchApi, config: WebConfig) -> None:
    page_head("设置", "技术栈、模型配置与链路诊断；首页不再堆配置信息。")

    # ---------- 链路状态 ----------
    section("链路状态")
    health = None
    try:
        health = cached_health(api.base_url, token=api.token)
    except ApiError as exc:
        st.error(exc.user_text())

    lines = [_status_line(bool(health), "FastAPI" + (f" · v{health.get('version')}" if health else ""), "" if health else "离线")]
    try:
        summary = cached_qdrant(api.base_url, token=api.token)
        collections = summary.get("collections") or {}
        lines.append(_status_line(True, "Qdrant", f"{len(collections)} 个集合"))
    except ApiError as exc:
        lines.append(_status_line(False, "Qdrant", exc.message[:60]))
        collections = []

    try:
        ollama = cached_ollama(api.base_url, token=api.token)
        model = ollama.get("model") or config.embedding_model or "bge-m3"
        installed = "已安装" if ollama.get("installed") else "未安装"
        lines.append(_status_line(bool(ollama.get("ok")), "Ollama / Embedding", f"{model} · {installed}"))
    except ApiError as exc:
        lines.append(_status_line(False, "Ollama / Embedding", exc.message[:60]))

    st.markdown(panel_html("", "".join(lines)), unsafe_allow_html=True)

    if collections:
        rows = "".join(
            f'<div class="atm-line">{name} · {points} 点</div>'
            for name, points in collections.items()
        )
        st.markdown(panel_html("向量集合", rows), unsafe_allow_html=True)

    # ---------- 模型配置 ----------
    section("LLM / Embedding 配置")
    left, right = st.columns(2)
    with left:
        mock_llm = "是" if (health or {}).get("mock_llm") else "否"
        mock_emb = "是" if (health or {}).get("mock_embedding") else "否"
        st.markdown(
            panel_html(
                "模型开关",
                f'<div class="atm-line">Mock LLM：{mock_llm}</div>'
                f'<div class="atm-line">Mock Embedding：{mock_emb}</div>'
                f'<div class="atm-line">Embedding 模型：{config.embedding_model}</div>',
            ),
            unsafe_allow_html=True,
        )
    with right:
        kpis(
            [
                (config.api_base_url.replace("http://", "").replace("https://", ""), "后端地址"),
                (config.public_api_base_url.replace("http://", "").replace("https://", ""), "浏览器侧地址"),
            ]
        )
        st.caption(
            "密钥只从 .env / secrets 读取，前端不显示、不落库；"
            "地址来自 ATM_API_BASE_URL 与 ATM_PUBLIC_API_BASE_URL，改后重启前端。"
        )

    # ---------- 账号与邀请码（P7，仅管理员可见）----------
    _render_accounts(api)

    # ---------- 技术栈 ----------
    section("技术栈")
    chips([(name, "info") for name, _desc in STACK])
    st.markdown(
        panel_html(
            "",
            "".join(
                f'<div class="atm-line"><b>{name}</b> · {desc}</div>' for name, desc in STACK
            ),
        ),
        unsafe_allow_html=True,
    )

    # ---------- 连接设置 ----------
    section("连接与上下文")
    api_base = st.text_input(
        "FastAPI 地址",
        value=st.session_state.get("api_base_url", config.api_base_url),
        help="前端所有请求都打这个地址；改完立即生效。公网演示请用 ATM_PUBLIC_API_BASE_URL 统一注入。",
    )
    st.session_state["api_base_url"] = (api_base or "").rstrip("/") or config.api_base_url

    col1, col2 = st.columns([1, 1])
    with col1:
        if st.button("恢复默认地址"):
            st.session_state.pop("api_base_url", None)
            st.rerun()
    with col2:
        if st.button("清空当前演示上下文"):
            for key in [
                "job_id",
                "job_view",
                "active_job_id",
                "parsed_job",
                "recall",
                "thread_id",
                "session",
                "report",
                "report_id",
                "last_ingest",
                "talent_cid",
                "jd_text",
            ]:
                st.session_state.pop(key, None)
            st.rerun()

    with st.expander("启动顺序与常见故障"):
        st.markdown(
            "1. 启动 Ollama 并 `ollama pull bge-m3`\n"
            "2. 启动 Qdrant（`.env` 里的 `QDRANT_URL`）\n"
            "3. 启动后端：`uvicorn app.main:app --host 0.0.0.0 --port 8080`\n"
            "4. 启动前端：`./run_web.ps1`（监听 0.0.0.0，本机与局域网都能开）\n"
            "5. 要公网链接：另开窗口跑 `./scripts/share_public.ps1`，用输出的 https 地址分享\n\n"
            "链路红了优先看：`.env` 里的 `QDRANT_URL` / `EMBEDDING_BASE_URL` 是否与上面一致；"
            "前端侧地址看环境变量 `ATM_API_BASE_URL` / `ATM_PUBLIC_API_BASE_URL`。"
        )
