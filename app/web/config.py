"""P5 前端配置：地址一律由环境变量 / Streamlit secrets 注入，不写死回环地址。

为什么这样改：
- 只在本机跑时，服务端和浏览器都指向 127.0.0.1，看不出问题；一旦用 cloudflared
  隧道或云端 Demo 打开，浏览器拿到的 127.0.0.1 会指向「访客自己的电脑」，必然失败。
- 因此这里有两条地址：
  - api_base_url：**服务端**（Streamlit 进程）访问 FastAPI 用，局域网/隧道/云端都能配；
  - public_api_base_url：**浏览器**可见地址，目前只有人才详情页的 PDF iframe 用得到。

优先级（高 → 低）：
1. 进程环境变量（.env 或 shell 里 export，或启动脚本注入）
2. Streamlit secrets（.streamlit/secrets.toml；Streamlit Cloud 在 App settings → Secrets 里贴）
3. 本机默认值 http://{ATM_API_HOST}:{ATM_API_PORT}（两者默认 127.0.0.1:8080）

注意：本模块刻意不 import streamlit，secrets 由调用方（app/web/app.py）读好后传入，
这样单测不必装前端依赖。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

PROJECT_ROOT = Path(__file__).resolve().parents[2]

# 只在本机开发时使用的兜底值；演示部署一律通过 ATM_API_HOST / ATM_API_PORT 覆盖
DEFAULT_API_HOST = "127.0.0.1"
DEFAULT_API_PORT = "8080"
DEFAULT_QDRANT_PORT = "6333"
DEFAULT_OLLAMA_PORT = "11434"


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name, "").strip()
    try:
        return float(raw) if raw else default
    except ValueError:
        return default


def _setting(overrides: Mapping[str, object] | None, key: str, default: str = "") -> str:
    """读一个配置：环境变量 > secrets > 默认值，并去掉首尾空白。"""
    raw = os.getenv(key, "").strip()
    if not raw and overrides:
        value = overrides.get(key)
        raw = str(value).strip() if value not in (None, "") else ""
    return raw or default


def _host_port(
    overrides: Mapping[str, object] | None,
    host_key: str,
    port_key: str,
    default_port: str,
    fallback_host: str,
) -> str:
    host = _setting(overrides, host_key, fallback_host)
    port = _setting(overrides, port_key, default_port)
    return f"http://{host}:{port}"


@dataclass(frozen=True)
class WebConfig:
    """演示环境的三条外部链路地址与超时。

    - api_base_url：FastAPI（本项目所有业务接口），服务端视角
    - public_api_base_url：浏览器视角的 FastAPI 地址（隧道 / 云端时与上者不同）
    - qdrant_url / ollama_url：仅用于展示与自检提示，不做写入
    """

    api_base_url: str = ""
    public_api_base_url: str = ""
    qdrant_url: str = ""
    ollama_url: str = ""
    embedding_model: str = "bge-m3"
    api_timeout: float = 180.0
    probe_timeout: float = 60.0
    # P7：无界面部署（云端 Demo / 冒烟脚本）可以直接注入一个长期 token，跳过登录页
    api_token: str = ""
    eval_dir: Path = PROJECT_ROOT / "eval" / "reports"
    default_dataset: Path = PROJECT_ROOT / "eval" / "golden_set.live.json"

    def __post_init__(self) -> None:
        # dataclass 是 frozen，这里用 object.__setattr__ 补齐派生值，避免调用方拿到空串
        if not self.api_base_url:
            object.__setattr__(
                self,
                "api_base_url",
                _host_port(None, "ATM_API_HOST", "ATM_API_PORT", DEFAULT_API_PORT, DEFAULT_API_HOST),
            )
        object.__setattr__(self, "api_base_url", self.api_base_url.rstrip("/"))
        object.__setattr__(
            self,
            "public_api_base_url",
            (self.public_api_base_url or self.api_base_url).rstrip("/"),
        )
        if not self.qdrant_url:
            object.__setattr__(
                self,
                "qdrant_url",
                _host_port(None, "ATM_QDRANT_HOST", "ATM_QDRANT_PORT", DEFAULT_QDRANT_PORT, DEFAULT_API_HOST),
            )
        object.__setattr__(self, "qdrant_url", self.qdrant_url.rstrip("/"))
        if not self.ollama_url:
            object.__setattr__(
                self,
                "ollama_url",
                _host_port(None, "ATM_OLLAMA_HOST", "ATM_OLLAMA_PORT", DEFAULT_OLLAMA_PORT, DEFAULT_API_HOST),
            )
        object.__setattr__(self, "ollama_url", self.ollama_url.rstrip("/"))

    @classmethod
    def from_env(cls, overrides: Mapping[str, object] | None = None) -> "WebConfig":
        """overrides 传 Streamlit secrets 的扁平 dict；环境变量优先级更高。"""
        host = _setting(overrides, "ATM_API_HOST", DEFAULT_API_HOST)
        api_base = _setting(
            overrides,
            "ATM_API_BASE_URL",
            f"http://{host}:{_setting(overrides, 'ATM_API_PORT', DEFAULT_API_PORT)}",
        )
        public_base = _setting(overrides, "ATM_PUBLIC_API_BASE_URL", api_base)
        return cls(
            api_base_url=api_base,
            public_api_base_url=public_base,
            qdrant_url=_setting(
                overrides,
                "ATM_QDRANT_URL",
                f"http://{host}:{_setting(overrides, 'ATM_QDRANT_PORT', DEFAULT_QDRANT_PORT)}",
            ),
            ollama_url=_setting(
                overrides,
                "ATM_OLLAMA_URL",
                f"http://{host}:{_setting(overrides, 'ATM_OLLAMA_PORT', DEFAULT_OLLAMA_PORT)}",
            ),
            embedding_model=_setting(overrides, "ATM_EMBEDDING_MODEL", "bge-m3"),
            api_timeout=_env_float("ATM_WEB_TIMEOUT", 180.0),
            probe_timeout=_env_float("ATM_WEB_PROBE_TIMEOUT", 60.0),
            api_token=_setting(overrides, "ATM_API_TOKEN", ""),
            eval_dir=Path(os.getenv("EVALUATION_REPORT_DIR", str(PROJECT_ROOT / "eval" / "reports"))),
        )
