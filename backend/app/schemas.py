from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, model_validator

from app.config import ModelStage
from app.models import (
    AssertionStatus,
    DocumentStatus,
    ImportBatchStatus,
    JobStatus,
    NodeType,
    Predicate,
    ResearchMemorySource,
    ResearchMemoryStatus,
    ResearchMemoryTraitStatus,
    SourceType,
)


class APIModel(BaseModel):
    model_config = ConfigDict(from_attributes=True, use_enum_values=True)


class ErrorResponse(APIModel):
    detail: str
    code: str | None = None


class HealthResponse(APIModel):
    status: Literal["ok", "degraded"]
    database: Literal["ready", "unavailable"]
    version: str


class ImportResult(APIModel):
    job_id: uuid.UUID | None = None
    document_id: uuid.UUID | None = None
    document_version_id: uuid.UUID | None = None
    status: str = "queued"
    duplicate: bool = False
    message: str | None = None


class URLImportRequest(APIModel):
    url: HttpUrl


class JobResponse(APIModel):
    id: uuid.UUID
    document_id: uuid.UUID | None
    document_version_id: uuid.UUID | None
    kind: str
    status: JobStatus
    stage: str
    progress: float = Field(ge=0, le=1)
    stage_details: dict[str, Any] = Field(default_factory=dict)
    retry_count: int
    error_code: str | None
    error_message: str | None
    queued_at: datetime
    started_at: datetime | None
    completed_at: datetime | None


class ImportBatchItemResponse(APIModel):
    id: uuid.UUID
    batch_id: uuid.UUID
    ordinal: int
    source_type: SourceType
    source_label: str
    status: JobStatus
    error_message: str | None = None
    job: JobResponse | None = None
    created_at: datetime
    updated_at: datetime


class ImportBatchResponse(APIModel):
    id: uuid.UUID
    status: ImportBatchStatus
    total_items: int
    items: list[ImportBatchItemResponse] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class ImportBatchListResponse(APIModel):
    items: list[ImportBatchResponse] = Field(default_factory=list)
    total: int


class DocumentVersionSummary(APIModel):
    id: uuid.UUID
    version_number: int
    content_hash: str
    byte_size: int
    media_type: str
    parser_name: str | None
    parser_version: str | None
    parse_warnings: list[dict[str, Any]]
    is_active: bool
    created_at: datetime


class DocumentSummary(APIModel):
    id: uuid.UUID
    title: str
    source_type: SourceType
    source_uri: str | None
    original_filename: str | None
    media_type: str | None
    status: DocumentStatus
    active_version_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None


class DocumentDetail(DocumentSummary):
    metadata_json: dict[str, Any] = Field(default_factory=dict)
    versions: list[DocumentVersionSummary] = Field(default_factory=list)


class DocumentListResponse(APIModel):
    items: list[DocumentSummary]
    total: int
    limit: int
    offset: int


class NodeSummary(APIModel):
    id: uuid.UUID
    node_type: NodeType
    canonical_name: str
    description: str | None = None
    properties: dict[str, Any] = Field(default_factory=dict)


class EdgeSummary(APIModel):
    id: uuid.UUID
    source_node_id: uuid.UUID
    target_node_id: uuid.UUID
    source_name: str | None = None
    target_name: str | None = None
    predicate: Predicate
    raw_predicate: str | None = None
    qualifiers: dict[str, Any] = Field(default_factory=dict)


class EvidenceResponse(APIModel):
    id: uuid.UUID
    document_id: uuid.UUID
    document_version_id: uuid.UUID
    document_title: str
    source_type: SourceType
    media_type: str | None = None
    original_filename: str | None = None
    source_uri: str | None
    content_url: str | None = None
    version_number: int
    page_number: int | None
    heading_path: list[str] = Field(default_factory=list)
    char_start: int | None
    char_end: int | None
    quote: str
    locator: dict[str, Any] = Field(default_factory=dict)
    assertion_id: uuid.UUID | None = None
    assertion_status: AssertionStatus | None = None
    graph_path: list[EdgeSummary] = Field(default_factory=list)
    extraction_run: dict[str, Any] | None = None


class QAAskRequest(APIModel):
    question: str = Field(min_length=1, max_length=10_000)
    include_model_prior: bool = True
    session_id: uuid.UUID | None = None
    document_ids: list[uuid.UUID] = Field(default_factory=list, max_length=50)

    @model_validator(mode="after")
    def unique_document_ids(self) -> QAAskRequest:
        self.document_ids = list(dict.fromkeys(self.document_ids))
        return self


class QAMaterialScopeItem(APIModel):
    document_id: uuid.UUID
    title: str
    document_version_id: uuid.UUID
    version_number: int
    selected_order: int


class QAMaterialSuggestion(APIModel):
    document_id: uuid.UUID
    title: str
    document_version_id: uuid.UUID
    version_number: int
    source_label: str


class QAMaterialSuggestionList(APIModel):
    items: list[QAMaterialSuggestion] = Field(default_factory=list)


class KnowledgeBaseAnswerSegment(APIModel):
    text: str
    origin: Literal["knowledge_base"] = "knowledge_base"
    assertion_ids: list[str] = Field(default_factory=list)
    graph_path_ids: list[str] = Field(default_factory=list)


class ModelPriorSegment(APIModel):
    text: str
    origin: Literal["model_prior"] = "model_prior"
    label: str = "Model background — not verified by this knowledge base"


class QAResponse(APIModel):
    turn_id: uuid.UUID
    session_id: uuid.UUID
    knowledge_base_answer: list[KnowledgeBaseAnswerSegment] = Field(default_factory=list)
    conflicts: list[dict[str, Any]] = Field(default_factory=list)
    coverage_note: str = ""
    model_prior_supplement: list[ModelPriorSegment] = Field(default_factory=list)
    retrieved_subgraph: dict[str, Any] = Field(default_factory=dict)
    audit: dict[str, Any] = Field(default_factory=dict)
    material_scope: list[QAMaterialScopeItem] = Field(default_factory=list)
    cross_material_synthesis: bool = False


class QATurnResponse(QAResponse):
    question: str
    include_model_prior: bool
    status: str
    created_at: datetime
    completed_at: datetime | None = None


class QASessionCreateRequest(APIModel):
    title: str | None = Field(default=None, max_length=500)


class QASessionSummaryResponse(APIModel):
    id: uuid.UUID
    title: str | None
    turn_count: int
    created_at: datetime
    updated_at: datetime
    last_turn_at: datetime | None = None


class QASessionDetailResponse(QASessionSummaryResponse):
    turns: list[QATurnResponse] = Field(default_factory=list)


class QASessionListResponse(APIModel):
    items: list[QASessionSummaryResponse] = Field(default_factory=list)
    total: int
    limit: int
    offset: int


class QASearchHitResponse(APIModel):
    turn_id: uuid.UUID
    session_id: uuid.UUID
    session_title: str | None
    question: str
    snippet: str
    score: float
    created_at: datetime


class QASearchResponse(APIModel):
    items: list[QASearchHitResponse] = Field(default_factory=list)
    total: int


class ResearchMemorySupportResponse(APIModel):
    turn_id: uuid.UUID
    session_id: uuid.UUID
    question: str
    created_at: datetime


class ResearchMemoryTopicResponse(APIModel):
    id: uuid.UUID
    topic_key: str
    display_label: str
    first_seen_at: datetime
    last_seen_at: datetime
    turn_count: int
    status: ResearchMemoryStatus
    supports: list[ResearchMemorySupportResponse] = Field(default_factory=list)


class ResearchMemoryTraitResponse(APIModel):
    id: uuid.UUID
    trait_kind: str
    label: str
    summary: str
    confidence: float = Field(ge=0, le=1)
    source: ResearchMemorySource
    status: ResearchMemoryTraitStatus
    created_at: datetime
    updated_at: datetime
    supports: list[ResearchMemorySupportResponse] = Field(default_factory=list)


class ResearchMemorySnapshotResponse(APIModel):
    id: uuid.UUID
    recent_exploration_summary: str
    attention_deltas: list[dict[str, Any]] = Field(default_factory=list)
    unresolved_patterns: list[dict[str, Any]] = Field(default_factory=list)
    synthesis_metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class ResearchMemoryOverviewResponse(APIModel):
    topics: list[ResearchMemoryTopicResponse] = Field(default_factory=list)
    traits: list[ResearchMemoryTraitResponse] = Field(default_factory=list)
    snapshot: ResearchMemorySnapshotResponse | None = None
    question_count: int = 0
    refreshed_at: datetime | None = None


class ResearchMemoryTraitUpdateRequest(APIModel):
    label: str | None = Field(default=None, min_length=1, max_length=300)
    summary: str | None = Field(default=None, min_length=1, max_length=4_000)
    status: Literal["confirmed", "edited", "deleted"] | None = None


class GraphNeighborhoodResponse(APIModel):
    seed_node_ids: list[str] = Field(default_factory=list)
    nodes: list[dict[str, Any]] = Field(default_factory=list)
    edges: list[dict[str, Any]] = Field(default_factory=list)
    assertions: list[dict[str, Any]] = Field(default_factory=list)
    paths: list[dict[str, Any]] = Field(default_factory=list)
    truncated: bool = False


class StageConfiguration(APIModel):
    provider: str = Field(min_length=1, max_length=50, pattern=r"^[a-zA-Z0-9_-]+$")
    model: str = Field(min_length=1, max_length=300)
    temperature: float = Field(default=0, ge=0, le=2)
    max_tokens: int = Field(default=4096, ge=64, le=131_072)
    dimension: int | None = Field(default=None, ge=1, le=65_536)
    timeout_seconds: float = Field(default=120, ge=1, le=900)
    max_retries: int = Field(default=2, ge=0, le=10)


class ModelConfigurationUpdateRequest(APIModel):
    models: dict[ModelStage, StageConfiguration] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_stage_providers(self) -> ModelConfigurationUpdateRequest:
        generation = {"mock", "anthropic", "openrouter"}
        embedding = {"mock", "openrouter", "voyage"}
        for stage, configuration in self.models.items():
            provider = configuration.provider.casefold()
            allowed = embedding if stage == "embedding" else generation
            if provider not in allowed:
                raise ValueError(
                    f"provider '{configuration.provider}' is not supported for {stage}"
                )
            if stage == "embedding" and configuration.dimension is None:
                raise ValueError("embedding dimension is required")
        return self


class ActiveConfigurationResponse(APIModel):
    models: dict[str, StageConfiguration]
    limits: dict[str, int]
    model_overrides_active: bool = False


class ReprocessRequest(APIModel):
    force: bool = False


class DeletionResponse(APIModel):
    document_id: uuid.UUID
    status: Literal["deleted"]
    assertions_deactivated: int


class GraphNeighborhoodQuery(APIModel):
    node_ids: list[uuid.UUID] = Field(min_length=1, max_length=20)
    max_hops: int = Field(default=2, ge=0, le=3)
    max_nodes: int = Field(default=80, ge=1, le=500)
    max_edges: int = Field(default=160, ge=0, le=1_000)

    @model_validator(mode="after")
    def unique_nodes(self) -> GraphNeighborhoodQuery:
        self.node_ids = list(dict.fromkeys(self.node_ids))
        return self
