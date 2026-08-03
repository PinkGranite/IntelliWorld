from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .anthropic import AnthropicGenerationProvider
from .base import (
    EmbeddingProvider,
    GenerationProvider,
    ProviderConfigurationError,
)
from .mock import MockEmbeddingProvider, MockGenerationProvider
from .openrouter import OpenRouterEmbeddingProvider, OpenRouterGenerationProvider
from .voyage import VoyageEmbeddingProvider

GENERATION_STAGES = {
    "extraction",
    "resolution",
    "summarization",
    "query_planning",
    "answer",
    "citation_audit",
}
EMBEDDING_STAGES = {"embedding"}


@dataclass(frozen=True, slots=True)
class StageModelConfig:
    provider: str
    model: str
    temperature: float = 0
    max_tokens: int = 4096
    dimension: int | None = None
    timeout_seconds: float = 120
    max_retries: int = 2


class ProviderRegistry:
    def __init__(
        self,
        *,
        generation: Mapping[str, GenerationProvider],
        embeddings: Mapping[str, EmbeddingProvider],
    ) -> None:
        self._generation = dict(generation)
        self._embeddings = dict(embeddings)

    def generation(self, stage: str) -> GenerationProvider:
        try:
            return self._generation[stage]
        except KeyError as exc:
            raise ProviderConfigurationError(
                f"no generation provider configured for stage '{stage}'"
            ) from exc

    def embedding(self, stage: str = "embedding") -> EmbeddingProvider:
        try:
            return self._embeddings[stage]
        except KeyError as exc:
            raise ProviderConfigurationError(
                f"no embedding provider configured for stage '{stage}'"
            ) from exc

    def snapshot(self) -> dict[str, dict[str, str]]:
        result = {
            stage: {
                "provider": provider.provider_name,
                "model": provider.model,
            }
            for stage, provider in self._generation.items()
        }
        result.update(
            {
                stage: {
                    "provider": provider.provider_name,
                    "model": provider.model,
                }
                for stage, provider in self._embeddings.items()
            }
        )
        return result

    @classmethod
    def from_settings(cls, settings: Any) -> ProviderRegistry:
        generation: dict[str, GenerationProvider] = {}
        embeddings: dict[str, EmbeddingProvider] = {}
        for stage in GENERATION_STAGES:
            config = _stage_config(settings, stage)
            if config.provider == "mock":
                generation[stage] = MockGenerationProvider(model=config.model, stage=stage)
            elif config.provider == "anthropic":
                generation[stage] = AnthropicGenerationProvider(
                    model=config.model,
                    api_key=_secret_value(_read(settings, "anthropic_api_key"))
                    or os.getenv("ANTHROPIC_API_KEY"),
                    temperature=config.temperature,
                    max_tokens=config.max_tokens,
                    base_url=_read(settings, "anthropic_base_url") or "https://api.anthropic.com",
                )
            elif config.provider == "openrouter":
                generation[stage] = OpenRouterGenerationProvider(
                    model=config.model,
                    api_key=_openrouter_api_key(settings),
                    temperature=config.temperature,
                    max_tokens=config.max_tokens,
                    timeout_seconds=config.timeout_seconds,
                    max_retries=config.max_retries,
                    reasoning_effort=_read(settings, "openrouter_reasoning_effort"),
                    base_url=_read(settings, "openrouter_base_url")
                    or "https://openrouter.ai/api/v1",
                )
            else:
                raise ProviderConfigurationError(
                    f"unsupported generation provider '{config.provider}' for stage '{stage}'"
                )
        config = _stage_config(settings, "embedding")
        if config.provider == "mock":
            embeddings["embedding"] = MockEmbeddingProvider(
                model=config.model, dimension=config.dimension or 64
            )
        elif config.provider == "voyage":
            embeddings["embedding"] = VoyageEmbeddingProvider(
                model=config.model,
                api_key=_secret_value(_read(settings, "voyage_api_key"))
                or os.getenv("VOYAGE_API_KEY"),
                dimension=config.dimension,
                base_url=_read(settings, "voyage_base_url") or "https://api.voyageai.com",
            )
        elif config.provider == "openrouter":
            embeddings["embedding"] = OpenRouterEmbeddingProvider(
                model=config.model,
                api_key=_openrouter_api_key(settings),
                dimension=config.dimension,
                timeout_seconds=config.timeout_seconds,
                max_retries=config.max_retries,
                base_url=_read(settings, "openrouter_base_url")
                or "https://openrouter.ai/api/v1",
            )
        else:
            raise ProviderConfigurationError(f"unsupported embedding provider '{config.provider}'")
        return cls(generation=generation, embeddings=embeddings)


def _stage_config(settings: Any, stage: str) -> StageModelConfig:
    raw = _read(_read(settings, "models"), stage)
    if raw is None:
        raw = _read(settings, f"{stage}_model_config")
    provider = _read(raw, "provider") if raw is not None else None
    model = _read(raw, "model") if raw is not None else None
    provider = provider or _read(settings, f"{stage}_provider") or "mock"
    model = model or _read(settings, f"{stage}_model") or f"mock-{stage}-v1"
    return StageModelConfig(
        provider=str(provider).casefold(),
        model=str(model),
        temperature=float(_read(raw, "temperature") or 0),
        max_tokens=int(_read(raw, "max_tokens") or 4096),
        dimension=_optional_int(_read(raw, "dimension")),
        timeout_seconds=float(_read(raw, "timeout_seconds") or 120),
        max_retries=int(_read(raw, "max_retries") or 0),
    )


def _read(value: Any, key: str) -> Any:
    if value is None:
        return None
    if isinstance(value, Mapping):
        return value.get(key)
    return getattr(value, key, None)


def _optional_int(value: Any) -> int | None:
    return int(value) if value is not None else None


def _secret_value(value: Any) -> str | None:
    if value is None:
        return None
    getter = getattr(value, "get_secret_value", None)
    return str(getter()) if getter else str(value)


def _openrouter_api_key(settings: Any) -> str | None:
    return _secret_value(_read(settings, "openrouter_api_key")) or os.getenv(
        "OPENROUTER_API_KEY"
    )
