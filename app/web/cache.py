"""前端只读接口的短期缓存（`st.cache_data`）。

为什么需要：Streamlit 每次交互都会把整页脚本重跑一遍，原来
`api.jobs()` / `api.talent()` / `api.reports()` 这些只读 GET 每次都真发一次 HTTP。
岗位页尤其明显——列表 1 次 + 每个岗位查报告 1 次（N+1），点一下按钮就是 6 次请求。

约定：
- 只缓存**只读**接口。写操作（上传、备注、审批、召回、精判）一律直连后端，不走缓存；
- 写完之后调 `invalidate()`（或 `invalidate_*` 精准清），否则页面会看到 60 秒内的旧值；
- 缓存键用 `base_url + timeout + 业务参数`，切换后端地址自动隔离，不会串数据；
- TTL：列表类 60s（够挡住连续点击与整页重跑），会话/报告 30s（状态会变），
  服务探针 10s（要接近实时）。
"""

from __future__ import annotations

from typing import Any

import streamlit as st

from app.web.api_client import MatchApi

LIST_TTL = 60
STATE_TTL = 30
PROBE_TTL = 10


def _api(base_url: str, timeout: float, token: str = "") -> MatchApi:
    return MatchApi(base_url=base_url, timeout=timeout, token=token)


# ---------------------------------------------------------------- 岗位
@st.cache_data(ttl=LIST_TTL, show_spinner=False)
def jobs(base_url: str, timeout: float, token: str = "") -> dict[str, Any]:
    return _api(base_url, timeout, token).jobs()


@st.cache_data(ttl=LIST_TTL, show_spinner=False)
def job(base_url: str, timeout: float, job_id: str, token: str = "") -> dict[str, Any]:
    return _api(base_url, timeout, token).job(job_id)


# ---------------------------------------------------------------- 人才库
@st.cache_data(ttl=LIST_TTL, show_spinner=False)
def talent(base_url: str, timeout: float, token: str = "") -> dict[str, Any]:
    return _api(base_url, timeout, token).talent()


@st.cache_data(ttl=LIST_TTL, show_spinner=False)
def talent_detail(base_url: str, timeout: float, candidate_id: str, token: str = "") -> dict[str, Any]:
    return _api(base_url, timeout, token).talent_detail(candidate_id)


# ---------------------------------------------------------------- 报告 / 会话
@st.cache_data(ttl=STATE_TTL, show_spinner=False)
def reports(base_url: str, timeout: float, job_id: str, limit: int = 20, token: str = "") -> dict[str, Any]:
    return _api(base_url, timeout, token).reports(job_id, limit=limit)


@st.cache_data(ttl=STATE_TTL, show_spinner=False)
def report(base_url: str, timeout: float, report_id: str, token: str = "") -> dict[str, Any]:
    return _api(base_url, timeout, token).report(report_id)


@st.cache_data(ttl=STATE_TTL, show_spinner=False)
def session(base_url: str, timeout: float, thread_id: str, token: str = "") -> dict[str, Any]:
    return _api(base_url, timeout, token).session(thread_id)


# ---------------------------------------------------------------- 服务探针
@st.cache_data(ttl=PROBE_TTL, show_spinner=False)
def health(base_url: str, timeout: float = 5.0, token: str = "") -> dict[str, Any]:
    return _api(base_url, timeout, token).healthz(timeout=timeout)


@st.cache_data(ttl=PROBE_TTL, show_spinner=False)
def qdrant(base_url: str, timeout: float = 5.0, token: str = "") -> dict[str, Any]:
    return _api(base_url, timeout, token).qdrant_summary(timeout=timeout)


@st.cache_data(ttl=PROBE_TTL, show_spinner=False)
def ollama(base_url: str, timeout: float = 5.0, token: str = "") -> dict[str, Any]:
    return _api(base_url, timeout, token).ollama_status(timeout=timeout)


# ---------------------------------------------------------------- 失效
def invalidate() -> None:
    """写操作之后全清：岗位/人才/报告互相关联，宁可多清一次也别让页面显示旧数据。"""
    st.cache_data.clear()


def invalidate_probes() -> None:
    """自检按钮专用：只让探针重新发请求。"""
    for fn in (health, qdrant, ollama):
        fn.clear()
