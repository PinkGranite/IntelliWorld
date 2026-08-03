from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app import models
from app.config import Settings
from app.database import Base
from app.providers import ProviderRegistry
from app.providers.mock import MockEmbeddingProvider, MockGenerationProvider
from app.services.ingestion import (
    ChunkExtraction,
    IngestionService,
    _align_evidence_offsets,
    _filter_and_align_extraction,
    process_job,
)
from app.services.parsers import UnsafeUrlError, validate_public_url
from app.services.qa import QAService
from app.services.resolution import (
    CanonicalCandidate,
    IncrementalResolver,
    MentionToResolve,
)


def test_evidence_offsets_are_aligned_only_from_exact_quote() -> None:
    extraction = ChunkExtraction.model_validate(
        {
            "schema_version": "graph-extraction-v1",
            "mentions": [
                {
                    "local_id": "m1",
                    "node_type": "Method",
                    "name": "DeltaGraph",
                    "evidence": {
                        "start_offset": 2,
                        "end_offset": 0,
                        "quote": "DeltaGraph",
                    },
                }
            ],
        }
    )

    aligned = _align_evidence_offsets(
        extraction, "A paper introduces DeltaGraph as a method."
    )

    assert aligned.mentions[0].evidence.start_offset == 19
    assert aligned.mentions[0].evidence.end_offset == 29


def test_evidence_offset_alignment_rejects_unlocatable_quote() -> None:
    extraction = ChunkExtraction.model_validate(
        {
            "schema_version": "graph-extraction-v1",
            "mentions": [
                {
                    "local_id": "m1",
                    "node_type": "Method",
                    "name": "DeltaGraph",
                    "evidence": {
                        "start_offset": 1,
                        "end_offset": 11,
                        "quote": "not in text",
                    },
                }
            ],
        }
    )

    with pytest.raises(ValueError, match="not present"):
        _align_evidence_offsets(extraction, "DeltaGraph is present.")


def test_evidence_offset_alignment_preserves_source_line_breaks() -> None:
    extraction = ChunkExtraction.model_validate(
        {
            "schema_version": "graph-extraction-v1",
            "claims": [
                {
                    "local_id": "c1",
                    "text": "The method resolves mentions.",
                    "evidence": {
                        "start_offset": 0,
                        "end_offset": 29,
                        "quote": "The method resolves mentions.",
                    },
                }
            ],
        }
    )

    aligned = _align_evidence_offsets(
        extraction, "Context: The method resolves\nmentions."
    )

    evidence = aligned.claims[0].evidence
    assert evidence.quote == "The method resolves\nmentions."
    assert evidence.start_offset == 9
    assert evidence.end_offset == 38


def test_evidence_offset_alignment_handles_pdf_line_break_hyphens() -> None:
    extraction = ChunkExtraction.model_validate(
        {
            "schema_version": "graph-extraction-v1",
            "claims": [
                {
                    "local_id": "c1",
                    "text": "Agents share a weakness.",
                    "evidence": {
                        "start_offset": 0,
                        "end_offset": 38,
                        "quote": (
                            "Agents orchestrate work, but share a weakness."
                        ),
                    },
                }
            ],
        }
    )
    source = "Context: Agents orches‐\ntrate  work, but share a weak‐\nness."

    aligned = _align_evidence_offsets(extraction, source)

    evidence = aligned.claims[0].evidence
    assert evidence.quote == "Agents orches‐\ntrate  work, but share a weak‐\nness."
    assert evidence.start_offset == 9
    assert evidence.end_offset == len(source)


def test_evidence_offset_alignment_rejects_pdf_normalized_paraphrase() -> None:
    extraction = ChunkExtraction.model_validate(
        {
            "schema_version": "graph-extraction-v1",
            "claims": [
                {
                    "local_id": "c1",
                    "text": "Agents share a weakness.",
                    "evidence": {
                        "start_offset": 0,
                        "end_offset": 32,
                        "quote": "Agents work, but share a weakness.",
                    },
                }
            ],
        }
    )

    with pytest.raises(ValueError, match="not present"):
        _align_evidence_offsets(
            extraction,
            "Agents orches‐\ntrate work, but share a weak‐\nness.",
        )


def test_evidence_offset_alignment_preserves_wrapped_ascii_hyphen() -> None:
    extraction = ChunkExtraction.model_validate(
        {
            "schema_version": "graph-extraction-v1",
            "mentions": [
                {
                    "local_id": "m1",
                    "node_type": "Method",
                    "name": "high-volume extraction",
                    "evidence": {
                        "start_offset": 0,
                        "end_offset": 22,
                        "quote": "high-volume extraction",
                    },
                }
            ],
        }
    )

    aligned = _align_evidence_offsets(
        extraction,
        "The system supports high-\nvolume extraction.",
    )

    evidence = aligned.mentions[0].evidence
    assert evidence.quote == "high-\nvolume extraction"
    assert evidence.start_offset == 20
    assert evidence.end_offset == 43


def test_evidence_offset_alignment_handles_model_retained_pdf_hyphen() -> None:
    extraction = ChunkExtraction.model_validate(
        {
            "schema_version": "graph-extraction-v1",
            "mentions": [
                {
                    "local_id": "m1",
                    "node_type": "Method",
                    "name": "orchestrator",
                    "evidence": {
                        "start_offset": 0,
                        "end_offset": 13,
                        "quote": "orchestrat‐or",
                    },
                }
            ],
        }
    )

    aligned = _align_evidence_offsets(
        extraction,
        "The orchestrat‐\nor reads the graph.",
    )

    evidence = aligned.mentions[0].evidence
    assert evidence.quote == "orchestrat‐\nor"
    assert evidence.start_offset == 4
    assert evidence.end_offset == 18


def test_unverifiable_objects_and_dependent_relations_are_filtered() -> None:
    extraction = ChunkExtraction.model_validate(
        {
            "schema_version": "graph-extraction-v1",
            "mentions": [
                {
                    "local_id": "valid",
                    "node_type": "Method",
                    "name": "DeltaGraph",
                    "evidence": {
                        "start_offset": 0,
                        "end_offset": 10,
                        "quote": "DeltaGraph",
                    },
                },
                {
                    "local_id": "invalid",
                    "node_type": "Dataset",
                    "name": "InventedSet",
                    "evidence": {
                        "start_offset": 0,
                        "end_offset": 11,
                        "quote": "InventedSet",
                    },
                },
            ],
            "claims": [],
            "relations": [
                {
                    "source_local_id": "valid",
                    "target_local_id": "invalid",
                    "predicate": "EVALUATED_ON",
                    "evidence": {
                        "start_offset": 0,
                        "end_offset": 10,
                        "quote": "DeltaGraph",
                    },
                }
            ],
        }
    )

    filtered, dropped = _filter_and_align_extraction(
        extraction,
        "DeltaGraph is described here.",
    )

    assert [item.local_id for item in filtered.mentions] == ["valid"]
    assert filtered.relations == []
    assert dropped == 2


@pytest.mark.asyncio
async def test_ingestion_retries_only_the_chunk_with_invalid_evidence(
    tmp_path: Path,
) -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    settings = Settings(environment="test", data_dir=tmp_path)
    invalid = {
        "schema_version": "graph-extraction-v1",
        "mentions": [
            {
                "local_id": "m1",
                "node_type": "Method",
                "name": "DeltaGraph",
                "evidence": {
                    "start_offset": 0,
                    "end_offset": 8,
                    "quote": "invented",
                },
            }
        ],
        "claims": [],
        "relations": [],
    }
    valid = {
        "schema_version": "graph-extraction-v1",
        "mentions": [
            {
                "local_id": "m1",
                "node_type": "Method",
                "name": "DeltaGraph",
                "evidence": {
                    "start_offset": 0,
                    "end_offset": 10,
                    "quote": "DeltaGraph",
                },
            }
        ],
        "claims": [],
        "relations": [],
    }
    extraction_provider = MockGenerationProvider(
        stage="extraction",
        responses=[invalid, valid],
    )
    registry = ProviderRegistry(
        generation={
            "extraction": extraction_provider,
            "resolution": MockGenerationProvider(stage="resolution"),
        },
        embeddings={"embedding": MockEmbeddingProvider()},
    )
    async with factory() as session:
        queued = await IngestionService(session, settings).enqueue_file(
            filename="paper.txt",
            content=b"DeltaGraph is a method.",
            media_type="text/plain",
        )

    await process_job(factory, queued.job_id, settings, registry)

    async with factory() as session:
        job = await session.get(models.IngestionJob, queued.job_id)
        run = await session.scalar(
            select(models.ExtractionRun).where(
                models.ExtractionRun.stage == models.RunStage.EXTRACTION
            )
        )
        assert job is not None and job.status == models.JobStatus.SUCCEEDED
        assert run is not None
        assert run.parameters["attempts"] == 2
        assert run.metadata_json["rejected_attempts"] == ["ValueError"]
        assert run.output_json["mentions"][0]["evidence"]["quote"] == "DeltaGraph"
    await engine.dispose()


@pytest.mark.asyncio
async def test_resolution_schema_failure_falls_back_to_separate_node() -> None:
    invalid = {
        "chosen_candidate_id": None,
        "create_new": True,
        "confidence": 0.5,
        "description": "wrong schema field",
    }
    registry = ProviderRegistry(
        generation={
            "resolution": MockGenerationProvider(
                stage="resolution",
                responses=[invalid, invalid],
            )
        },
        embeddings={},
    )

    decisions = await IncrementalResolver(registry).resolve(
        [
            MentionToResolve(
                local_id="m1",
                name="Delta Graph memory",
                node_type="Method",
            )
        ],
        [
            CanonicalCandidate(
                node_id="existing",
                name="DeltaGraph memory",
                node_type="Method",
            )
        ],
    )

    assert decisions[0].create_new is True
    assert decisions[0].canonical_node_id is None
    assert decisions[0].method == "model_fallback"
    assert decisions[0].confidence == 0


@pytest.mark.asyncio
async def test_similar_nonidentical_claims_are_not_model_merged() -> None:
    provider = MockGenerationProvider(
        stage="resolution",
        responses=[
            {
                "chosen_candidate_id": "existing",
                "create_new": False,
                "confidence": 1,
                "explanation": "would incorrectly merge",
            }
        ],
    )
    registry = ProviderRegistry(
        generation={"resolution": provider},
        embeddings={},
    )

    decisions = await IncrementalResolver(registry).resolve(
        [
            MentionToResolve(
                local_id="c1",
                name="Graph memory improves retrieval accuracy.",
                node_type="Claim",
            )
        ],
        [
            CanonicalCandidate(
                node_id="existing",
                name="Graph memory may improve retrieval accuracy.",
                node_type="Claim",
            )
        ],
    )

    assert decisions[0].create_new is True
    assert decisions[0].method == "claim_identity"
    assert len(provider._responses) == 1


@pytest.mark.asyncio
async def test_similar_local_entities_are_not_model_merged() -> None:
    provider = MockGenerationProvider(
        stage="resolution",
        responses=[
            {
                "chosen_candidate_id": "local:earlier",
                "create_new": False,
                "confidence": 1,
                "explanation": "would incorrectly merge",
            }
        ],
    )
    registry = ProviderRegistry(
        generation={"resolution": provider},
        embeddings={},
    )

    decisions = await IncrementalResolver(registry).resolve(
        [
            MentionToResolve(
                local_id="m1",
                name="Graph RAG update",
                node_type="Method",
            )
        ],
        [
            CanonicalCandidate(
                node_id="local:earlier",
                name="GraphRAG updates",
                node_type="Method",
            )
        ],
    )

    assert decisions[0].create_new is True
    assert decisions[0].method == "local_identity"
    assert len(provider._responses) == 1


@pytest.mark.asyncio
async def test_mock_ingestion_publishes_traceable_claim_graph(tmp_path: Path) -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    settings = Settings(
        environment="test",
        data_dir=tmp_path,
        database_auto_create=False,
    )
    registry = ProviderRegistry.from_settings(settings)

    for fixture_name in ("delta_graph.md", "batch_graph.md"):
        content = (Path(__file__).parent / "fixtures" / fixture_name).read_bytes()
        async with factory() as session:
            queued = await IngestionService(session, settings).enqueue_file(
                filename=fixture_name,
                content=content,
                media_type="text/markdown",
            )
        assert queued.job_id is not None
        await process_job(factory, queued.job_id, settings, registry)

    async with factory() as session:
        predicates = set((await session.scalars(select(models.KnowledgeEdge.predicate))).all())
        assert {
            models.Predicate.EVALUATED_ON,
            models.Predicate.SUPPORTS,
            models.Predicate.CONTRADICTS,
            models.Predicate.QUALIFIES,
        } <= predicates
        assert (
            await session.scalar(
                select(func.count(models.KnowledgeNode.id)).where(
                    models.KnowledgeNode.node_type == models.NodeType.CLAIM
                )
            )
            or 0
        ) > 0
        active_assertions = list(
            (
                await session.scalars(
                    select(models.Assertion).where(
                        models.Assertion.status == models.AssertionStatus.ACTIVE
                    )
                )
            ).all()
        )
        assert active_assertions
        evidence_ids = {assertion.evidence_span_id for assertion in active_assertions}
        evidence = list(
            (
                await session.scalars(
                    select(models.EvidenceSpan).where(models.EvidenceSpan.id.in_(evidence_ids))
                )
            ).all()
        )
        assert len(evidence) == len(evidence_ids)
        assert all(item.quote.strip() for item in evidence)
        resolution_runs = list(
            (
                await session.scalars(
                    select(models.ExtractionRun).where(
                        models.ExtractionRun.stage == models.RunStage.RESOLUTION
                    )
                )
            ).all()
        )
        assert resolution_runs
        assert all("decisions" in (run.output_json or {}) for run in resolution_runs)
        assert all("publish_counts" in (run.output_json or {}) for run in resolution_runs)

        answer = await QAService(session, registry).ask(
            "What approaches are used to update a Graph RAG knowledge graph?",
            include_model_prior=False,
        )
        assert answer["knowledge_base_answer"]
        assert answer["conflicts"]
        assert answer["audit"]["passed"] is True

        delta_document = await session.scalar(
            select(models.Document).where(models.Document.original_filename == "delta_graph.md")
        )
        batch_document = await session.scalar(
            select(models.Document).where(models.Document.original_filename == "batch_graph.md")
        )
        assert delta_document is not None and delta_document.active_version_id
        assert batch_document is not None and batch_document.active_version_id
        batch_active_before = (
            await session.scalar(
                select(func.count(models.Assertion.id)).where(
                    models.Assertion.document_version_id == batch_document.active_version_id,
                    models.Assertion.status == models.AssertionStatus.ACTIVE,
                )
            )
            or 0
        )
        reprocess = models.IngestionJob(
            document_id=delta_document.id,
            document_version_id=delta_document.active_version_id,
            kind=models.JobKind.REPROCESS,
            status=models.JobStatus.QUEUED,
            source_payload={"force": True},
        )
        session.add(reprocess)
        await session.commit()
        reprocess_id = reprocess.id

    await process_job(factory, reprocess_id, settings, registry)
    async with factory() as session:
        reprocessed = await session.get(models.IngestionJob, reprocess_id)
        batch_document = await session.scalar(
            select(models.Document).where(models.Document.original_filename == "batch_graph.md")
        )
        assert reprocessed is not None
        assert reprocessed.status == models.JobStatus.SUCCEEDED
        assert batch_document is not None
        batch_active_after = (
            await session.scalar(
                select(func.count(models.Assertion.id)).where(
                    models.Assertion.document_version_id == batch_document.active_version_id,
                    models.Assertion.status == models.AssertionStatus.ACTIVE,
                )
            )
            or 0
        )
        assert batch_active_after == batch_active_before

    await engine.dispose()


@pytest.mark.asyncio
async def test_identical_file_import_is_a_durable_no_op(tmp_path: Path) -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    settings = Settings(environment="test", data_dir=tmp_path)
    content = b"# A paper\n\nDeltaGraph is a method."

    async with factory() as session:
        first = await IngestionService(session, settings).enqueue_file(
            filename="paper.md",
            content=content,
            media_type="text/markdown",
        )
    assert first.job_id is not None
    await process_job(
        factory,
        first.job_id,
        settings,
        ProviderRegistry.from_settings(settings),
    )
    async with factory() as session:
        duplicate = await IngestionService(session, settings).enqueue_file(
            filename="copy.md",
            content=content,
            media_type="text/markdown",
        )
        job = await session.get(models.IngestionJob, duplicate.job_id)
        assert duplicate.duplicate is True
        assert duplicate.status == models.JobStatus.NO_OP.value
        assert job is not None and job.status == models.JobStatus.NO_OP
        assert await session.scalar(select(func.count(models.DocumentVersion.id))) == 1
    await engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "url",
    [
        "file:///tmp/paper.pdf",
        "http://127.0.0.1/private",
        "http://169.254.169.254/latest/meta-data",
        "http://[::1]/private",
    ],
)
async def test_url_validation_blocks_non_public_destinations(url: str) -> None:
    with pytest.raises(UnsafeUrlError):
        await validate_public_url(url)
