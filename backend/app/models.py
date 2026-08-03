from __future__ import annotations

import enum
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import Mapped, mapped_column, relationship, synonym
from sqlalchemy.types import TypeDecorator

from app.database import Base


class StringEnum(enum.StrEnum):
    pass


class SourceType(StringEnum):
    LOCAL_FILE = "local_file"
    URL = "url"


class DocumentStatus(StringEnum):
    PENDING = "pending"
    PROCESSING = "processing"
    READY = "ready"
    FAILED = "failed"
    DELETED = "deleted"


class JobKind(StringEnum):
    INGEST = "ingest"
    REPROCESS = "reprocess"
    DEACTIVATE = "deactivate"


class JobStatus(StringEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    NO_OP = "no_op"


class ImportBatchStatus(StringEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    PARTIAL = "partial"
    FAILED = "failed"


class RunStage(StringEnum):
    EXTRACTION = "extraction"
    RESOLUTION = "resolution"
    SUMMARIZATION = "summarization"
    QUERY_PLANNING = "query_planning"
    ANSWER = "answer"
    CITATION_AUDIT = "citation_audit"
    EMBEDDING = "embedding"
    RESEARCH_MEMORY = "research_memory"


class RunStatus(StringEnum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class NodeType(StringEnum):
    DOCUMENT = "Document"
    PERSON = "Person"
    ORGANIZATION = "Organization"
    CONCEPT = "Concept"
    RESEARCH_PROBLEM = "ResearchProblem"
    METHOD = "Method"
    MODEL = "Model"
    DATASET = "Dataset"
    TASK = "Task"
    METRIC = "Metric"
    EXPERIMENT = "Experiment"
    RESULT = "Result"
    CLAIM = "Claim"
    ARTIFACT = "Artifact"


class Predicate(StringEnum):
    AUTHORED_BY = "AUTHORED_BY"
    DISCUSSES = "DISCUSSES"
    PROPOSES = "PROPOSES"
    ADDRESSES = "ADDRESSES"
    USES = "USES"
    EVALUATED_ON = "EVALUATED_ON"
    MEASURES = "MEASURES"
    REPORTS = "REPORTS"
    ASSERTS = "ASSERTS"
    SUPPORTS = "SUPPORTS"
    CONTRADICTS = "CONTRADICTS"
    QUALIFIES = "QUALIFIES"
    EXTENDS = "EXTENDS"
    COMPARES_WITH = "COMPARES_WITH"
    PART_OF = "PART_OF"
    INSTANCE_OF = "INSTANCE_OF"
    RELATED_TO = "RELATED_TO"


class AssertionKind(StringEnum):
    NODE = "node"
    EDGE = "edge"


class AssertionStatus(StringEnum):
    ACTIVE = "active"
    SUPERSEDED = "superseded"
    DEACTIVATED = "deactivated"


class EmbeddingTarget(StringEnum):
    CHUNK = "chunk"
    NODE = "node"
    CLAIM = "claim"


class QATurnStatus(StringEnum):
    PENDING = "pending"
    SUCCEEDED = "succeeded"
    COMPLETED = "completed"
    FAILED = "failed"


class ResearchMemoryStatus(StringEnum):
    ACTIVE = "active"
    ARCHIVED = "archived"


class ResearchMemoryTraitStatus(StringEnum):
    INFERRED = "inferred"
    CONFIRMED = "confirmed"
    EDITED = "edited"
    DELETED = "deleted"


class ResearchMemorySource(StringEnum):
    HEURISTIC = "heuristic"
    MODEL = "model"
    USER = "user"


class VectorCompat(TypeDecorator[list[float]]):
    """Use pgvector in PostgreSQL and JSON in SQLite-backed tests."""

    impl = JSON
    cache_ok = True

    def load_dialect_impl(self, dialect: Any) -> Any:
        if dialect.name == "postgresql":
            from pgvector.sqlalchemy import Vector

            return dialect.type_descriptor(Vector())
        return dialect.type_descriptor(JSON())

    def process_bind_param(self, value: list[float] | None, dialect: Any) -> Any:
        if value is None:
            return None
        return [float(item) for item in value]

    def process_result_value(self, value: Any, dialect: Any) -> list[float] | None:
        if value is None:
            return None
        if hasattr(value, "tolist"):
            return [float(item) for item in value.tolist()]
        return [float(item) for item in value]


def enum_column(enum_type: type[StringEnum], name: str) -> Enum:
    return Enum(enum_type, native_enum=False, length=64, name=name, validate_strings=True)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class Document(TimestampMixin, Base):
    __tablename__ = "documents"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    source_type: Mapped[SourceType] = mapped_column(
        enum_column(SourceType, "source_type"), nullable=False
    )
    source_uri: Mapped[str | None] = mapped_column(Text)
    original_filename: Mapped[str | None] = mapped_column(String(500))
    media_type: Mapped[str | None] = mapped_column(String(255))
    status: Mapped[DocumentStatus] = mapped_column(
        enum_column(DocumentStatus, "document_status"),
        default=DocumentStatus.PENDING,
        index=True,
    )
    active_version_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("document_versions.id", use_alter=True), nullable=True
    )
    metadata_json: Mapped[dict[str, Any]] = mapped_column("metadata", JSON, default=dict)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    versions: Mapped[list[DocumentVersion]] = relationship(
        back_populates="document",
        foreign_keys="DocumentVersion.document_id",
        cascade="all, delete-orphan",
        order_by="DocumentVersion.version_number",
    )


class DocumentVersion(Base):
    __tablename__ = "document_versions"
    __table_args__ = (
        UniqueConstraint("document_id", "version_number"),
        UniqueConstraint("document_id", "content_hash"),
        Index("ix_document_versions_hash", "content_hash"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    document_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("documents.id", ondelete="CASCADE"), index=True
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    byte_size: Mapped[int] = mapped_column(Integer, nullable=False)
    media_type: Mapped[str] = mapped_column(String(255), nullable=False)
    storage_path: Mapped[str] = mapped_column(Text, nullable=False)
    source_etag: Mapped[str | None] = mapped_column(String(500))
    source_last_modified: Mapped[str | None] = mapped_column(String(500))
    fetch_metadata: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    parser_name: Mapped[str | None] = mapped_column(String(100))
    parser_version: Mapped[str | None] = mapped_column(String(100))
    parse_warnings: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    is_active: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    document: Mapped[Document] = relationship(back_populates="versions", foreign_keys=[document_id])
    sections: Mapped[list[Section]] = relationship(
        back_populates="document_version", cascade="all, delete-orphan"
    )


class Section(Base):
    __tablename__ = "sections"
    __table_args__ = (UniqueConstraint("document_version_id", "ordinal"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    document_version_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("document_versions.id", ondelete="CASCADE"), index=True
    )
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    heading: Mapped[str | None] = mapped_column(Text)
    heading_path: Mapped[list[str]] = mapped_column(JSON, default=list)
    page_start: Mapped[int | None] = mapped_column(Integer)
    page_end: Mapped[int | None] = mapped_column(Integer)
    char_start: Mapped[int | None] = mapped_column(Integer)
    char_end: Mapped[int | None] = mapped_column(Integer)
    normalized_text: Mapped[str] = mapped_column(Text, nullable=False)
    metadata_json: Mapped[dict[str, Any]] = mapped_column("metadata", JSON, default=dict)

    document_version: Mapped[DocumentVersion] = relationship(back_populates="sections")
    chunks: Mapped[list[Chunk]] = relationship(
        back_populates="section", cascade="all, delete-orphan"
    )


class Chunk(Base):
    __tablename__ = "chunks"
    __table_args__ = (
        UniqueConstraint("document_version_id", "ordinal"),
        Index("ix_chunks_document_section", "document_version_id", "section_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    document_version_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("document_versions.id", ondelete="CASCADE"), index=True
    )
    section_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("sections.id", ondelete="SET NULL"), index=True
    )
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    token_count: Mapped[int | None] = mapped_column(Integer)
    char_start: Mapped[int | None] = mapped_column(Integer)
    char_end: Mapped[int | None] = mapped_column(Integer)
    page_start: Mapped[int | None] = mapped_column(Integer)
    page_end: Mapped[int | None] = mapped_column(Integer)
    metadata_json: Mapped[dict[str, Any]] = mapped_column("metadata", JSON, default=dict)

    section: Mapped[Section | None] = relationship(back_populates="chunks")


class ImportBatch(TimestampMixin, Base):
    __tablename__ = "import_batches"
    __table_args__ = (Index("ix_import_batches_status_updated", "status", "updated_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    status: Mapped[ImportBatchStatus] = mapped_column(
        enum_column(ImportBatchStatus, "import_batch_status"),
        default=ImportBatchStatus.QUEUED,
        index=True,
    )
    total_items: Mapped[int] = mapped_column(Integer, default=0)
    metadata_json: Mapped[dict[str, Any]] = mapped_column("metadata", JSON, default=dict)

    items: Mapped[list[ImportBatchItem]] = relationship(
        back_populates="batch",
        cascade="all, delete-orphan",
        order_by="ImportBatchItem.ordinal",
    )


class ImportBatchItem(TimestampMixin, Base):
    __tablename__ = "import_batch_items"
    __table_args__ = (
        UniqueConstraint("batch_id", "ordinal"),
        Index("ix_import_batch_items_batch_status", "batch_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    batch_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("import_batches.id", ondelete="CASCADE"), index=True
    )
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    source_type: Mapped[SourceType] = mapped_column(
        enum_column(SourceType, "import_batch_source_type"), nullable=False
    )
    source_label: Mapped[str] = mapped_column(Text, nullable=False)
    source_payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid,
        ForeignKey("ingestion_jobs.id", ondelete="SET NULL"),
        unique=True,
        index=True,
    )
    status: Mapped[JobStatus] = mapped_column(
        enum_column(JobStatus, "import_batch_item_status"),
        default=JobStatus.QUEUED,
        index=True,
    )
    error_message: Mapped[str | None] = mapped_column(Text)

    batch: Mapped[ImportBatch] = relationship(back_populates="items")
    job: Mapped[IngestionJob | None] = relationship(foreign_keys=[job_id])


class IngestionJob(TimestampMixin, Base):
    __tablename__ = "ingestion_jobs"
    __table_args__ = (Index("ix_jobs_claim", "status", "queued_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("documents.id", ondelete="SET NULL"), index=True
    )
    document_version_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("document_versions.id", ondelete="SET NULL"), index=True
    )
    kind: Mapped[JobKind] = mapped_column(enum_column(JobKind, "job_kind"), default=JobKind.INGEST)
    status: Mapped[JobStatus] = mapped_column(
        enum_column(JobStatus, "job_status"), default=JobStatus.QUEUED, index=True
    )
    stage: Mapped[str] = mapped_column(String(100), default="queued")
    progress: Mapped[float] = mapped_column(Float, default=0.0)
    source_payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    stage_details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    max_retries: Mapped[int] = mapped_column(Integer, default=2)
    error_code: Mapped[str | None] = mapped_column(String(100))
    error_message: Mapped[str | None] = mapped_column(Text)
    queued_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    locked_by: Mapped[str | None] = mapped_column(String(255))


class ExtractionRun(TimestampMixin, Base):
    __tablename__ = "extraction_runs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    stage: Mapped[RunStage] = mapped_column(enum_column(RunStage, "run_stage"), index=True)
    status: Mapped[RunStatus] = mapped_column(
        enum_column(RunStatus, "run_status"), default=RunStatus.PENDING, index=True
    )
    document_version_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("document_versions.id", ondelete="SET NULL"), index=True
    )
    ingestion_job_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("ingestion_jobs.id", ondelete="SET NULL"), index=True
    )
    provider: Mapped[str] = mapped_column(String(100), nullable=False)
    model_id: Mapped[str] = mapped_column(String(255), nullable=False)
    parameters: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    prompt_version: Mapped[str] = mapped_column(String(100), nullable=False)
    schema_version: Mapped[str] = mapped_column(String(100), nullable=False)
    input_hash: Mapped[str | None] = mapped_column(String(64))
    output_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    estimated_cost: Mapped[float | None] = mapped_column(Numeric(14, 6))
    error_message: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    metadata_json: Mapped[dict[str, Any]] = mapped_column("metadata", JSON, default=dict)


class KnowledgeNode(TimestampMixin, Base):
    __tablename__ = "knowledge_nodes"
    __table_args__ = (
        Index("ix_nodes_type_normalized", "node_type", "normalized_name"),
        UniqueConstraint("node_type", "canonical_key"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    node_type: Mapped[NodeType] = mapped_column(enum_column(NodeType, "node_type"), index=True)
    canonical_name: Mapped[str] = mapped_column(Text, nullable=False)
    normalized_name: Mapped[str] = mapped_column(String(500), nullable=False, index=True)
    canonical_key: Mapped[str] = mapped_column(String(700), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    properties: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    schema_version: Mapped[str] = mapped_column(String(100), default="1")
    created_by_run_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("extraction_runs.id", ondelete="SET NULL")
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)


class NodeAlias(Base):
    __tablename__ = "node_aliases"
    __table_args__ = (
        UniqueConstraint("knowledge_node_id", "normalized_alias"),
        Index("ix_alias_lookup", "normalized_alias"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    knowledge_node_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("knowledge_nodes.id", ondelete="CASCADE"), index=True
    )
    alias: Mapped[str] = mapped_column(Text, nullable=False)
    normalized_alias: Mapped[str] = mapped_column(String(500), nullable=False)
    language: Mapped[str | None] = mapped_column(String(20))
    confidence: Mapped[float] = mapped_column(Float, default=1.0)
    resolution_method: Mapped[str] = mapped_column(String(100), default="canonical")
    resolution_run_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("extraction_runs.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class EvidenceSpan(Base):
    __tablename__ = "evidence_spans"
    __table_args__ = (
        CheckConstraint(
            "(char_start IS NULL AND char_end IS NULL) OR "
            "(char_start IS NOT NULL AND char_end IS NOT NULL AND char_end >= char_start)",
            name="valid_char_range",
        ),
        Index("ix_evidence_document_page", "document_version_id", "page_number"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    document_version_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("document_versions.id", ondelete="CASCADE"), index=True
    )
    section_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("sections.id", ondelete="SET NULL")
    )
    chunk_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("chunks.id", ondelete="SET NULL"), index=True
    )
    page_number: Mapped[int | None] = mapped_column(Integer)
    heading_path: Mapped[list[str]] = mapped_column(JSON, default=list)
    char_start: Mapped[int | None] = mapped_column(Integer)
    char_end: Mapped[int | None] = mapped_column(Integer)
    quote: Mapped[str] = mapped_column(Text, nullable=False)
    excerpt = synonym("quote")
    locator: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class NodeMention(Base):
    __tablename__ = "node_mentions"
    __table_args__ = (
        Index("ix_mentions_document_node", "document_version_id", "knowledge_node_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    document_version_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("document_versions.id", ondelete="CASCADE"), index=True
    )
    chunk_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("chunks.id", ondelete="SET NULL")
    )
    evidence_span_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("evidence_spans.id", ondelete="SET NULL")
    )
    knowledge_node_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("knowledge_nodes.id", ondelete="SET NULL"), index=True
    )
    extraction_run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("extraction_runs.id", ondelete="CASCADE"), index=True
    )
    surface_form: Mapped[str] = mapped_column(Text, nullable=False)
    normalized_surface: Mapped[str] = mapped_column(String(500), nullable=False)
    proposed_type: Mapped[NodeType] = mapped_column(enum_column(NodeType, "mention_node_type"))
    description: Mapped[str | None] = mapped_column(Text)
    extraction_confidence: Mapped[float | None] = mapped_column(Float)
    resolution_confidence: Mapped[float | None] = mapped_column(Float)
    resolution_status: Mapped[str] = mapped_column(String(50), default="pending", index=True)
    resolution_candidates: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    resolution_explanation: Mapped[str | None] = mapped_column(Text)
    properties: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class KnowledgeEdge(TimestampMixin, Base):
    __tablename__ = "knowledge_edges"
    __table_args__ = (
        UniqueConstraint(
            "source_node_id",
            "target_node_id",
            "predicate",
            "raw_predicate",
            "schema_version",
        ),
        Index("ix_edges_source_predicate", "source_node_id", "predicate"),
        Index("ix_edges_target_predicate", "target_node_id", "predicate"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    source_node_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("knowledge_nodes.id", ondelete="RESTRICT"), index=True
    )
    target_node_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("knowledge_nodes.id", ondelete="RESTRICT"), index=True
    )
    predicate: Mapped[Predicate] = mapped_column(
        enum_column(Predicate, "edge_predicate"), index=True
    )
    raw_predicate: Mapped[str] = mapped_column(String(255), default="")
    qualifiers: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    schema_version: Mapped[str] = mapped_column(String(100), default="1")
    created_by_run_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("extraction_runs.id", ondelete="SET NULL")
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)


class Assertion(Base):
    __tablename__ = "assertions"
    __table_args__ = (
        CheckConstraint(
            "(knowledge_node_id IS NOT NULL AND knowledge_edge_id IS NULL) OR "
            "(knowledge_node_id IS NULL AND knowledge_edge_id IS NOT NULL)",
            name="exactly_one_target",
        ),
        Index("ix_assertions_active_edge", "knowledge_edge_id", "status"),
        Index("ix_assertions_active_node", "knowledge_node_id", "status"),
        Index("ix_assertions_source", "document_version_id", "evidence_span_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    kind: Mapped[AssertionKind] = mapped_column(enum_column(AssertionKind, "assertion_kind"))
    knowledge_node_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("knowledge_nodes.id", ondelete="RESTRICT"), index=True
    )
    knowledge_edge_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("knowledge_edges.id", ondelete="RESTRICT"), index=True
    )
    document_version_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("document_versions.id", ondelete="CASCADE"), index=True
    )
    evidence_span_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("evidence_spans.id", ondelete="CASCADE"), index=True
    )
    extraction_run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("extraction_runs.id", ondelete="RESTRICT"), index=True
    )
    status: Mapped[AssertionStatus] = mapped_column(
        enum_column(AssertionStatus, "assertion_status"),
        default=AssertionStatus.ACTIVE,
        index=True,
    )
    confidence: Mapped[float | None] = mapped_column(Float)
    qualifiers: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    assertion_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    superseded_by_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("assertions.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    deactivated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    @hybrid_property
    def is_active(self) -> bool:
        return self.status == AssertionStatus.ACTIVE

    @is_active.inplace.expression
    @classmethod
    def _is_active_expression(cls) -> Any:
        return cls.status == AssertionStatus.ACTIVE


class Embedding(Base):
    __tablename__ = "embeddings"
    __table_args__ = (
        UniqueConstraint("target_type", "target_id", "namespace", "content_hash"),
        Index("ix_embeddings_target", "target_type", "target_id"),
        Index("ix_embeddings_namespace", "namespace"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    target_type: Mapped[EmbeddingTarget] = mapped_column(
        enum_column(EmbeddingTarget, "embedding_target")
    )
    target_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    namespace: Mapped[str] = mapped_column(String(255), nullable=False)
    provider: Mapped[str] = mapped_column(String(100), nullable=False)
    model_id: Mapped[str] = mapped_column(String(255), nullable=False)
    dimensions: Mapped[int] = mapped_column(Integer, nullable=False)
    vector: Mapped[list[float]] = mapped_column(VectorCompat, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    run_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("extraction_runs.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class QASession(TimestampMixin, Base):
    __tablename__ = "qa_sessions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    title: Mapped[str | None] = mapped_column(String(500))
    metadata_json: Mapped[dict[str, Any]] = mapped_column("metadata", JSON, default=dict)

    turns: Mapped[list[QATurn]] = relationship(
        back_populates="session", cascade="all, delete-orphan"
    )


class QATurn(Base):
    __tablename__ = "qa_turns"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    qa_session_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("qa_sessions.id", ondelete="CASCADE"), index=True
    )
    question: Mapped[str] = mapped_column(Text, nullable=False)
    include_model_prior: Mapped[bool] = mapped_column(Boolean, default=True)
    status: Mapped[QATurnStatus] = mapped_column(
        enum_column(QATurnStatus, "qa_turn_status"), default=QATurnStatus.PENDING
    )
    knowledge_base_answer: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    conflicts: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    coverage_note: Mapped[str | None] = mapped_column(Text)
    model_prior_supplement: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    retrieved_subgraph: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    retrieved_assertion_ids: Mapped[list[str]] = mapped_column(JSON, default=list)
    retrieval_payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    answer_payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    audit_payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    material_scope: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    query_run_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("extraction_runs.id", ondelete="SET NULL")
    )
    answer_run_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("extraction_runs.id", ondelete="SET NULL")
    )
    citation_audit_run_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("extraction_runs.id", ondelete="SET NULL")
    )
    error_message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    session: Mapped[QASession] = relationship(back_populates="turns")
    citations: Mapped[list[AnswerCitation]] = relationship(
        back_populates="qa_turn", cascade="all, delete-orphan"
    )
    search_document: Mapped[QATurnSearchDocument | None] = relationship(
        back_populates="turn", cascade="all, delete-orphan", uselist=False
    )
    search_terms: Mapped[list[QATurnSearchTerm]] = relationship(
        back_populates="turn", cascade="all, delete-orphan"
    )


class AnswerCitation(Base):
    __tablename__ = "answer_citations"
    __table_args__ = (
        UniqueConstraint("qa_turn_id", "segment_index", "assertion_id", "evidence_span_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    qa_turn_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("qa_turns.id", ondelete="CASCADE"), index=True
    )
    segment_index: Mapped[int] = mapped_column(Integer, nullable=False)
    assertion_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("assertions.id", ondelete="RESTRICT"), index=True
    )
    evidence_span_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("evidence_spans.id", ondelete="RESTRICT"), index=True
    )
    graph_path_ids: Mapped[list[str]] = mapped_column(JSON, default=list)
    quote_snapshot: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    qa_turn: Mapped[QATurn] = relationship(back_populates="citations")


class QATurnSearchDocument(Base):
    __tablename__ = "qa_turn_search_documents"

    turn_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("qa_turns.id", ondelete="CASCADE"),
        primary_key=True,
    )
    question_text: Mapped[str] = mapped_column(Text, nullable=False)
    answer_text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    conflict_text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    normalized_text: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    turn: Mapped[QATurn] = relationship(back_populates="search_document")


class QATurnSearchTerm(Base):
    __tablename__ = "qa_turn_search_terms"
    __table_args__ = (
        UniqueConstraint("turn_id", "term", "field"),
        Index("ix_qa_turn_search_terms_term_weight", "term", "weight"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    turn_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("qa_turns.id", ondelete="CASCADE"), index=True
    )
    term: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    field: Mapped[str] = mapped_column(String(32), nullable=False)
    weight: Mapped[float] = mapped_column(Float, nullable=False)

    turn: Mapped[QATurn] = relationship(back_populates="search_terms")


class ResearchMemoryTopic(TimestampMixin, Base):
    __tablename__ = "research_memory_topics"
    __table_args__ = (UniqueConstraint("topic_key"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    topic_key: Mapped[str] = mapped_column(String(240), nullable=False, index=True)
    display_label: Mapped[str] = mapped_column(String(240), nullable=False)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    turn_count: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[ResearchMemoryStatus] = mapped_column(
        enum_column(ResearchMemoryStatus, "research_memory_topic_status"),
        default=ResearchMemoryStatus.ACTIVE,
        index=True,
    )

    supports: Mapped[list[ResearchMemoryTopicSupport]] = relationship(
        back_populates="topic", cascade="all, delete-orphan"
    )


class ResearchMemoryTopicSupport(Base):
    __tablename__ = "research_memory_topic_support"
    __table_args__ = (UniqueConstraint("topic_id", "turn_id"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    topic_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("research_memory_topics.id", ondelete="CASCADE"), index=True
    )
    turn_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("qa_turns.id", ondelete="CASCADE"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    topic: Mapped[ResearchMemoryTopic] = relationship(back_populates="supports")


class ResearchMemoryTrait(TimestampMixin, Base):
    __tablename__ = "research_memory_traits"
    __table_args__ = (
        UniqueConstraint("trait_kind", "label"),
        Index("ix_research_memory_traits_status_confidence", "status", "confidence"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    trait_kind: Mapped[str] = mapped_column(String(100), nullable=False)
    label: Mapped[str] = mapped_column(String(300), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    source: Mapped[ResearchMemorySource] = mapped_column(
        enum_column(ResearchMemorySource, "research_memory_source"),
        default=ResearchMemorySource.HEURISTIC,
    )
    status: Mapped[ResearchMemoryTraitStatus] = mapped_column(
        enum_column(ResearchMemoryTraitStatus, "research_memory_trait_status"),
        default=ResearchMemoryTraitStatus.INFERRED,
        index=True,
    )

    supports: Mapped[list[ResearchMemoryTraitSupport]] = relationship(
        back_populates="trait", cascade="all, delete-orphan"
    )


class ResearchMemoryTraitSupport(Base):
    __tablename__ = "research_memory_trait_support"
    __table_args__ = (UniqueConstraint("trait_id", "turn_id"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    trait_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("research_memory_traits.id", ondelete="CASCADE"), index=True
    )
    turn_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("qa_turns.id", ondelete="CASCADE"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    trait: Mapped[ResearchMemoryTrait] = relationship(back_populates="supports")


class ResearchMemorySnapshot(Base):
    __tablename__ = "research_memory_snapshots"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    recent_exploration_summary: Mapped[str] = mapped_column(Text, nullable=False)
    attention_deltas: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    unresolved_patterns: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    synthesis_metadata: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )


# Compatibility alias for callers that describe all stage invocations as model runs.
ModelRun = ExtractionRun
