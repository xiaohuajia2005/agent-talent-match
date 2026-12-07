"""简历上传页：上传 PDF → `/resumes/ingest`（解析 + 多路向量化 + 原文分块）→ 展示入库结果。"""

from __future__ import annotations

import streamlit as st

from app.web.api_client import ApiError, MatchApi
from app.web.config import WebConfig
from app.web.display import safe_json


def render(api: MatchApi, config: WebConfig) -> None:
    st.title("📄 简历上传")
    st.caption("一份 PDF 会同时写入 `candidates_v1`（候选人多路向量）与 `chunks_v1`（原文片段，供证据回查）。")

    uploaded = st.file_uploader("选择简历文件（PDF）", type=["pdf"])
    if uploaded is not None:
        content = uploaded.getvalue()
        st.info(f"已选择：{uploaded.name}（{len(content) / 1024:.1f} KB）")

        col_a, col_b = st.columns([1, 2])
        with col_a:
            run = st.button("解析并入库", type="primary", disabled=not content)
        with col_b:
            st.caption("真实模式下这一步会调用 1 次 LLM 解析 + 多路 embedding，约 20–60s。")

        if run:
            with st.spinner(f"正在解析 {uploaded.name} …"):
                try:
                    result = api.ingest_resume(uploaded.name, content)
                except ApiError as exc:
                    st.error(exc.user_text())
                    result = None
            if result:
                st.session_state["last_ingest"] = {"file": uploaded.name, "result": result}
                st.success(f"入库成功：{result.get('candidate_id')}")

    last = st.session_state.get("last_ingest")
    if last:
        result = last["result"]
        st.subheader("入库结果")
        col1, col2, col3, col4 = st.columns(4)
        col1.metric("候选人 ID", result.get("candidate_id") or "—")
        col2.metric("候选人数点", result.get("points_indexed"))
        col3.metric("原文分块", result.get("chunks_indexed"))
        col4.metric("文本长度", f"{result.get('text_chars')} 字符")
        st.caption("命名向量：" + "、".join(result.get("named_vectors") or []) + f"（集合 {result.get('collection')}）")

        with st.expander("原始响应 JSON"):
            st.code(safe_json(result), language="json")

        if st.button("带着这份简历去录入 JD →"):
            st.session_state["page"] = "JD 录入与召回"
            st.rerun()

    st.divider()
    st.markdown(
        """
**常见失败原因**

- `CONTRACT_VALIDATION_FAILED`：LLM 抽取的字段不满足契约（例如 PDF 文本层乱码、缺公司名/学校名）。
  解析层已对 `claims[].evidences` 做兜底，但 `basic` 字段仍要求非空。
- `EMBEDDING_FAILED`：Ollama 未启动或 bge-m3 未加载。
- `QDRANT_UNAVAILABLE`：`qdrant.exe` 没起。
        """
    )
    st.caption(f"演示环境：API {config.api_base_url} / Embedding {config.ollama_url} / Qdrant {config.qdrant_url}")
