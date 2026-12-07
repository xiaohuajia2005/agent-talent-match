"""P5 前端配置：只读环境变量 + 路径推导，不引入 Streamlit 依赖（便于单测）。"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name, "").strip()
    try:
        return float(raw) if raw else default
    except ValueError:
        return default


@dataclass(frozen=True)
class WebConfig:
    """演示环境的三条外部链路地址与超时。

    - api_base_url：FastAPI（本项目所有业务接口）
    - qdrant_url：仅用于首页状态卡片读取集合点数（不做任何写入）
    - ollama_url：仅用于首页展示已装模型、做一次 embedding 自检
    """

    api_base_url: str = "http://127.0.0.1:8080"
    qdrant_url: str = "http://127.0.0.1:6333"
    ollama_url: str = "http://127.0.0.1:11434"
    embedding_model: str = "bge-m3"
    api_timeout: float = 180.0
    probe_timeout: float = 60.0
    eval_dir: Path = PROJECT_ROOT / "eval" / "reports"
    default_dataset: Path = PROJECT_ROOT / "eval" / "golden_set.live.json"

    @classmethod
    def from_env(cls) -> "WebConfig":
        return cls(
            api_base_url=os.getenv("ATM_API_BASE_URL", "http://127.0.0.1:8080").rstrip("/"),
            qdrant_url=os.getenv("ATM_QDRANT_URL", "http://127.0.0.1:6333").rstrip("/"),
            ollama_url=os.getenv("ATM_OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/"),
            embedding_model=os.getenv("ATM_EMBEDDING_MODEL", "bge-m3"),
            api_timeout=_env_float("ATM_WEB_TIMEOUT", 180.0),
            probe_timeout=_env_float("ATM_WEB_PROBE_TIMEOUT", 60.0),
            eval_dir=Path(os.getenv("EVALUATION_REPORT_DIR", str(PROJECT_ROOT / "eval" / "reports"))),
        )
