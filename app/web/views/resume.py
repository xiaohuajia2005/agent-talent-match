"""简历上传页：一份 PDF → 解析 + 多路向量化 + 原文分块 → 写入人才库。"""

from __future__ import annotations

import streamlit as st

from app.web.api_client import ApiError, MatchApi
from app.web.cache import invalidate as invalidate_cache
from app.web.components import page, section
from app.web.config import WebConfig
from app.web.display import safe_json
from app.web.progress import run_with_status, stage


def render(api: MatchApi, config: WebConfig) -> None:
    page(
        "简历上传",
        "上传即新增人才库存量：解析成结构化候选人 → 4 路向量化 → 切分原文片段，供后续召回与证据回查。",
        "Step 1 · 入库",
        step="upload",
        done=(),
    )

    left, right = st.columns([3, 2])
    with left:
        uploaded = st.file_uploader("选择简历文件（PDF）", type=["pdf"])
        if uploaded is None and not st.session_state.get("last_ingest"):
            st.markdown(
                '<div class="atm-hint">还没有选择文件：先上传一份 PDF，再点「解析并入库」。'
                "样例简历在 <code>samples/live/</code> 下。</div>",
                unsafe_allow_html=True,
            )
        if uploaded is not None:
            content = uploaded.getvalue()
            st.markdown(
                f'<div class="atm-hint">已选择 {uploaded.name} · {len(content) / 1024:.1f} KB</div>',
                unsafe_allow_html=True,
            )
            if st.button("解析并入库", type="primary", disabled=not content):
                with st.status(f"解析并入库：{uploaded.name}", expanded=True) as status:
                    stage(status, "① 上传 PDF → 文本抽取 + 契约校验")
                    stage(status, "② 4 路向量化（bge-m3）→ 写入 candidates_v1")
                    stage(status, "③ 原文切块 → 写入 chunks_v1（证据回查用）")
                    try:
                        result = run_with_status(
                            status,
                            lambda: api.ingest_resume(uploaded.name, content),
                            label="正在解析 + 向量化 + 入库",
                        )
                        st.session_state["last_ingest"] = {"file": uploaded.name, "result": result}
                        invalidate_cache()  # 人才库/岗位页缓存要看到这份新简历
                        status.update(
                            label=f"入库成功：{result.get('candidate_id')}",
                            state="complete",
                            expanded=False,
                        )
                    except ApiError as exc:
                        status.update(label="入库失败", state="error", expanded=True)
                        st.error(exc.user_text())
    with right:
        section("这一步产出了什么")
        st.markdown(
            "- `candidates_v1`：候选人的 4 路语义向量（画像 / 技能 / 项目 / 全文）\n"
            "- `chunks_v1`：原文分块，精判时用来做证据引用与回查\n"
            "- 解析结果会过契约校验，字段缺失会被拦下"
        )

    last = st.session_state.get("last_ingest")
    if last:
        result = last["result"]
        st.divider()
        section("入库结果", f"文件：{last['file']}")
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("候选人 ID", result.get("candidate_id") or "—")
        c2.metric("写入向量点", result.get("points_indexed"))
        c3.metric("原文分块", result.get("chunks_indexed"))
        c4.metric("文本长度", f"{result.get('text_chars')} 字符")
        st.caption("命名向量：" + "、".join(result.get("named_vectors") or []) + f"（集合 {result.get('collection')}）")

        with st.expander("原始响应 JSON", expanded=False):
            st.code(safe_json(result), language="json")

        if st.button("下一步：录入 JD 并检索人才库 →", type="primary"):
            st.session_state["page"] = "JD 录入 & 人才库检索"
            st.rerun()

    with st.expander("上传失败常见原因", expanded=False):
        st.markdown(
            "- `CONTRACT_VALIDATION_FAILED`：PDF 文本层质量差，抽取不出必填字段（城市 / 学历等）\n"
            "- `EMBEDDING_FAILED`：Ollama 未启动或 bge-m3 未加载\n"
            "- `QDRANT_UNAVAILABLE`：Qdrant 未启动"
        )
