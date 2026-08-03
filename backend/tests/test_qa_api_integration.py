from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path
from uuid import UUID

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app import models
from app.config import Settings, get_settings
from app.database import Base, get_session
from app.main import app
from app.providers.mock import MockEmbeddingProvider, MockGenerationProvider
from app.providers.registry import ProviderRegistry
from app.services.ingestion import IngestionService, process_job


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        environment="test",
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'qa.db'}",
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


def _chunk_text(user_prompt: str) -> str:
    return user_prompt.split("CHUNK_TEXT_START\n", 1)[1].rsplit("\nCHUNK_TEXT_END", 1)[0]


def _ingestion_registry(
    method: str = "DeltaGraph",
    claim: str = "incremental updates reduce cost",
) -> ProviderRegistry:
    def extraction_response(
        _system: str, user_prompt: str, _schema: dict[str, object]
    ) -> dict[str, object]:
        text = _chunk_text(user_prompt)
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
                    "qualifiers": {},
                    "confidence": 0.9,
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
                    "confidence": 0.85,
                    "evidence": {
                        "start_offset": claim_start,
                        "end_offset": claim_end,
                        "quote": claim,
                    },
                }
            ],
        }

    return ProviderRegistry(
        generation={
            "extraction": MockGenerationProvider(
                model="mock-extraction",
                stage="extraction",
                response_factory=extraction_response,
            ),
            "resolution": MockGenerationProvider(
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
            ),
        },
        embeddings={"embedding": MockEmbeddingProvider(model="mock-embedding", dimension=8)},
    )


def _qa_registry() -> ProviderRegistry:
    def answer_response(
        _system: str, user_prompt: str, _schema: dict[str, object]
    ) -> dict[str, object]:
        payload = json.loads(user_prompt)
        graph = payload["retrieval_context"]["graph"]
        assertion = next(item for item in graph["assertions"] if item["edge_id"])
        assertion_id = assertion["id"]
        path_id = next(
            path["id"] for path in graph["paths"] if assertion["edge_id"] in path["edge_ids"]
        )
        return {
            "knowledge_base_answer": [
                {
                    "text": "The source says incremental updates reduce cost.",
                    "origin": "knowledge_base",
                    "assertion_ids": [assertion_id],
                    "graph_path_ids": [path_id],
                }
            ],
            "coverage_note": "Grounded answer.",
            "model_prior_supplement": [],
        }

    return ProviderRegistry(
        generation={
            "answer": MockGenerationProvider(stage="answer", response_factory=answer_response)
        },
        embeddings={"embedding": MockEmbeddingProvider(model="mock-embedding", dimension=8)},
    )


@pytest_asyncio.fixture
async def seeded_database(
    tmp_path: Path,
) -> AsyncIterator[tuple[Settings, AsyncEngine, async_sessionmaker[AsyncSession]]]:
    settings = _settings(tmp_path)
    engine = create_async_engine(settings.database_url, future=True)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    async with session_factory() as session:
        result = await IngestionService(session, settings).enqueue_file(
            filename="paper.txt",
            content=b"DeltaGraph shows that incremental updates reduce cost.",
            media_type="text/plain",
        )
    await process_job(session_factory, result.job_id, settings, _ingestion_registry())
    try:
        yield settings, engine, session_factory
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_qa_api_persists_turn_and_citation_links_evidence(
    seeded_database: tuple[Settings, AsyncEngine, async_sessionmaker[AsyncSession]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings, _engine, session_factory = seeded_database

    async def override_session() -> AsyncIterator[AsyncSession]:
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[get_settings] = lambda: settings
    monkeypatch.setattr(
        "app.api.qa.ProviderRegistry.from_settings", lambda _settings: _qa_registry()
    )
    monkeypatch.setattr("app.api.health.database_is_ready", lambda: _ready())
    monkeypatch.setattr("app.main.database_is_ready", lambda: _ready())
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.post(
                "/api/qa/ask",
                json={"question": "What does DeltaGraph claim?", "include_model_prior": False},
            )
            assert response.status_code == 200
            payload = response.json()
            async with session_factory() as memory_session:
                memory_trait = models.ResearchMemoryTrait(
                    trait_kind="research_interest",
                    label="Graph update methods",
                    summary="A testable ranking hint derived from question history.",
                    confidence=0.8,
                    source=models.ResearchMemorySource.HEURISTIC,
                    status=models.ResearchMemoryTraitStatus.CONFIRMED,
                )
                memory_session.add(memory_trait)
                await memory_session.commit()
                memory_trait_id = str(memory_trait.id)
            follow_up_response = await client.post(
                "/api/qa/ask",
                json={
                    "question": "Which of those is cheaper?",
                    "include_model_prior": False,
                    "session_id": payload["session_id"],
                },
            )
            assert follow_up_response.status_code == 200
            follow_up_payload = follow_up_response.json()
            sessions_response = await client.get("/api/qa/sessions")
            session_response = await client.get(
                f"/api/qa/sessions/{payload['session_id']}"
            )
            search_response = await client.get(
                "/api/qa/search", params={"q": "DeltaGraph"}
            )
            memory_response = await client.get("/api/research-memory")
            turn_response = await client.get(f"/api/qa/turns/{payload['turn_id']}")
            cited_assertion_id = payload["knowledge_base_answer"][0]["assertion_ids"][0]
            cited_assertion = next(
                item
                for item in payload["retrieved_subgraph"]["assertions"]
                if item["id"] == cited_assertion_id
            )
            evidence_response = await client.get(
                f"/api/evidence/{cited_assertion['evidence_span_id']}",
                params={"assertion_id": cited_assertion_id},
            )
            content_response = await client.get(evidence_response.json()["content_url"])
    finally:
        app.dependency_overrides.clear()

    assert turn_response.status_code == 200
    assert sessions_response.status_code == 200
    assert sessions_response.json()["items"][0]["turn_count"] == 2
    assert session_response.status_code == 200
    assert session_response.json()["turns"][0]["turn_id"] == payload["turn_id"]
    assert search_response.status_code == 200
    assert search_response.json()["items"][0]["turn_id"] == payload["turn_id"]
    assert memory_response.status_code == 200
    assert memory_response.json()["question_count"] == 2
    assert memory_response.json()["topics"]
    assert evidence_response.status_code == 200
    evidence_payload = evidence_response.json()
    assert evidence_payload["assertion_id"] == cited_assertion_id
    assert evidence_payload["graph_path"][0]["source_name"] == "DeltaGraph"
    assert evidence_payload["graph_path"][0]["target_name"] == "incremental updates reduce cost"
    assert evidence_payload["extraction_run"]["stage"] == "extraction"
    assert evidence_payload["extraction_run"]["model"] == "mock-extraction"
    assert content_response.status_code == 200
    assert b"incremental updates reduce cost" in content_response.content
    assert payload["knowledge_base_answer"][0]["assertion_ids"]
    assert payload["knowledge_base_answer"][0]["graph_path_ids"]
    planning_audit = follow_up_payload["audit"]["query_planning"]
    assert planning_audit["referenced_prior_turn_ids"] == [payload["turn_id"]]
    assert planning_audit["memory_signal_ids_used"] == [memory_trait_id]
    assert planning_audit["ranking_hints"] == ["Graph update methods"]
    assert follow_up_payload["turn_id"] != payload["turn_id"]
    assert follow_up_payload["knowledge_base_answer"][0]["assertion_ids"]

    async with session_factory() as session:
        turn_id = UUID(payload["turn_id"])
        turn = await session.get(models.QATurn, turn_id)
        citations = list(
            (
                await session.scalars(
                    select(models.AnswerCitation).where(models.AnswerCitation.qa_turn_id == turn_id)
                )
            ).all()
        )
        follow_up_citations = list(
            (
                await session.scalars(
                    select(models.AnswerCitation).where(
                        models.AnswerCitation.qa_turn_id
                        == UUID(follow_up_payload["turn_id"])
                    )
                )
            ).all()
        )

    assert turn is not None
    assert turn.coverage_note == "Grounded answer."
    assert len(citations) == 1
    assert citations[0].assertion_id is not None
    assert citations[0].evidence_span_id is not None
    assert citations[0].graph_path_ids == payload["knowledge_base_answer"][0]["graph_path_ids"]
    assert follow_up_citations
    assert follow_up_citations[0].id != citations[0].id


async def _ready() -> bool:
    return True


@pytest.mark.asyncio
async def test_material_scoped_qa_filters_before_search_and_freezes_scope(
    seeded_database: tuple[Settings, AsyncEngine, async_sessionmaker[AsyncSession]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings, _engine, session_factory = seeded_database
    second_method = "OtherGraph"
    second_claim = "batch rebuilds increase update cost"
    async with session_factory() as session:
        second = await IngestionService(session, settings).enqueue_file(
            filename="other-paper.txt",
            content=f"{second_method} shows that {second_claim}.".encode(),
            media_type="text/plain",
        )
    await process_job(
        session_factory,
        second.job_id,
        settings,
        _ingestion_registry(second_method, second_claim),
    )

    async with session_factory() as session:
        documents = list(
            (
                await session.scalars(
                    select(models.Document).order_by(models.Document.created_at)
                )
            ).all()
        )
    first_document, second_document = documents

    async def override_session() -> AsyncIterator[AsyncSession]:
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[get_settings] = lambda: settings
    monkeypatch.setattr(
        "app.api.qa.ProviderRegistry.from_settings", lambda _settings: _qa_registry()
    )
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            suggestions = await client.get(
                "/api/qa/materials", params={"q": first_document.title[:5]}
            )
            excluded = await client.post(
                "/api/qa/ask",
                json={
                    "question": f"What does {second_method} claim?",
                    "include_model_prior": False,
                    "document_ids": [str(first_document.id)],
                },
            )
            included = await client.post(
                "/api/qa/ask",
                json={
                    "question": f"What does {second_method} claim?",
                    "include_model_prior": False,
                    "document_ids": [str(second_document.id)],
                },
            )
            before_invalid = len((await client.get("/api/qa/sessions")).json()["items"])
            invalid = await client.post(
                "/api/qa/ask",
                json={
                    "question": "This must not be saved",
                    "include_model_prior": False,
                    "document_ids": ["00000000-0000-0000-0000-000000000001"],
                },
            )
            after_invalid = len((await client.get("/api/qa/sessions")).json()["items"])
            restored = await client.get(
                f"/api/qa/turns/{included.json()['turn_id']}"
            )
    finally:
        app.dependency_overrides.clear()

    assert suggestions.status_code == 200
    suggestion_items = suggestions.json()["items"]
    assert str(first_document.id) in {
        item["document_id"] for item in suggestion_items
    }
    assert all(
        first_document.title[:5].casefold() in item["title"].casefold()
        for item in suggestion_items
    )
    assert excluded.status_code == 200
    assert excluded.json()["knowledge_base_answer"] == []
    assert excluded.json()["retrieved_subgraph"]["assertions"] == []
    assert "selected materials" in excluded.json()["coverage_note"]
    assert included.status_code == 200
    included_payload = included.json()
    assert included_payload["material_scope"][0]["document_id"] == str(
        second_document.id
    )
    assert {
        assertion["document_id"]
        for assertion in included_payload["retrieved_subgraph"]["assertions"]
    } == {str(second_document.id)}
    assert restored.status_code == 200
    assert restored.json()["material_scope"] == included_payload["material_scope"]
    assert invalid.status_code == 422
    assert before_invalid == after_invalid
