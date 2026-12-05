"""Embedding 抽象层：bge-m3 / 1024 维（ADR-0001 §2.3，ADR-0003 §2.6）。

真实实现走 OpenAI 兼容 /embeddings 端点；MOCK_EMBEDDING=true 时用确定性向量，
保证同一文本在同一进程/跨进程中恒定，测试可复现且零网络。
"""

from __future__ import annotations

import hashlib
import logging
import math
import random
from abc import ABC, abstractmethod
from typing import Sequence

from app.config import Settings, get_settings
from app.errors import AppError, ErrorCode

logger = logging.getLogger(__name__)

CONTRACT_DIM = 1024


class EmbeddingClient(ABC):
    """把文本批量转成向量；维度必须与契约一致。"""

    @property
    @abstractmethod
    def dim(self) -> int:
        raise NotImplementedError

    @abstractmethod
    def embed_texts(self, texts: Sequence[str]) -> list[list[float]]:
        raise NotImplementedError


class MockEmbedding(EmbeddingClient):
    """确定性伪随机向量：sha256(text) 播种 → 均匀分布 → L2 归一化。"""

    def __init__(self, dim: int = CONTRACT_DIM) -> None:
        self._dim = dim

    @property
    def dim(self) -> int:
        return self._dim

    def _one(self, text: str) -> list[float]:
        digest = hashlib.sha256(text.encode("utf-8")).digest()
        rnd = random.Random(int.from_bytes(digest[:8], "big"))
        vec = [rnd.uniform(-1.0, 1.0) for _ in range(self._dim)]
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]

    def embed_texts(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._one(t) for t in texts]


class OpenAICompatEmbedding(EmbeddingClient):
    """OpenAI 兼容 /embeddings：适用于 Xinference / TEI / Ollama 的 bge-m3 部署。"""

    def __init__(
        self,
        *,
        model: str,
        base_url: str,
        api_key: str,
        expected_dim: int = CONTRACT_DIM,
        batch_size: int = 16,
        timeout: float = 60.0,
    ) -> None:
        from openai import OpenAI

        self._model = model
        self._expected_dim = expected_dim
        self._batch_size = max(1, batch_size)
        self._client = OpenAI(
            api_key=api_key or "not-needed", base_url=base_url, timeout=timeout
        )

    @property
    def dim(self) -> int:
        return self._expected_dim

    def embed_texts(self, texts: Sequence[str]) -> list[list[float]]:
        items = list(texts)
        vectors: list[list[float]] = []
        for start in range(0, len(items), self._batch_size):
            batch = items[start : start + self._batch_size]
            try:
                response = self._client.embeddings.create(model=self._model, input=batch)
            except Exception as exc:  # noqa: BLE001
                raise AppError(
                    ErrorCode.EMBEDDING_FAILED,
                    f"embedding 调用失败：{exc}",
                    status_code=502,
                    details={"model": self._model, "batch_size": len(batch)},
                ) from exc

            ordered = sorted(response.data, key=lambda d: d.index)
            vectors.extend([list(d.embedding) for d in ordered])

        for vec in vectors:
            if len(vec) != self._expected_dim:
                raise AppError(
                    ErrorCode.EMBEDDING_DIM_MISMATCH,
                    f"embedding 维度 {len(vec)} 与契约 {self._expected_dim} 不符",
                    status_code=500,
                    details={"model": self._model},
                )
        return vectors


def build_embedding_client(settings: Settings | None = None) -> EmbeddingClient:
    settings = settings or get_settings()

    if settings.embedding_dim != CONTRACT_DIM:
        raise AppError(
            ErrorCode.EMBEDDING_DIM_MISMATCH,
            f"EMBEDDING_DIM={settings.embedding_dim}，但契约固定 {CONTRACT_DIM} 维（ADR-0001）",
            status_code=500,
        )

    if settings.mock_embedding:
        logger.info("MOCK_EMBEDDING=true，使用确定性 mock 向量")
        return MockEmbedding(dim=CONTRACT_DIM)

    if not settings.embedding_base_url:
        raise AppError(
            ErrorCode.EMBEDDING_FAILED,
            "未配置 EMBEDDING_BASE_URL；开发/测试请设置 MOCK_EMBEDDING=true",
            status_code=500,
        )

    return OpenAICompatEmbedding(
        model=settings.embedding_model,
        base_url=settings.embedding_base_url,
        api_key=settings.embedding_api_key,
        expected_dim=CONTRACT_DIM,
        batch_size=settings.embedding_batch_size,
        timeout=settings.llm_timeout_seconds,
    )
