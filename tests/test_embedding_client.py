"""Embedding 抽象层：维度契约、确定性、mock 可复现。"""

from __future__ import annotations

import math

import pytest

from app.clients.embedding import (
    CONTRACT_DIM,
    MockEmbedding,
    build_embedding_client,
)
from app.config import Settings
from app.errors import AppError, ErrorCode


def test_mock_dimension_is_1024() -> None:
    client = MockEmbedding()
    assert client.dim == CONTRACT_DIM == 1024
    vectors = client.embed_texts(["hello"])
    assert len(vectors) == 1
    assert len(vectors[0]) == 1024


def test_mock_is_deterministic() -> None:
    client = MockEmbedding()
    a = client.embed_texts(["同一段文本"])[0]
    b = client.embed_texts(["同一段文本"])[0]
    assert a == b


def test_mock_differs_per_text() -> None:
    client = MockEmbedding()
    a = client.embed_texts(["文本 A"])[0]
    b = client.embed_texts(["文本 B"])[0]
    assert a != b


def test_mock_vectors_are_normalized() -> None:
    vec = MockEmbedding().embed_texts(["normalize me"])[0]
    norm = math.sqrt(sum(v * v for v in vec))
    assert abs(norm - 1.0) < 1e-9


def test_build_embedding_client_mock_switch() -> None:
    client = build_embedding_client(Settings(mock_embedding=True))
    assert isinstance(client, MockEmbedding)


def test_build_embedding_client_rejects_wrong_dim() -> None:
    with pytest.raises(AppError) as exc:
        build_embedding_client(Settings(mock_embedding=True, embedding_dim=768))
    assert exc.value.code is ErrorCode.EMBEDDING_DIM_MISMATCH


def test_build_embedding_client_requires_base_url_when_not_mock() -> None:
    with pytest.raises(AppError) as exc:
        build_embedding_client(Settings(mock_embedding=False, embedding_base_url=""))
    assert exc.value.code is ErrorCode.EMBEDDING_FAILED
