"""LLM 抽象层与降级链：顺序、降级、全失败 502、mock 零成本。"""

from __future__ import annotations

from typing import Any

import pytest

from app.clients.llm import (
    FallbackLLMClient,
    LLMClient,
    MockLLM,
    OpenAICompatLLM,
    build_backends,
    build_llm_client,
)
from app.config import Settings
from app.errors import AppError, ErrorCode


class BoomLLM(LLMClient):
    def __init__(self, name: str = "boom") -> None:
        self.backend_name = name

    def complete_json(self, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        raise RuntimeError(f"{self.backend_name} 不可用")


class FixedLLM(LLMClient):
    def __init__(self, name: str, payload: dict[str, Any]) -> None:
        self.backend_name = name
        self._payload = payload

    def complete_json(self, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        return self._payload


def test_mock_llm_returns_schema_shaped_payload() -> None:
    payload = MockLLM().complete_json("sys", "user")
    assert payload["candidate_id"] == "cand-mock000000"
    assert payload["claims"][0]["status"] == "UNKNOWN"
    assert payload["claims"][0]["evidences"] == []


def test_mock_llm_is_isolated_copy() -> None:
    llm = MockLLM()
    first = llm.complete_json("s", "u")
    first["candidate_id"] = "tampered"
    assert llm.complete_json("s", "u")["candidate_id"] == "cand-mock000000"


def test_backend_order_is_fixed() -> None:
    settings = Settings(
        llm_base_url="",
        llm_api_key="",
        llm_primary_base_url="https://a/v1",
        llm_primary_api_key="k1",
        llm_secondary_base_url="https://b/v1",
        llm_secondary_api_key="k2",
        llm_tertiary_base_url="https://c",
        llm_tertiary_api_key="k3",
    )
    names = [b.name for b in build_backends(settings)]
    assert names == ["qwen3-flash", "seed-2.0-lite", "deepseek-flash"]
    models = [b.model for b in build_backends(settings)]
    assert models == ["qwen3-flash", "seed-2.0-lite", "deepseek-flash"]


def test_generic_llm_env_overrides_are_prepended() -> None:
    """只配一组 LLM_BASE_URL/API_KEY/MODEL 时，它排在降级链最前。"""

    settings = Settings(
        llm_base_url="https://relay/v1",
        llm_api_key="sk-test",
        llm_model="gpt-4o-mini",
    )

    backends = build_backends(settings)

    assert backends[0].name == "llm-env"
    assert backends[0].model == "gpt-4o-mini"
    assert backends[0].base_url == "https://relay/v1"
    assert backends[0].configured is True
    assert [b.name for b in backends[1:]] == ["qwen3-flash", "seed-2.0-lite", "deepseek-flash"]


def test_generic_llm_env_requires_both_url_and_key() -> None:
    settings = Settings(llm_base_url="https://relay/v1", llm_api_key="")

    names = [b.name for b in build_backends(settings)]

    assert "llm-env" not in names


def test_fallback_success_uses_primary() -> None:
    primary = FixedLLM("qwen3-flash", {"from": "primary"})
    backup = FixedLLM("seed-2.0-lite", {"from": "secondary"})
    client = FallbackLLMClient([primary, backup])
    assert client.complete_json("s", "u") == {"from": "primary"}


def test_fallback_skips_failing_backend() -> None:
    client = FallbackLLMClient(
        [
            BoomLLM("qwen3-flash"),
            FixedLLM("seed-2.0-lite", {"from": "secondary"}),
            FixedLLM("deepseek-flash", {"from": "tertiary"}),
        ]
    )
    assert client.complete_json("s", "u") == {"from": "secondary"}
    assert client.backend_name == "fallback(qwen3-flash->seed-2.0-lite->deepseek-flash)"


def test_all_backends_fail_raises_502() -> None:
    client = FallbackLLMClient([BoomLLM("a"), BoomLLM("b")])
    with pytest.raises(AppError) as exc:
        client.complete_json("s", "u")
    error = exc.value
    assert error.code is ErrorCode.LLM_ALL_BACKENDS_FAILED
    assert error.status_code == 502
    assert len(error.details["attempts"]) == 2


def test_fallback_requires_at_least_one_backend() -> None:
    with pytest.raises(ValueError):
        FallbackLLMClient([])


def test_build_llm_client_respects_mock_switch() -> None:
    client = build_llm_client(Settings(mock_llm=True))
    assert isinstance(client, MockLLM)


def test_build_llm_client_without_config_raises() -> None:
    with pytest.raises(AppError) as exc:
        build_llm_client(
            Settings(
                mock_llm=False,
                llm_base_url="",
                llm_api_key="",
                llm_primary_base_url="",
                llm_primary_api_key="",
                llm_secondary_base_url="",
                llm_secondary_api_key="",
                llm_tertiary_base_url="",
                llm_tertiary_api_key="",
            )
        )
    assert exc.value.code is ErrorCode.LLM_NOT_CONFIGURED


def test_build_llm_client_skips_unconfigured_backends() -> None:
    client = build_llm_client(
        Settings(
            mock_llm=False,
            llm_base_url="",
            llm_api_key="",
            llm_primary_base_url="",
            llm_primary_api_key="",
            llm_secondary_base_url="https://ark/v3",
            llm_secondary_api_key="k",
            llm_tertiary_base_url="",
            llm_tertiary_api_key="",
        )
    )
    assert isinstance(client, FallbackLLMClient)
    assert [c.backend_name for c in client.backends] == ["seed-2.0-lite"]
    assert isinstance(client.backends[0], OpenAICompatLLM)
