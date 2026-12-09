"""长任务反馈：把人要等 10–40 秒的阻塞调用换成会动的 `st.status`。

Streamlit 的脚本是单线程顺序执行的：`api.analyze()` 一进去就卡住，
`st.spinner` 只能转圈、说不出进展。这里的做法是把调用丢进线程池，
主线程每隔 0.4 秒更新一次状态文本（带已等秒数），页面就不会像死了。

注意：这不是「假进度条」——不猜百分比，只报真实的已等时长与当前阶段，
阶段由调用方按真实边界切（召回完成 / 正在请求 LLM / 正在生成报告）。
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from typing import Any, Callable, TypeVar

import streamlit as st

T = TypeVar("T")


def run_with_status(
    status: Any,
    fn: Callable[[], T],
    *,
    label: str,
    tick: float = 0.4,
) -> T:
    """在线程里跑 fn，期间把 `label（已等 Ns）` 刷到 status 上；异常原样抛出。"""
    started = time.perf_counter()
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(fn)
        while True:
            try:
                return future.result(timeout=tick)
            except FutureTimeout:
                status.update(label=f"{label}（已等 {time.perf_counter() - started:.0f}s）")


def stage(status: Any, text: str, *, done: bool = False) -> None:
    """往 status 容器里追加一行阶段说明；done=True 时打勾。"""
    status.write(("✅ " if done else "⏳ ") + text)


def flash(key: str, message: str) -> None:
    """跨 rerun 的一次性成功提示。

    原来「st.success(...) 紧接 st.rerun()」时提示会立刻消失，
    改成先存进 session_state，rerun 后在目标页面顶部显示一次。
    """
    st.session_state[f"_flash_{key}"] = message


def show_flash(key: str) -> None:
    message = st.session_state.pop(f"_flash_{key}", None)
    if message:
        st.success(message, icon="✅")
