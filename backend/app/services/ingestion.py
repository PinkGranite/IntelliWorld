from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import tempfile
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import models
from app.config import Settings, get_settings
from app.providers import (
    ProviderConfigurationError,
    ProviderRegistry,
    StructuredOutputError,
)
from app.schemas import ImportResult

from .chunking import DocumentChunk, chunk_document
from .graph_publish import (
    NodeType,
    PublishEvidence,
    PublishNode,
    PublishRelation,
    publish_graph_patch,
    validate_graph_patch,
)
from .parsers import SafeUrlFetcher, parse_document, validate_public_url
from .resolution import (
    CanonicalCandidate,
    IncrementalResolver,
    MentionToResolve,
    normalize_entity_name,
)

EXTRACTION_SCHEMA_VERSION: Literal["graph-extraction-v1"] = "graph-extraction-v1"
EXTRACTION_PROMPT_VERSION = "research-graph-v2"
RESOLUTION_PROMPT_VERSION = "entity-resolution-v1"
PARSER_VERSION = "1"
MAX_CHUNK_EXTRACTION_ATTEMPTS = 2


class EvidenceDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start_offset: int = Field(ge=0)
    end_offset: int = Field(ge=0)
    quote: str = Field(min_length=1)


class MentionDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    local_id: str = Field(min_length=1)
    node_type: NodeType
    name: str = Field(min_length=1)
    description: str | None = None
    aliases: list[str] = Field(default_factory=list)
    identifiers: dict[str, str] = Field(default_factory=dict)
    confidence: float | None = Field(default=None, ge=0, le=1)
    evidence: EvidenceDraft


class ClaimDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    local_id: str = Field(min_length=1)
    text: str = Field(min_length=1)
    qualifiers: dict[str, str] = Field(default_factory=dict)
    confidence: float | None = Field(default=None, ge=0, le=1)
    evidence: EvidenceDraft


class RelationDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_local_id: str = Field(min_length=1)
    target_local_id: str = Field(min_length=1)
    predicate: str = Field(min_length=1)
    confidence: float | None = Field(default=None, ge=0, le=1)
    evidence: EvidenceDraft


class ChunkExtraction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["graph-extraction-v1"] = EXTRACTION_SCHEMA_VERSION
    mentions: list[MentionDraft] = Field(default_factory=list)
    claims: list[ClaimDraft] = Field(default_factory=list)
    relations: list[RelationDraft] = Field(default_factory=list)

    @model_validator(mode="after")
    def endpoint_integrity(self) -> ChunkExtraction:
        local_ids = [item.local_id for item in self.mentions]
        local_ids.extend(item.local_id for item in self.claims)
        if len(local_ids) != len(set(local_ids)):
            raise ValueError("extraction local IDs must be unique within a chunk")
        known = set(local_ids)
        for relation in self.relations:
            if relation.source_local_id not in known or relation.target_local_id not in known:
                raise ValueError("relation endpoint was not extracted in this chunk")
        return self


@dataclass(slots=True)
class _ExtractedChunk:
    chunk: models.Chunk
    source: DocumentChunk
    extraction: ChunkExtraction
    run: models.ExtractionRun


class IngestionService:
    def __init__(self, session: AsyncSession, settings: Settings | None = None) -> None:
        self.session = session
        self.settings = settings or get_settings()

    async def enqueue_file(
        self,
        *,
        filename: str,
        content: bytes,
        media_type: str | None,
    ) -> ImportResult:
        if not content:
            raise ValueError("uploaded file is empty")
        if len(content) > self.settings.max_upload_bytes:
            raise ValueError(f"file exceeds the {self.settings.max_upload_bytes}-byte limit")
        normalized_filename = _safe_filename(filename)
        content_hash = hashlib.sha256(content).hexdigest()
        duplicate = await self.session.scalar(
            select(models.DocumentVersion).where(
                models.DocumentVersion.content_hash == content_hash
            )
        )
        if duplicate is not None:
            job = models.IngestionJob(
                document_id=duplicate.document_id,
                document_version_id=duplicate.id,
                kind=models.JobKind.INGEST,
                status=models.JobStatus.NO_OP,
                stage="duplicate",
                progress=1,
                source_payload={"kind": "file", "filename": normalized_filename},
                stage_details={"content_hash": content_hash, "duplicate": True},
                completed_at=datetime.now(UTC),
            )
            self.session.add(job)
            await self.session.commit()
            return ImportResult(
                job_id=job.id,
                document_id=duplicate.document_id,
                document_version_id=duplicate.id,
                status=models.JobStatus.NO_OP.value,
                duplicate=True,
                message="Identical content is already present.",
            )

        document = await self.session.scalar(
            select(models.Document)
            .where(
                models.Document.source_type == models.SourceType.LOCAL_FILE,
                models.Document.original_filename == normalized_filename,
                models.Document.deleted_at.is_(None),
            )
            .order_by(models.Document.created_at.desc())
        )
        if document is None:
            document = models.Document(
                title=Path(normalized_filename).stem or normalized_filename,
                source_type=models.SourceType.LOCAL_FILE,
                original_filename=normalized_filename,
                media_type=media_type,
                status=models.DocumentStatus.PENDING,
            )
            self.session.add(document)
            await self.session.flush()

        storage_path = await _store_source(
            self.settings.data_dir,
            content_hash,
            content,
            suffix=Path(normalized_filename).suffix,
        )
        version_number = await _next_version_number(self.session, document.id)
        version = models.DocumentVersion(
            document_id=document.id,
            version_number=version_number,
            content_hash=content_hash,
            byte_size=len(content),
            media_type=media_type or _media_type_for_name(normalized_filename),
            storage_path=str(storage_path),
            fetch_metadata={"filename": normalized_filename},
            is_active=False,
        )
        self.session.add(version)
        await self.session.flush()
        job = models.IngestionJob(
            document_id=document.id,
            document_version_id=version.id,
            kind=models.JobKind.INGEST,
            status=models.JobStatus.QUEUED,
            stage="queued",
            progress=0,
            source_payload={
                "kind": "file",
                "filename": normalized_filename,
                "storage_path": str(storage_path),
                "media_type": version.media_type,
            },
        )
        self.session.add(job)
        await self.session.commit()
        return ImportResult(
            job_id=job.id,
            document_id=document.id,
            document_version_id=version.id,
            status=models.JobStatus.QUEUED.value,
            message="Document ingestion queued.",
        )

    async def enqueue_url(self, url: str) -> ImportResult:
        await validate_public_url(url)
        document = await self.session.scalar(
            select(models.Document).where(
                models.Document.source_type == models.SourceType.URL,
                models.Document.source_uri == url,
                models.Document.deleted_at.is_(None),
            )
        )
        if document is None:
            document = models.Document(
                title=_url_title(url),
                source_type=models.SourceType.URL,
                source_uri=url,
                status=models.DocumentStatus.PENDING,
            )
            self.session.add(document)
            await self.session.flush()
        job = models.IngestionJob(
            document_id=document.id,
            kind=models.JobKind.INGEST,
            status=models.JobStatus.QUEUED,
            stage="queued",
            progress=0,
            source_payload={"kind": "url", "url": url},
        )
        self.session.add(job)
        await self.session.commit()
        return ImportResult(
            job_id=job.id,
            document_id=document.id,
            status=models.JobStatus.QUEUED.value,
            message="URL ingestion queued.",
        )


async def process_job(
    session_factory: async_sessionmaker[AsyncSession],
    job_id: UUID,
    settings: Settings | None = None,
    registry: ProviderRegistry | None = None,
) -> None:
    settings = settings or get_settings()
    if registry is None:
        from app.services.runtime_config import runtime_settings

        registry = ProviderRegistry.from_settings(runtime_settings(settings))
    async with session_factory() as session:
        job = await session.get(models.IngestionJob, job_id)
        if job is None:
            raise LookupError(f"ingestion job {job_id} no longer exists")
        if job.status not in {models.JobStatus.RUNNING, models.JobStatus.QUEUED}:
            return
        try:
            await _run_job(session, job, settings, registry)
            if job.status != models.JobStatus.NO_OP:
                job.status = models.JobStatus.SUCCEEDED
                job.stage = "complete"
                job.progress = 1
                job.completed_at = datetime.now(UTC)
            job.locked_at = None
            job.locked_by = None
            await session.commit()
        except Exception as exc:
            await session.rollback()
            job = await session.get(models.IngestionJob, job_id)
            if job is not None:
                if isinstance(
                    exc,
                    (ProviderConfigurationError, StructuredOutputError, ValueError),
                ):
                    # Repeating the entire document cannot repair deterministic
                    # schema/configuration/evidence failures and only spends more.
                    job.retry_count = job.max_retries
                else:
                    job.retry_count += 1
                job.status = models.JobStatus.FAILED
                job.stage = "failed"
                job.error_code = type(exc).__name__
                job.error_message = str(exc)[:4_000]
                job.completed_at = datetime.now(UTC)
                job.locked_at = None
                job.locked_by = None
                document = (
                    await session.get(models.Document, job.document_id) if job.document_id else None
                )
                if document is not None:
                    document.status = models.DocumentStatus.FAILED
                await session.commit()
            raise


async def _run_job(
    session: AsyncSession,
    job: models.IngestionJob,
    settings: Settings,
    registry: ProviderRegistry,
) -> None:
    job.started_at = job.started_at or datetime.now(UTC)
    job.status = models.JobStatus.RUNNING
    document = await session.get(models.Document, job.document_id)
    if document is None:
        raise LookupError("job document no longer exists")
    document.status = models.DocumentStatus.PROCESSING

    version = await _prepare_version(session, job, document, settings)
    if version is None:
        return
    job.document_version_id = version.id
    await _set_stage(session, job, "parse", 0.08)
    source_content = await asyncio.to_thread(Path(version.storage_path).read_bytes)
    parsed = parse_document(
        source_content,
        filename=document.original_filename or document.source_uri,
        media_type=version.media_type,
    )
    if any((section.page_number or 0) > settings.max_document_pages for section in parsed.sections):
        raise ValueError("document exceeds configured PDF page limit")
    version.parser_name = f"intelliworld-{parsed.media_type}"
    version.parser_version = PARSER_VERSION
    version.parse_warnings = [{"message": warning} for warning in parsed.warnings]
    if parsed.title and (
        not document.title or document.title == _url_title(document.source_uri or "")
    ):
        document.title = parsed.title[:500]

    chunks = chunk_document(
        parsed,
        target_chars=settings.chunk_target_chars,
        max_chars=settings.chunk_max_chars,
        overlap_paragraphs=settings.chunk_overlap_paragraphs,
    )
    if len(chunks) > settings.max_chunks_per_document:
        raise ValueError("document exceeds configured chunk limit")
    persisted_chunks = await _persist_sections_and_chunks(session, version, parsed.sections, chunks)

    await _set_stage(session, job, "extract", 0.18)
    extracted = await _extract_chunks(session, job, version, chunks, persisted_chunks, registry)
    await _set_stage(session, job, "resolve", 0.58)
    patch, resolution_run = await _resolve_and_build_patch(
        session, job, version, extracted, registry
    )
    await _set_stage(session, job, "embedding", 0.72)
    embedding_count = await _embed_chunks(session, job, version, persisted_chunks, registry)
    # Everything above is durable staging. Publication and version activation are
    # the final transaction, so a failed publish cannot expose a partial graph.
    await _set_stage(session, job, "publish", 0.90)
    publish_counts = await publish_graph_patch(
        session,
        extraction_run_id=resolution_run.id,
        document_version_id=version.id,
        patch=patch,
    )
    resolution_run.output_json = {
        **(resolution_run.output_json or {}),
        "publish_counts": publish_counts,
        "node_count": len(patch.nodes),
        "relation_count": len(patch.relations),
    }
    resolution_run.status = models.RunStatus.SUCCEEDED
    resolution_run.completed_at = datetime.now(UTC)

    await _activate_version(
        session,
        document,
        version,
        {group.run.id for group in extracted},
    )
    document.status = models.DocumentStatus.READY
    document.media_type = version.media_type
    job.stage_details = {
        **(job.stage_details or {}),
        "chunks": len(persisted_chunks),
        "nodes": len(patch.nodes),
        "relations": len(patch.relations),
        "embeddings": embedding_count,
        **publish_counts,
    }
    await session.flush()


async def _prepare_version(
    session: AsyncSession,
    job: models.IngestionJob,
    document: models.Document,
    settings: Settings,
) -> models.DocumentVersion | None:
    if job.kind == models.JobKind.REPROCESS:
        if job.document_version_id is None:
            raise ValueError("reprocess job has no document version")
        return await session.get(models.DocumentVersion, job.document_version_id)
    payload = job.source_payload or {}
    if payload.get("kind") != "url":
        if job.document_version_id is None:
            raise ValueError("file job has no document version")
        return await session.get(models.DocumentVersion, job.document_version_id)

    await _set_stage(session, job, "fetch", 0.02)
    fetched = await SafeUrlFetcher(max_bytes=settings.max_url_bytes).fetch(payload["url"])
    existing = await session.scalar(
        select(models.DocumentVersion).where(
            models.DocumentVersion.document_id == document.id,
            models.DocumentVersion.content_hash == fetched.content_hash,
        )
    )
    if existing is not None:
        job.document_version_id = existing.id
        job.status = models.JobStatus.NO_OP
        job.stage = "duplicate"
        job.progress = 1
        job.completed_at = datetime.now(UTC)
        job.stage_details = {"content_hash": fetched.content_hash, "duplicate": True}
        document.status = (
            models.DocumentStatus.READY
            if document.active_version_id
            else models.DocumentStatus.PENDING
        )
        return None
    suffix = Path(fetched.final_url.split("?", 1)[0]).suffix
    storage_path = await _store_source(
        settings.data_dir,
        fetched.content_hash,
        fetched.content,
        suffix=suffix,
    )
    version = models.DocumentVersion(
        document_id=document.id,
        version_number=await _next_version_number(session, document.id),
        content_hash=fetched.content_hash,
        byte_size=len(fetched.content),
        media_type=fetched.media_type,
        storage_path=str(storage_path),
        source_etag=fetched.etag,
        source_last_modified=fetched.last_modified,
        fetch_metadata={"requested_url": payload["url"], "final_url": fetched.final_url},
        is_active=False,
    )
    session.add(version)
    await session.flush()
    job.document_version_id = version.id
    return version


async def _persist_sections_and_chunks(
    session: AsyncSession,
    version: models.DocumentVersion,
    sections: tuple[Any, ...],
    chunks: tuple[DocumentChunk, ...],
) -> list[models.Chunk]:
    existing = list(
        (
            await session.scalars(
                select(models.Chunk)
                .where(models.Chunk.document_version_id == version.id)
                .order_by(models.Chunk.ordinal)
            )
        ).all()
    )
    if existing:
        return existing
    section_models: dict[int, models.Section] = {}
    for section in sections:
        section_row = models.Section(
            document_version_id=version.id,
            ordinal=section.ordinal,
            heading=section.heading,
            heading_path=list(section.heading_path),
            page_start=section.page_number,
            page_end=section.page_number,
            char_start=section.source_start,
            char_end=section.source_end,
            normalized_text=section.text,
            metadata_json={"kind": section.kind},
        )
        session.add(section_row)
        await session.flush()
        section_models[section.ordinal] = section_row
    result: list[models.Chunk] = []
    for chunk in chunks:
        chunk_row = models.Chunk(
            document_version_id=version.id,
            section_id=section_models[chunk.section_ordinal].id,
            ordinal=chunk.ordinal,
            text=chunk.text,
            content_hash=hashlib.sha256(chunk.text.encode("utf-8")).hexdigest(),
            token_count=max(1, len(chunk.text.split())),
            char_start=chunk.start_offset,
            char_end=chunk.end_offset,
            page_start=chunk.page_number,
            page_end=chunk.page_number,
            metadata_json={"heading_path": list(chunk.heading_path)},
        )
        session.add(chunk_row)
        result.append(chunk_row)
    await session.flush()
    return result


async def _extract_chunks(
    session: AsyncSession,
    job: models.IngestionJob,
    version: models.DocumentVersion,
    sources: tuple[DocumentChunk, ...],
    chunks: list[models.Chunk],
    registry: ProviderRegistry,
) -> list[_ExtractedChunk]:
    provider = registry.generation("extraction")
    result: list[_ExtractedChunk] = []
    for index, (source, chunk) in enumerate(zip(sources, chunks, strict=True)):
        run = await session.scalar(
            select(models.ExtractionRun)
            .where(
                models.ExtractionRun.stage == models.RunStage.EXTRACTION,
                models.ExtractionRun.status == models.RunStatus.SUCCEEDED,
                models.ExtractionRun.document_version_id == version.id,
                models.ExtractionRun.provider == provider.provider_name,
                models.ExtractionRun.model_id == provider.model,
                models.ExtractionRun.prompt_version == EXTRACTION_PROMPT_VERSION,
                models.ExtractionRun.schema_version == EXTRACTION_SCHEMA_VERSION,
                models.ExtractionRun.input_hash == chunk.content_hash,
                models.ExtractionRun.output_json.is_not(None),
            )
            .order_by(models.ExtractionRun.completed_at.desc())
            .limit(1)
        )
        extraction: ChunkExtraction | None = None
        if run is not None and run.output_json is not None:
            try:
                extraction = _align_evidence_offsets(
                    ChunkExtraction.model_validate(run.output_json),
                    source.text,
                )
                _validate_evidence(extraction, source.text)
            except ValueError:
                # A cached run is reusable only when its evidence still validates
                # against the exact current chunk text.
                run = None

        if run is None:
            run = models.ExtractionRun(
                stage=models.RunStage.EXTRACTION,
                status=models.RunStatus.RUNNING,
                document_version_id=version.id,
                ingestion_job_id=job.id,
                provider=provider.provider_name,
                model_id=provider.model,
                parameters={"temperature": 0},
                prompt_version=EXTRACTION_PROMPT_VERSION,
                schema_version=EXTRACTION_SCHEMA_VERSION,
                input_hash=chunk.content_hash,
                started_at=datetime.now(UTC),
                metadata_json={"chunk_id": str(chunk.id), "chunk_ordinal": chunk.ordinal},
            )
            session.add(run)
            await session.flush()
            started = time.monotonic()
            input_tokens = 0
            output_tokens = 0
            estimated_cost = 0.0
            has_cost = False
            request_ids: list[str] = []
            attempt_errors: list[str] = []
            attempt_count = 0
            dropped_unverifiable = 0
            for attempt in range(MAX_CHUNK_EXTRACTION_ATTEMPTS):
                attempt_count = attempt + 1
                retry_instruction = ""
                if attempt:
                    retry_instruction = (
                        "\n\nA previous attempt was rejected. Start over with fewer "
                        "objects: at most 4 mentions, 3 claims, and 4 relations. Every "
                        "evidence quote must be a short, continuous sequence copied "
                        "character-for-character from CHUNK_TEXT, without paraphrasing, "
                        "joining passages, or ellipses."
                    )
                try:
                    generated = await provider.generate_structured(
                        _extraction_system_prompt() + retry_instruction,
                        _extraction_user_prompt(source),
                        ChunkExtraction,
                    )
                    input_tokens += generated.usage.input_tokens
                    output_tokens += generated.usage.output_tokens
                    if generated.usage.estimated_cost_usd is not None:
                        estimated_cost += generated.usage.estimated_cost_usd
                        has_cost = True
                    if generated.request_id:
                        request_ids.append(generated.request_id)
                    candidate = ChunkExtraction.model_validate(generated.data)
                    extraction = _align_evidence_offsets(candidate, source.text)
                    _validate_evidence(extraction, source.text)
                    break
                except StructuredOutputError as exc:
                    attempt_errors.append(type(exc).__name__)
                    if attempt == MAX_CHUNK_EXTRACTION_ATTEMPTS - 1:
                        raise
                except ValueError as exc:
                    attempt_errors.append(type(exc).__name__)
                    if attempt == MAX_CHUNK_EXTRACTION_ATTEMPTS - 1:
                        extraction, dropped_unverifiable = (
                            _filter_and_align_extraction(
                                ChunkExtraction.model_validate(generated.data),
                                source.text,
                            )
                        )
                        break
            if extraction is None:
                raise ValueError("chunk extraction produced no validated output")
            run.parameters = {
                "temperature": 0,
                "attempts": attempt_count,
            }
            run.metadata_json = {
                **(run.metadata_json or {}),
                "request_ids": request_ids,
                "rejected_attempts": attempt_errors,
                "dropped_unverifiable_objects": dropped_unverifiable,
            }
            run.status = models.RunStatus.SUCCEEDED
            run.output_json = extraction.model_dump(mode="json")
            run.input_tokens = input_tokens
            run.output_tokens = output_tokens
            run.estimated_cost = estimated_cost if has_cost else None
            run.latency_ms = int((time.monotonic() - started) * 1000)
            run.completed_at = datetime.now(UTC)

        if extraction is None:
            raise ValueError("cached chunk extraction produced no validated output")
        _validate_evidence(extraction, source.text)
        result.append(_ExtractedChunk(chunk=chunk, source=source, extraction=extraction, run=run))
        job.progress = 0.18 + 0.38 * ((index + 1) / max(1, len(chunks)))
        # A later chunk failure should resume from validated work instead of
        # paying to re-extract the whole document.
        await session.commit()
    return result


async def _resolve_and_build_patch(
    session: AsyncSession,
    job: models.IngestionJob,
    version: models.DocumentVersion,
    extracted: list[_ExtractedChunk],
    registry: ProviderRegistry,
) -> tuple[Any, models.ExtractionRun]:
    provider = registry.generation("resolution")
    run = models.ExtractionRun(
        stage=models.RunStage.RESOLUTION,
        status=models.RunStatus.RUNNING,
        document_version_id=version.id,
        ingestion_job_id=job.id,
        provider=provider.provider_name,
        model_id=provider.model,
        parameters={"max_candidates": 8},
        prompt_version=RESOLUTION_PROMPT_VERSION,
        schema_version="entity-resolution-v1",
        started_at=datetime.now(UTC),
    )
    session.add(run)
    await session.flush()

    mentions: list[MentionToResolve] = []
    item_by_local: dict[str, tuple[Any, _ExtractedChunk]] = {}
    for group in extracted:
        prefix = f"c{group.chunk.ordinal}:"
        for item in group.extraction.mentions:
            local_id = prefix + item.local_id
            mentions.append(
                MentionToResolve(
                    local_id=local_id,
                    name=item.name,
                    node_type=item.node_type.value,
                    description=item.description,
                    identifiers=item.identifiers,
                )
            )
            item_by_local[local_id] = (item, group)
        for claim in group.extraction.claims:
            local_id = prefix + claim.local_id
            mentions.append(
                MentionToResolve(
                    local_id=local_id,
                    name=claim.text,
                    node_type=NodeType.CLAIM.value,
                    description=claim.text,
                )
            )
            item_by_local[local_id] = (claim, group)
    candidates = await _resolution_candidates(session, mentions)
    decisions = await IncrementalResolver(registry).resolve(mentions, candidates)
    decision_by_local = {item.local_id: item for item in decisions}

    evidence: list[PublishEvidence] = []
    nodes: list[PublishNode] = []
    evidence_keys: dict[tuple[str, int, int], str] = {}
    for mention in mentions:
        item, group = item_by_local[mention.local_id]
        draft = item.evidence
        evidence_key = (str(group.chunk.id), draft.start_offset, draft.end_offset)
        evidence_id = evidence_keys.get(evidence_key)
        if evidence_id is None:
            evidence_id = f"e{len(evidence)}"
            evidence_keys[evidence_key] = evidence_id
            evidence.append(
                PublishEvidence(
                    local_id=evidence_id,
                    chunk_id=str(group.chunk.id),
                    start_offset=draft.start_offset,
                    end_offset=draft.end_offset,
                    quote=draft.quote,
                    page_number=group.source.page_number,
                    heading_path=group.source.heading_path,
                )
            )
        decision = decision_by_local[mention.local_id]
        nodes.append(
            PublishNode(
                local_id=mention.local_id,
                node_type=mention.node_type,
                canonical_name=mention.name,
                description=mention.description,
                canonical_node_id=decision.canonical_node_id,
                aliases=tuple(getattr(item, "aliases", [])),
                evidence_local_id=evidence_id,
                confidence=getattr(item, "confidence", None),
                resolution_method=decision.method,
                resolution_explanation=decision.explanation,
                extraction_run_id=str(group.run.id),
                resolution_run_id=str(run.id),
            )
        )

    relations: list[PublishRelation] = []
    for group in extracted:
        prefix = f"c{group.chunk.ordinal}:"
        for relation in group.extraction.relations:
            draft = relation.evidence
            key = (str(group.chunk.id), draft.start_offset, draft.end_offset)
            evidence_id = evidence_keys.get(key)
            if evidence_id is None:
                evidence_id = f"e{len(evidence)}"
                evidence_keys[key] = evidence_id
                evidence.append(
                    PublishEvidence(
                        local_id=evidence_id,
                        chunk_id=str(group.chunk.id),
                        start_offset=draft.start_offset,
                        end_offset=draft.end_offset,
                        quote=draft.quote,
                        page_number=group.source.page_number,
                        heading_path=group.source.heading_path,
                    )
                )
            relations.append(
                PublishRelation(
                    source_local_id=prefix + relation.source_local_id,
                    target_local_id=prefix + relation.target_local_id,
                    predicate=relation.predicate,
                    raw_predicate=None,
                    evidence_local_id=evidence_id,
                    confidence=relation.confidence,
                    extraction_run_id=str(group.run.id),
                )
            )
    patch = validate_graph_patch(
        nodes=nodes,
        evidence=evidence,
        relations=relations,
        chunk_lengths={str(group.chunk.id): len(group.source.text) for group in extracted},
    )
    run.output_json = {
        "decisions": [
            {
                "local_id": decision.local_id,
                "canonical_node_id": decision.canonical_node_id,
                "create_new": decision.create_new,
                "confidence": decision.confidence,
                "method": decision.method,
                "explanation": decision.explanation,
                "candidate_ids": list(decision.candidate_ids),
                "provider": decision.provider,
                "model": decision.model,
            }
            for decision in decisions
        ]
    }
    return patch, run


async def _resolution_candidates(
    session: AsyncSession, mentions: list[MentionToResolve]
) -> list[CanonicalCandidate]:
    types = {item.node_type for item in mentions}
    terms = {
        normalize_entity_name(item.name).split()[0]
        for item in mentions
        if normalize_entity_name(item.name)
    }
    clauses = [
        models.KnowledgeNode.normalized_name.like(f"%{_escape_like(term)}%", escape="\\")
        for term in sorted(terms)
    ]
    statement = (
        select(models.KnowledgeNode)
        .where(
            models.KnowledgeNode.is_active.is_(True),
            models.KnowledgeNode.node_type.in_(types),
        )
        .limit(2_000)
    )
    if clauses:
        from sqlalchemy import or_

        statement = statement.where(or_(*clauses))
    rows = list((await session.scalars(statement)).all())
    if not rows:
        return []
    aliases = list(
        (
            await session.scalars(
                select(models.NodeAlias).where(
                    models.NodeAlias.knowledge_node_id.in_([row.id for row in rows])
                )
            )
        ).all()
    )
    aliases_by_node: dict[UUID, list[str]] = {}
    for alias in aliases:
        aliases_by_node.setdefault(alias.knowledge_node_id, []).append(alias.alias)
    return [
        CanonicalCandidate(
            node_id=str(row.id),
            name=row.canonical_name,
            node_type=row.node_type.value,
            aliases=tuple(aliases_by_node.get(row.id, [])),
            description=row.description,
            identifiers=row.properties.get("identifiers", {}),
        )
        for row in rows
    ]


async def _embed_chunks(
    session: AsyncSession,
    job: models.IngestionJob,
    version: models.DocumentVersion,
    chunks: list[models.Chunk],
    registry: ProviderRegistry,
) -> int:
    provider = registry.embedding("embedding")
    run = models.ExtractionRun(
        stage=models.RunStage.EMBEDDING,
        status=models.RunStatus.RUNNING,
        document_version_id=version.id,
        ingestion_job_id=job.id,
        provider=provider.provider_name,
        model_id=provider.model,
        parameters={"batch_size": 64, "input_type": "document"},
        prompt_version="embedding-v1",
        schema_version="embedding-v1",
        started_at=datetime.now(UTC),
    )
    session.add(run)
    await session.flush()
    total_tokens = 0
    inserted = 0
    for start in range(0, len(chunks), 64):
        batch = chunks[start : start + 64]
        result = await provider.embed([chunk.text for chunk in batch], input_type="document")
        total_tokens += result.usage.total_tokens
        namespace = f"{result.provider}:{result.model}:{result.dimension}"
        existing_embeddings = set(
            (
                await session.execute(
                    select(
                        models.Embedding.target_id,
                        models.Embedding.content_hash,
                    ).where(
                        models.Embedding.target_type == models.EmbeddingTarget.CHUNK,
                        models.Embedding.target_id.in_([chunk.id for chunk in batch]),
                        models.Embedding.namespace == namespace,
                    )
                )
            ).all()
        )
        for chunk, vector in zip(batch, result.vectors, strict=True):
            if (chunk.id, chunk.content_hash) in existing_embeddings:
                continue
            session.add(
                models.Embedding(
                    target_type=models.EmbeddingTarget.CHUNK,
                    target_id=chunk.id,
                    namespace=namespace,
                    provider=result.provider,
                    model_id=result.model,
                    dimensions=result.dimension,
                    vector=vector,
                    content_hash=chunk.content_hash,
                    run_id=run.id,
                )
            )
            inserted += 1
    run.status = models.RunStatus.SUCCEEDED
    run.input_tokens = total_tokens
    run.output_tokens = 0
    run.output_json = {"embedding_count": inserted}
    run.completed_at = datetime.now(UTC)
    return inserted


async def _activate_version(
    session: AsyncSession,
    document: models.Document,
    version: models.DocumentVersion,
    active_extraction_run_ids: set[UUID],
) -> None:
    if not active_extraction_run_ids:
        raise ValueError("cannot activate a version without a successful extraction run")
    old_version_ids = list(
        (
            await session.scalars(
                select(models.DocumentVersion.id).where(
                    models.DocumentVersion.document_id == document.id,
                    models.DocumentVersion.id != version.id,
                    models.DocumentVersion.is_active.is_(True),
                )
            )
        ).all()
    )
    await session.execute(
        update(models.DocumentVersion)
        .where(models.DocumentVersion.document_id == document.id)
        .values(is_active=False)
    )
    version.is_active = True
    document.active_version_id = version.id
    # Reprocessing and URL updates supersede only this document's prior active
    # assertions; evidence from unrelated documents remains untouched.
    affected_versions = [version.id, *old_version_ids]
    await session.execute(
        update(models.Assertion)
        .where(
            models.Assertion.document_version_id.in_(affected_versions),
            models.Assertion.extraction_run_id.not_in(active_extraction_run_ids),
            models.Assertion.status == models.AssertionStatus.ACTIVE,
        )
        .values(
            status=models.AssertionStatus.SUPERSEDED,
            deactivated_at=datetime.now(UTC),
        )
    )


async def _set_stage(
    session: AsyncSession, job: models.IngestionJob, stage: str, progress: float
) -> None:
    job.stage = stage
    job.progress = progress
    job.stage_details = {
        **(job.stage_details or {}),
        stage: {"status": "running", "started_at": datetime.now(UTC).isoformat()},
    }
    await session.commit()


def _validate_evidence(extraction: ChunkExtraction, text: str) -> None:
    for item in _evidence_drafts(extraction):
        if item.end_offset > len(text):
            raise ValueError("extracted evidence is outside the source chunk")
        if text[item.start_offset : item.end_offset] != item.quote:
            raise ValueError("extracted evidence quote does not match source offsets")


def _align_evidence_offsets(
    extraction: ChunkExtraction, text: str
) -> ChunkExtraction:
    """Align exact model quotes to source offsets without inventing evidence."""

    for item in _evidence_drafts(extraction):
        _align_evidence_draft(item, text)
    return ChunkExtraction.model_validate(extraction.model_dump())


def _filter_and_align_extraction(
    extraction: ChunkExtraction,
    text: str,
) -> tuple[ChunkExtraction, int]:
    """Drop only objects whose evidence cannot be uniquely grounded."""

    candidate = ChunkExtraction.model_validate(extraction.model_dump())
    mentions: list[MentionDraft] = []
    claims: list[ClaimDraft] = []
    dropped = 0
    for mention in candidate.mentions:
        try:
            _align_evidence_draft(mention.evidence, text)
        except ValueError:
            dropped += 1
            continue
        mentions.append(mention)
    for claim in candidate.claims:
        try:
            _align_evidence_draft(claim.evidence, text)
        except ValueError:
            dropped += 1
            continue
        claims.append(claim)
    known_ids = {mention.local_id for mention in mentions}
    known_ids.update(claim.local_id for claim in claims)
    relations: list[RelationDraft] = []
    for relation in candidate.relations:
        if (
            relation.source_local_id not in known_ids
            or relation.target_local_id not in known_ids
        ):
            dropped += 1
            continue
        try:
            _align_evidence_draft(relation.evidence, text)
        except ValueError:
            dropped += 1
            continue
        relations.append(relation)
    filtered = ChunkExtraction(
        mentions=mentions,
        claims=claims,
        relations=relations,
    )
    _validate_evidence(filtered, text)
    return filtered, dropped


def _align_evidence_draft(item: EvidenceDraft, text: str) -> None:
    if (
        item.end_offset <= len(text)
        and text[item.start_offset : item.end_offset] == item.quote
    ):
        return
    matches = _quote_matches(item.quote, text)
    if not matches:
        raise ValueError("extracted evidence quote is not present in source chunk")
    closest_distance = min(abs(start - item.start_offset) for start, _end in matches)
    closest = [
        (start, end)
        for start, end in matches
        if abs(start - item.start_offset) == closest_distance
    ]
    if len(closest) != 1:
        raise ValueError("extracted evidence quote has ambiguous source offsets")
    item.start_offset, item.end_offset = closest[0]
    item.quote = text[item.start_offset : item.end_offset]


def _quote_matches(quote: str, text: str) -> list[tuple[int, int]]:
    exact = [
        (match.start(), match.end())
        for match in re.finditer(re.escape(quote), text)
    ]
    if exact:
        return exact
    parts = re.split(r"\s+", quote.strip())
    if not parts or any(not part for part in parts):
        return []
    whitespace_tolerant = re.compile(r"\s+".join(re.escape(part) for part in parts))
    whitespace_matches = [
        (match.start(), match.end())
        for match in whitespace_tolerant.finditer(text)
    ]
    if whitespace_matches:
        return whitespace_matches
    normalized_quote, _quote_spans = _normalize_pdf_text(quote)
    normalized_text, text_spans = _normalize_pdf_text(text)
    if not normalized_quote:
        return []
    return [
        (text_spans[match.start()][0], text_spans[match.end() - 1][1])
        for match in re.finditer(re.escape(normalized_quote), normalized_text)
    ]


def _normalize_pdf_text(value: str) -> tuple[str, list[tuple[int, int]]]:
    """Normalize reversible PDF layout artifacts while retaining source spans."""

    normalized: list[str] = []
    spans: list[tuple[int, int]] = []
    index = 0
    while index < len(value):
        character = value[index]
        if (
            character in {"\u00ad", "\u2010"}
            and index > 0
            and value[index - 1].isalnum()
        ):
            whitespace_end = index + 1
            while whitespace_end < len(value) and value[whitespace_end].isspace():
                whitespace_end += 1
            if (
                whitespace_end < len(value)
                and value[whitespace_end].isalnum()
            ):
                index = whitespace_end
                continue
        if character == "-" and index > 0 and value[index - 1].isalnum():
            whitespace_end = index + 1
            while whitespace_end < len(value) and value[whitespace_end].isspace():
                whitespace_end += 1
            if (
                "\n" in value[index + 1 : whitespace_end]
                and whitespace_end < len(value)
                and value[whitespace_end].isalnum()
            ):
                normalized.append(character)
                spans.append((index, index + 1))
                index = whitespace_end
                continue
        if character.isspace():
            whitespace_end = index + 1
            while whitespace_end < len(value) and value[whitespace_end].isspace():
                whitespace_end += 1
            if normalized and whitespace_end < len(value):
                normalized.append(" ")
                spans.append((index, whitespace_end))
            index = whitespace_end
            continue
        normalized.append(character)
        spans.append((index, index + 1))
        index += 1
    return "".join(normalized), spans


def _evidence_drafts(extraction: ChunkExtraction) -> list[EvidenceDraft]:
    drafts = [item.evidence for item in extraction.mentions]
    drafts.extend(item.evidence for item in extraction.claims)
    drafts.extend(item.evidence for item in extraction.relations)
    return drafts


def _extraction_system_prompt() -> str:
    return """Extract a source-grounded research graph patch.

Rules:
- Return atomic Claim objects as first-class claims, not paragraph summaries.
- Extract only objects explicitly supported by the supplied chunk.
- Return at most 10 mentions, 6 claims, and 10 relations. Prioritize methods,
  datasets, research questions, evaluated results, disagreements, and updates.
- Every mention, claim, and relation must cite an exact quote using zero-based
  Python string offsets into CHUNK_TEXT.
- Each evidence quote must be one short, continuous substring copied from
  CHUNK_TEXT. Never paraphrase, join separate passages, or use ellipses to omit
  text. Preserve the source's spelling; offsets may be approximate because the
  system verifies and realigns only verbatim source spans.
- Relation endpoints must be local IDs returned in this response.
- Prefer the controlled predicates: AUTHORED_BY, DISCUSSES, PROPOSES, ADDRESSES,
  USES, EVALUATED_ON, MEASURES, REPORTS, ASSERTS, SUPPORTS, CONTRADICTS,
  QUALIFIES, EXTENDS, COMPARES_WITH, PART_OF, INSTANCE_OF, RELATED_TO.
- Preserve disagreement. Never rewrite a source claim as objective truth.
"""


def _extraction_user_prompt(chunk: DocumentChunk) -> str:
    metadata = {
        "page_number": chunk.page_number,
        "heading_path": list(chunk.heading_path),
        "length": len(chunk.text),
    }
    return (
        f"SOURCE_METADATA\n{json.dumps(metadata, ensure_ascii=False)}\n"
        f"CHUNK_TEXT_START\n{chunk.text}\nCHUNK_TEXT_END"
    )


async def _next_version_number(session: AsyncSession, document_id: UUID) -> int:
    current = await session.scalar(
        select(func.max(models.DocumentVersion.version_number)).where(
            models.DocumentVersion.document_id == document_id
        )
    )
    return int(current or 0) + 1


async def _store_source(
    data_dir: Path,
    content_hash: str,
    content: bytes,
    *,
    suffix: str = "",
) -> Path:
    safe_suffix = suffix.casefold() if re.fullmatch(r"\.[a-zA-Z0-9]{1,10}", suffix) else ""
    destination = Path(data_dir) / "sources" / content_hash[:2] / f"{content_hash}{safe_suffix}"

    def write() -> None:
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.exists():
            return
        file_descriptor, temporary = tempfile.mkstemp(dir=destination.parent, prefix=".upload-")
        try:
            with os.fdopen(file_descriptor, "wb") as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, destination)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    await asyncio.to_thread(write)
    return destination


def _safe_filename(filename: str) -> str:
    value = Path(filename).name.replace("\x00", "").strip()
    if not value:
        raise ValueError("filename is required")
    if len(value) > 500:
        raise ValueError("filename is too long")
    if Path(value).suffix.casefold() not in {".pdf", ".txt", ".md", ".markdown", ".html", ".htm"}:
        raise ValueError("supported file types are PDF, Markdown, text, and HTML")
    return value


def _media_type_for_name(filename: str) -> str:
    return {
        ".pdf": "application/pdf",
        ".md": "text/markdown",
        ".markdown": "text/markdown",
        ".html": "text/html",
        ".htm": "text/html",
    }.get(Path(filename).suffix.casefold(), "text/plain")


def _url_title(url: str) -> str:
    from urllib.parse import unquote, urlsplit

    parsed = urlsplit(url)
    name = Path(parsed.path).name
    return (unquote(name) or parsed.hostname or "Imported URL")[:500]


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
