"""匹配中心 / 评测与设置：把同一条流程里的多步页面收进一个入口。

侧栏只留 5 个入口（对齐 BOSS 直聘的克制感）。这里的子页用横向选择器切换，
并且**只渲染当前子页**——避免 `st.tabs` 那种「三页同时执行」的副作用与卡顿。
"""

from __future__ import annotations

import streamlit as st

from app.web.api_client import MatchApi
from app.web.config import WebConfig
from app.web.views import candidates, evaluation, jd, report, settings

MATCH_TABS = ("执行匹配", "候选结果", "报告审批")
EVAL_TABS = ("评测", "设置")


def _switch(state_key: str, options: tuple[str, ...], widget_key: str) -> str:
    """横向分段选择：写回 state_key，返回当前选中项。"""
    current = st.session_state.get(state_key)
    if current not in options:
        current = options[0]
    picked = st.radio(
        "子页面",
        options,
        index=options.index(current),
        horizontal=True,
        label_visibility="collapsed",
        key=widget_key,
    )
    st.session_state[state_key] = picked
    return picked


def match_center(api: MatchApi, config: WebConfig) -> None:
    picked = _switch("match_tab", MATCH_TABS, "match_tab__radio")
    if picked == "候选结果":
        candidates.render(api, config)
    elif picked == "报告审批":
        report.render(api, config)
    else:
        jd.render(api, config)


def eval_settings(api: MatchApi, config: WebConfig) -> None:
    picked = _switch("eval_tab", EVAL_TABS, "eval_tab__radio")
    if picked == "评测":
        evaluation.render(api, config)
    else:
        settings.render(api, config)
