from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app import models
from app.config import Settings
from app.database import Base
from app.providers.mock import MockEmbeddingProvider, MockGenerationProvider
from app.providers.registry import ProviderRegistry
from app.services.graph_query import GraphQueryService
from app.services.ingestion import IngestionService, process_job


def _test_settings(tmp_path: Path, db_name: str) -> Settings:
    return Settings(
        environment="test",
        database_url=f"sqlite+aiosqlite:///{tmp_path / db_name}",
        data_dir=tmp_path / "data",
        database_auto_create=False,
        extraction_provider="mock",
        extraction_model="mock-extraction",
        resolution_provider="mock",
        resolution_model="mock-resolution",
        summarization_provider="mock",
        summarization_model="mock-summarization",
        query_planning_provider="mock",
        query_planning_model="mock-query",
        answer_provider="mock",
        answer_model="mock-answer",
        citation_audit_provider="mock",
        citation_audit_model="mock-audit",
        embedding_provider="mock",
        embedding_model="mock-embedding",
    )


def _chunk_text_from_prompt(user_prompt: str) -> str:
    return user_prompt.split("CHUNK_TEXT_START\n", 1)[1].rsplit("\nCHUNK_TEXT_END", 1)[0]


def _extraction_payload_for_chunk(user_prompt: str) -> dict[str, object]:
    text = _chunk_text_from_prompt(user_prompt)
    method = "DeltaGraph"
    claim = next(
        candidate
        for candidate in (
            "incremental updates reduce cost",
            "incremental updates reduce latency",
        )
        if candidate in text
    )
    method_start = text.index(method)
    claim_start = text.index(claim)
    claim_end = claim_start + len(claim)
    return {
        "schema_version": "graph-extraction-v1",
        "mentions": [
            {
                "local_id": "m1",
                "node_type": "Method",
                "name": method,
                "aliases": ["Delta Graph"],
                "description": "A graph update method.",
                "identifiers": {"slug": "delta-graph"},
                "confidence": 0.95,
                "evidence": {
                    "start_offset": method_start,
                    "end_offset": method_start + len(method),
                    "quote": method,
                },
            }
        ],
        "claims": [
            {
                "local_id": "c1",
                "text": claim,
                "qualifiers": {"source": "paper"},
                "confidence": 0.87,
                "evidence": {
                    "start_offset": claim_start,
                    "end_offset": claim_end,
                    "quote": claim,
                },
            }
        ],
        "relations": [
            {
                "source_local_id": "m1",
                "target_local_id": "c1",
                "predicate": "ASSERTS",
                "confidence": 0.81,
                "evidence": {
                    "start_offset": claim_start,
                    "end_offset": claim_end,
                    "quote": claim,
                },
            }
        ],
    }


def _ingestion_registry() -> ProviderRegistry:
    extraction = MockGenerationProvider(
        model="mock-extraction",
        stage="extraction",
        response_factory=lambda _system, user, _schema: _extraction_payload_for_chunk(user),
    )
    resolution = MockGenerationProvider(
        model="mock-resolution",
        stage="resolution",
        responses=[
            {
                "chosen_candidate_id": None,
                "create_new": True,
                "confidence": 1.0,
                "explanation": "No existing candidate supplied.",
            }
        ],
    )
    return ProviderRegistry(
        generation={"extraction": extraction, "resolution": resolution},
        embeddings={"embedding": MockEmbeddingProvider(model="mock-embedding", dimension=8)},
    )


@pytest_asyncio.fixture
async def db_session_factory(
    tmp_path: Path,
) -> AsyncIterator[tuple[Settings, AsyncEngine, async_sessionmaker[AsyncSession]]]:
    settings = _test_settings(tmp_path, "integration.db")
    engine = create_async_engine(settings.database_url, future=True)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    try:
        yield settings, engine, session_factory
    finally:
        await engine.dispose()


async def _enqueue_and_process(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    registry: ProviderRegistry,
    *,
    filename: str,
    content: bytes,
) -> object:
    async with session_factory() as session:
        result = await IngestionService(session, settings).enqueue_file(
            filename=filename,
            content=content,
            media_type="text/plain",
        )
    await process_job(session_factory, result.job_id, settings, registry)
    return result


@pytest.mark.asyncio
async def test_ingestion_pipeline_persists_graph_and_duplicate_short_circuits(
    db_session_factory: tuple[Settings, AsyncEngine, async_sessionmaker[AsyncSession]],
) -> None:
    settings, _engine, session_factory = db_session_factory
    registry = _ingestion_registry()
    content = b"DeltaGraph shows that incremental updates reduce cost."

    result = await _enqueue_and_process(
        session_factory,
        settings,
        registry,
        filename="paper.txt",
        content=content,
    )

    async with session_factory() as session:
        document = await session.get(models.Document, result.document_id)
        versions = list(
            (
                await session.scalars(
                    select(models.DocumentVersion).where(
                        models.DocumentVersion.document_id == result.document_id
                    )
                )
            ).all()
        )
        chunk_count = await session.scalar(select(func.count(models.Chunk.id)))
        node_count = await session.scalar(select(func.count(models.KnowledgeNode.id)))
        edge_count = await session.scalar(select(func.count(models.KnowledgeEdge.id)))
        assertion_count = await session.scalar(select(func.count(models.Assertion.id)))
        evidence_count = await session.scalar(select(func.count(models.EvidenceSpan.id)))
        embedding_count = await session.scalar(select(func.count(models.Embedding.id)))
        job = await session.get(models.IngestionJob, result.job_id)

    assert document is not None
    assert document.status == models.DocumentStatus.READY
    assert document.active_version_id == result.document_version_id
    assert len(versions) == 1
    assert versions[0].is_active is True
    assert chunk_count == 1
    assert node_count == 2
    assert edge_count == 1
    assert assertion_count == 3
    assert evidence_count == 2
    assert embedding_count == 1
    assert job is not None
    assert job.status == models.JobStatus.SUCCEEDED
    assert job.stage == "complete"

    async with session_factory() as session:
        duplicate = await IngestionService(session, settings).enqueue_file(
            filename="paper.txt",
            content=content,
            media_type="text/plain",
        )
        version_count_after_duplicate = await session.scalar(
            select(func.count(models.DocumentVersion.id))
        )
        duplicate_job = await session.get(models.IngestionJob, duplicate.job_id)

    assert duplicate.duplicate is True
    assert duplicate.status == models.JobStatus.NO_OP.value
    assert version_count_after_duplicate == 1
    assert duplicate_job is not None
    assert duplicate_job.status == models.JobStatus.NO_OP
    assert duplicate_job.stage == "duplicate"


@pytest.mark.asyncio
async def test_updated_version_reuses_canonical_nodes_and_supersedes_prior_assertions(
    db_session_factory: tuple[Settings, AsyncEngine, async_sessionmaker[AsyncSession]],
) -> None:
    settings, _engine, session_factory = db_session_factory
    registry = _ingestion_registry()

    first = await _enqueue_and_process(
        session_factory,
        settings,
        registry,
        filename="paper.txt",
        content=b"DeltaGraph shows that incremental updates reduce cost.",
    )
    second = await _enqueue_and_process(
        session_factory,
        settings,
        registry,
        filename="paper.txt",
        content=b"DeltaGraph shows that incremental updates reduce latency.",
    )

    async with session_factory() as session:
        document = await session.get(models.Document, first.document_id)
        versions = list(
            (
                await session.scalars(
                    select(models.DocumentVersion)
                    .where(models.DocumentVersion.document_id == first.document_id)
                    .order_by(models.DocumentVersion.version_number)
                )
            ).all()
        )
        method_nodes = list(
            (
                await session.scalars(
                    select(models.KnowledgeNode).where(
                        models.KnowledgeNode.node_type == models.NodeType.METHOD,
                        models.KnowledgeNode.canonical_name == "DeltaGraph",
                    )
                )
            ).all()
        )
        first_statuses = list(
            (
                await session.scalars(
                    select(models.Assertion.status).where(
                        models.Assertion.document_version_id == first.document_version_id
                    )
                )
            ).all()
        )
        second_statuses = list(
            (
                await session.scalars(
                    select(models.Assertion.status).where(
                        models.Assertion.document_version_id == second.document_version_id
                    )
                )
            ).all()
        )
        first_quotes = list(
            (
                await session.scalars(
                    select(models.EvidenceSpan.quote).where(
                        models.EvidenceSpan.document_version_id == first.document_version_id
                    )
                )
            ).all()
        )
        all_quotes = list((await session.scalars(select(models.EvidenceSpan.quote))).all())

    assert document is not None
    assert document.active_version_id == second.document_version_id
    assert [version.version_number for version in versions] == [1, 2]
    assert [version.is_active for version in versions] == [False, True]
    assert len(method_nodes) == 1
    assert set(first_statuses) == {models.AssertionStatus.SUPERSEDED}
    assert set(second_statuses) == {models.AssertionStatus.ACTIVE}
    assert "incremental updates reduce cost" in first_quotes
    assert "incremental updates reduce cost" in all_quotes
    assert "incremental updates reduce latency" in all_quotes


@pytest.mark.asyncio
async def test_sqlite_handles_1000_document_persistence_and_bounded_graph_queries(
    db_session_factory: tuple[Settings, AsyncEngine, async_sessionmaker[AsyncSession]],
) -> None:
    _settings, _engine, session_factory = db_session_factory

    documents = []
    versions = []
    for index in range(1_000):
        document_id = uuid4()
        version_id = uuid4()
        documents.append(
            models.Document(
                id=document_id,
                title=f"Document {index:04d}",
                source_type=models.SourceType.LOCAL_FILE,
                original_filename=f"doc-{index:04d}.txt",
                media_type="text/plain",
                status=models.DocumentStatus.READY,
                active_version_id=version_id,
            )
        )
        versions.append(
            models.DocumentVersion(
                id=version_id,
                document_id=document_id,
                version_number=1,
                content_hash=f"hash-{index:04d}",
                byte_size=32,
                media_type="text/plain",
                storage_path=f"/tmp/doc-{index:04d}.txt",
                parser_name="fixture",
                parser_version="1",
                is_active=True,
            )
        )

    node_ids = [uuid4() for _ in range(15)]
    edge_ids = [uuid4() for _ in range(14)]
    evidence_ids = [uuid4() for _ in range(14)]
    assertion_ids = [uuid4() for _ in range(14)]
    run_id = uuid4()
    graph_nodes = [
        models.KnowledgeNode(
            id=node_id,
            node_type=models.NodeType.CONCEPT,
            canonical_name=f"Concept {index}",
            normalized_name=f"concept {index}",
            canonical_key=f"Concept:concept {index}",
            schema_version="graph-v1",
        )
        for index, node_id in enumerate(node_ids)
    ]
    aliases = [
        models.NodeAlias(
            knowledge_node_id=node_id,
            alias=f"Concept {index}",
            normalized_alias=f"concept {index}",
            resolution_method="fixture",
            confidence=1.0,
        )
        for index, node_id in enumerate(node_ids)
    ]
    run = models.ExtractionRun(
        id=run_id,
        stage=models.RunStage.EXTRACTION,
        status=models.RunStatus.SUCCEEDED,
        document_version_id=versions[0].id,
        provider="fixture",
        model_id="fixture-model",
        parameters={},
        prompt_version="fixture",
        schema_version="fixture",
    )
    evidence_spans = []
    edges = []
    assertions = []
    for index in range(14):
        evidence_spans.append(
            models.EvidenceSpan(
                id=evidence_ids[index],
                document_version_id=versions[0].id,
                page_number=1,
                heading_path=["Benchmark"],
                char_start=index * 10,
                char_end=index * 10 + 8,
                quote=f"quote-{index}",
                locator={"ordinal": index},
                content_hash=f"evidence-hash-{index}",
            )
        )
        edges.append(
            models.KnowledgeEdge(
                id=edge_ids[index],
                source_node_id=node_ids[0],
                target_node_id=node_ids[index + 1],
                predicate=models.Predicate.RELATED_TO,
                raw_predicate="fixture",
                schema_version="graph-v1",
            )
        )
        assertions.append(
            models.Assertion(
                id=assertion_ids[index],
                kind=models.AssertionKind.EDGE,
                knowledge_node_id=None,
                knowledge_edge_id=edge_ids[index],
                document_version_id=versions[0].id,
                evidence_span_id=evidence_ids[index],
                extraction_run_id=run_id,
                status=models.AssertionStatus.ACTIVE,
                assertion_hash=f"assertion-hash-{index}",
            )
        )

    async with session_factory() as session:
        session.add_all(documents)
        session.add_all(versions)
        session.add(run)
        session.add_all(graph_nodes)
        session.add_all(aliases)
        session.add_all(evidence_spans)
        session.add_all(edges)
        session.add_all(assertions)
        await session.commit()

    async with session_factory() as session:
        total_documents = await session.scalar(select(func.count(models.Document.id)))
        listed_documents = list(
            (
                await session.scalars(
                    select(models.Document).order_by(models.Document.title).limit(25).offset(100)
                )
            ).all()
        )
        neighborhood = await GraphQueryService(session).neighborhood(
            str(node_ids[0]),
            max_hops=1,
            max_nodes=6,
            max_edges=5,
        )

    assert total_documents == 1_000
    assert len(listed_documents) == 25
    assert listed_documents[0].title == "Document 0100"
    assert len(neighborhood.nodes) == 6
    assert len(neighborhood.edges) == 5
    assert neighborhood.truncated is True
    assert all(assertion.is_active for assertion in neighborhood.assertions)


@pytest.mark.asyncio
async def test_graph_query_excludes_assertions_from_unpublished_documents(
    db_session_factory: tuple[Settings, AsyncEngine, async_sessionmaker[AsyncSession]],
) -> None:
    _settings, _engine, session_factory = db_session_factory
    source_id, ready_target_id, processing_target_id = (
        uuid4(),
        uuid4(),
        uuid4(),
    )
    ready_document_id, processing_document_id = uuid4(), uuid4()
    ready_version_id, processing_version_id = uuid4(), uuid4()
    ready_edge_id, processing_edge_id = uuid4(), uuid4()
    ready_evidence_id, processing_evidence_id = uuid4(), uuid4()
    ready_run_id, processing_run_id = uuid4(), uuid4()

    async with session_factory() as session:
        session.add_all(
            [
                models.Document(
                    id=ready_document_id,
                    title="Published source",
                    source_type=models.SourceType.LOCAL_FILE,
                    status=models.DocumentStatus.READY,
                    active_version_id=ready_version_id,
                ),
                models.Document(
                    id=processing_document_id,
                    title="Processing source",
                    source_type=models.SourceType.LOCAL_FILE,
                    status=models.DocumentStatus.PROCESSING,
                    active_version_id=None,
                ),
                models.DocumentVersion(
                    id=ready_version_id,
                    document_id=ready_document_id,
                    version_number=1,
                    content_hash="ready-version",
                    byte_size=20,
                    media_type="text/plain",
                    storage_path="/tmp/ready.txt",
                    is_active=True,
                ),
                models.DocumentVersion(
                    id=processing_version_id,
                    document_id=processing_document_id,
                    version_number=1,
                    content_hash="processing-version",
                    byte_size=20,
                    media_type="text/plain",
                    storage_path="/tmp/processing.txt",
                    is_active=False,
                ),
            ]
        )
        session.add_all(
            [
                models.ExtractionRun(
                    id=ready_run_id,
                    stage=models.RunStage.EXTRACTION,
                    status=models.RunStatus.SUCCEEDED,
                    document_version_id=ready_version_id,
                    provider="fixture",
                    model_id="fixture",
                    parameters={},
                    prompt_version="fixture",
                    schema_version="fixture",
                ),
                models.ExtractionRun(
                    id=processing_run_id,
                    stage=models.RunStage.EXTRACTION,
                    status=models.RunStatus.SUCCEEDED,
                    document_version_id=processing_version_id,
                    provider="fixture",
                    model_id="fixture",
                    parameters={},
                    prompt_version="fixture",
                    schema_version="fixture",
                ),
            ]
        )
        session.add_all(
            [
                models.KnowledgeNode(
                    id=source_id,
                    node_type=models.NodeType.METHOD,
                    canonical_name="Graph updater",
                    normalized_name="graph updater",
                    canonical_key="Method:graph updater",
                ),
                models.KnowledgeNode(
                    id=ready_target_id,
                    node_type=models.NodeType.CLAIM,
                    canonical_name="Published claim",
                    normalized_name="published claim",
                    canonical_key="Claim:published claim",
                ),
                models.KnowledgeNode(
                    id=processing_target_id,
                    node_type=models.NodeType.CLAIM,
                    canonical_name="Unpublished claim",
                    normalized_name="unpublished claim",
                    canonical_key="Claim:unpublished claim",
                ),
                models.KnowledgeEdge(
                    id=ready_edge_id,
                    source_node_id=source_id,
                    target_node_id=ready_target_id,
                    predicate=models.Predicate.ASSERTS,
                    raw_predicate="asserts-ready",
                ),
                models.KnowledgeEdge(
                    id=processing_edge_id,
                    source_node_id=source_id,
                    target_node_id=processing_target_id,
                    predicate=models.Predicate.ASSERTS,
                    raw_predicate="asserts-processing",
                ),
                models.EvidenceSpan(
                    id=ready_evidence_id,
                    document_version_id=ready_version_id,
                    quote="Published evidence",
                    content_hash="ready-evidence",
                ),
                models.EvidenceSpan(
                    id=processing_evidence_id,
                    document_version_id=processing_version_id,
                    quote="Unpublished evidence",
                    content_hash="processing-evidence",
                ),
            ]
        )
        session.add_all(
            [
                models.Assertion(
                    kind=models.AssertionKind.EDGE,
                    knowledge_edge_id=ready_edge_id,
                    document_version_id=ready_version_id,
                    evidence_span_id=ready_evidence_id,
                    extraction_run_id=ready_run_id,
                    status=models.AssertionStatus.ACTIVE,
                    assertion_hash="ready-assertion",
                ),
                models.Assertion(
                    kind=models.AssertionKind.EDGE,
                    knowledge_edge_id=processing_edge_id,
                    document_version_id=processing_version_id,
                    evidence_span_id=processing_evidence_id,
                    extraction_run_id=processing_run_id,
                    status=models.AssertionStatus.ACTIVE,
                    assertion_hash="processing-assertion",
                ),
            ]
        )
        await session.commit()

    async with session_factory() as session:
        neighborhood = await GraphQueryService(session).neighborhood(
            str(source_id),
            max_hops=1,
        )

    assert [item.excerpt for item in neighborhood.assertions] == [
        "Published evidence"
    ]
