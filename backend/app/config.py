from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

ModelStage = Literal[
    "extraction",
    "resolution",
    "summarization",
    "query_planning",
    "answer",
    "citation_audit",
    "embedding",
    "research_memory",
]


class StageModelConfig(BaseModel):
    provider: str = Field(min_length=1, max_length=50, pattern=r"^[a-zA-Z0-9_-]+$")
    model: str = Field(min_length=1, max_length=300)
    temperature: float = Field(default=0.0, ge=0, le=2)
    max_tokens: int = Field(default=4096, ge=64, le=131_072)
    dimension: int | None = Field(default=None, ge=1, le=65_536)
    timeout_seconds: float = Field(default=120.0, ge=1, le=900)
    max_retries: int = Field(default=2, ge=0, le=10)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        env_prefix="IW_",
        extra="ignore",
    )

    app_name: str = "IntelliWorld"
    environment: Literal["development", "test", "production"] = "development"
    api_prefix: str = "/api"
    log_level: str = "INFO"
    database_url: str = "sqlite+aiosqlite:///./data/intelliworld.db"
    database_echo: bool = False
    database_auto_create: bool = True
    data_dir: Path = Path("./data")
    cors_origins: str = "http://localhost:5173"

    max_upload_bytes: int = 50 * 1024 * 1024
    max_url_bytes: int = 50 * 1024 * 1024
    max_document_pages: int = 1_500
    max_chunks_per_document: int = 10_000
    chunk_target_chars: int = 2_500
    chunk_max_chars: int = 3_500
    chunk_overlap_paragraphs: int = 1
    max_graph_hops: int = 3
    max_graph_nodes: int = 100
    max_graph_edges: int = 250

    anthropic_api_key: SecretStr | None = None
    voyage_api_key: SecretStr | None = None
    openrouter_api_key: SecretStr | None = None
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    openrouter_reasoning_effort: str | None = None

    extraction_provider: str = "mock"
    extraction_model: str = "mock-extraction-v1"
    extraction_temperature: float = 0.0
    extraction_max_tokens: int = 4096
    resolution_provider: str = "mock"
    resolution_model: str = "mock-resolution-v1"
    resolution_temperature: float = 0.0
    resolution_max_tokens: int = 4096
    summarization_provider: str = "mock"
    summarization_model: str = "mock-summarization-v1"
    summarization_temperature: float = 0.0
    summarization_max_tokens: int = 4096
    query_planning_provider: str = "mock"
    query_planning_model: str = "mock-query-planning-v1"
    query_planning_temperature: float = 0.0
    query_planning_max_tokens: int = 4096
    answer_provider: str = "mock"
    answer_model: str = "mock-answer-v1"
    answer_temperature: float = 0.0
    answer_max_tokens: int = 4096
    citation_audit_provider: str = "mock"
    citation_audit_model: str = "mock-citation-audit-v1"
    citation_audit_temperature: float = 0.0
    citation_audit_max_tokens: int = 4096
    embedding_provider: str = "mock"
    embedding_model: str = "mock-embedding-v1"
    embedding_dimension: int = 64
    research_memory_provider: str = "mock"
    research_memory_model: str = "mock-research-memory-v1"
    research_memory_temperature: float = 0.0
    research_memory_max_tokens: int = 4096
    model_timeout_seconds: float = 120.0
    model_max_retries: int = 2

    @property
    def models(self) -> dict[ModelStage, StageModelConfig]:
        """ProviderRegistry-compatible stage mapping."""

        return self.stage_models

    @property
    def allowed_origins(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def stage_models(self) -> dict[ModelStage, StageModelConfig]:
        common: dict[str, Any] = {
            "timeout_seconds": self.model_timeout_seconds,
            "max_retries": self.model_max_retries,
        }
        return {
            "extraction": StageModelConfig(
                provider=self.extraction_provider,
                model=self.extraction_model,
                temperature=self.extraction_temperature,
                max_tokens=self.extraction_max_tokens,
                **common,
            ),
            "resolution": StageModelConfig(
                provider=self.resolution_provider,
                model=self.resolution_model,
                temperature=self.resolution_temperature,
                max_tokens=self.resolution_max_tokens,
                **common,
            ),
            "summarization": StageModelConfig(
                provider=self.summarization_provider,
                model=self.summarization_model,
                temperature=self.summarization_temperature,
                max_tokens=self.summarization_max_tokens,
                **common,
            ),
            "query_planning": StageModelConfig(
                provider=self.query_planning_provider,
                model=self.query_planning_model,
                temperature=self.query_planning_temperature,
                max_tokens=self.query_planning_max_tokens,
                **common,
            ),
            "answer": StageModelConfig(
                provider=self.answer_provider,
                model=self.answer_model,
                temperature=self.answer_temperature,
                max_tokens=self.answer_max_tokens,
                **common,
            ),
            "citation_audit": StageModelConfig(
                provider=self.citation_audit_provider,
                model=self.citation_audit_model,
                temperature=self.citation_audit_temperature,
                max_tokens=self.citation_audit_max_tokens,
                **common,
            ),
            "embedding": StageModelConfig(
                provider=self.embedding_provider,
                model=self.embedding_model,
                dimension=self.embedding_dimension,
                **common,
            ),
            "research_memory": StageModelConfig(
                provider=self.research_memory_provider,
                model=self.research_memory_model,
                temperature=self.research_memory_temperature,
                max_tokens=self.research_memory_max_tokens,
                **common,
            ),
        }

    def model_for(self, stage: ModelStage) -> StageModelConfig:
        return self.stage_models[stage]

    def public_model_config(self) -> dict[str, dict[str, object]]:
        return {stage: config.model_dump() for stage, config in self.stage_models.items()}


@lru_cache
def get_settings() -> Settings:
    return Settings()
