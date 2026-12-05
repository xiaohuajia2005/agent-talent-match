"""LangGraph checkpointer 工厂（P3，ADR-0005 §2.4）。

- 生产/本地：SqliteSaver → data/checkpoints.sqlite（目录自动创建）
- 单测：MemorySaver（不落盘、互不干扰）

为什么直接 sqlite3.connect 而不是 SqliteSaver.from_conn_string：
后者是上下文管理器，连接生命期绑在 with 块内；HTTP 场景下 saver 要跨请求复用，
连接一关就恢复不了会话。
"""

from __future__ import annotations

import logging
import sqlite3
import threading
from pathlib import Path
from typing import Any

from app.config import Settings, get_settings

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[2]

_LOCK = threading.Lock()
_CHECKPOINTER: Any | None = None


def resolve_checkpoint_path(settings: Settings | None = None) -> Path:
    settings = settings or get_settings()
    path = Path(settings.langgraph_checkpoint_path)
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    return path


def build_checkpointer(
    settings: Settings | None = None,
    *,
    in_memory: bool = False,
    path: str | Path | None = None,
) -> Any:
    """返回 saver 实例；in_memory=True 或 LANGGRAPH_CHECKPOINT_BACKEND=memory 时用内存版。"""

    settings = settings or get_settings()
    backend = (settings.langgraph_checkpoint_backend or "sqlite").strip().lower()

    if in_memory or backend == "memory":
        from langgraph.checkpoint.memory import MemorySaver

        return MemorySaver()

    from langgraph.checkpoint.sqlite import SqliteSaver

    target = Path(path) if path is not None else resolve_checkpoint_path(settings)
    if not target.is_absolute():
        target = PROJECT_ROOT / target
    target.parent.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(str(target), check_same_thread=False)
    logger.info("LangGraph checkpoint 落盘：%s", target)
    return SqliteSaver(conn)


def get_checkpointer(settings: Settings | None = None) -> Any:
    """进程内单例；跨 HTTP 请求复用同一个 saver（同一个 thread 才能恢复）。"""

    global _CHECKPOINTER
    with _LOCK:
        if _CHECKPOINTER is None:
            _CHECKPOINTER = build_checkpointer(settings)
        return _CHECKPOINTER


def reset_checkpointer() -> None:
    """测试用：关闭连接并丢弃单例。"""

    global _CHECKPOINTER
    with _LOCK:
        conn = getattr(_CHECKPOINTER, "conn", None)
        if isinstance(conn, sqlite3.Connection):
            try:
                conn.close()
            except Exception:  # noqa: BLE001 - 关闭失败不影响单例重置
                logger.warning("关闭 checkpoint 连接失败", exc_info=True)
        _CHECKPOINTER = None
