from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from alembic.config import Config
from sqlalchemy import create_engine, inspect

from alembic import command
from app.config import Settings, get_settings
from app.main import app


@pytest.mark.asyncio
async def test_health_and_ready_routes_reflect_database_availability(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _unavailable() -> bool:
        return False

    monkeypatch.setattr("app.api.health.database_is_ready", _unavailable)
    monkeypatch.setattr("app.main.database_is_ready", _unavailable)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        health = await client.get("/api/health")
        ready = await client.get("/api/ready")
        root_ready = await client.get("/ready")

    assert health.status_code == 200
    assert health.json() == {
        "status": "degraded",
        "database": "unavailable",
        "version": "0.1.0",
    }
    assert ready.status_code == 503
    assert ready.json() == {
        "status": "degraded",
        "database": "unavailable",
        "version": "0.1.0",
    }
    assert root_ready.status_code == 503
    assert root_ready.json() == {"status": "degraded"}


@pytest.mark.asyncio
async def test_active_configuration_returns_stage_specific_model_configuration(
    tmp_path: Path,
) -> None:
    settings = Settings(
        environment="test",
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'config.db'}",
        data_dir=tmp_path / "data",
        extraction_provider="mock",
        extraction_model="extract-v2",
        resolution_provider="mock",
        resolution_model="resolve-v3",
        summarization_provider="mock",
        summarization_model="summary-v1",
        query_planning_provider="mock",
        query_planning_model="query-v4",
        answer_provider="mock",
        answer_model="answer-v5",
        citation_audit_provider="mock",
        citation_audit_model="audit-v6",
        research_memory_provider="mock",
        research_memory_model="memory-v8",
        embedding_provider="mock",
        embedding_model="embed-v7",
        max_upload_bytes=123,
        max_graph_edges=456,
    )
    app.dependency_overrides[get_settings] = lambda: settings
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.get("/api/config/active")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    payload = response.json()
    assert payload["models"]["answer"]["provider"] == "mock"
    assert payload["models"]["answer"]["model"] == "answer-v5"
    assert payload["models"]["resolution"]["model"] == "resolve-v3"
    assert payload["models"]["research_memory"]["model"] == "memory-v8"
    assert payload["models"]["embedding"]["model"] == "embed-v7"
    assert payload["limits"]["max_upload_bytes"] == 123
    assert payload["limits"]["max_graph_edges"] == 456


@pytest.mark.asyncio
async def test_model_configuration_can_be_updated_and_restored(tmp_path: Path) -> None:
    settings = Settings(
        environment="test",
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'config-update.db'}",
        data_dir=tmp_path / "data",
        extraction_provider="mock",
        resolution_provider="mock",
        summarization_provider="mock",
        query_planning_provider="mock",
        answer_provider="mock",
        answer_model="answer-default-v1",
        citation_audit_provider="mock",
        research_memory_provider="mock",
        embedding_provider="mock",
    )
    app.dependency_overrides[get_settings] = lambda: settings
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            updated = await client.put(
                "/api/config/models",
                json={
                    "models": {
                        "answer": {
                            "provider": "mock",
                            "model": "answer-user-selected-v2",
                            "temperature": 0.3,
                            "max_tokens": 2048,
                        }
                    }
                },
            )
            active = await client.get("/api/config/active")
            restored = await client.delete("/api/config/models")
    finally:
        app.dependency_overrides.clear()

    assert updated.status_code == 200
    assert updated.json()["models"]["answer"]["model"] == "answer-user-selected-v2"
    assert updated.json()["model_overrides_active"] is True
    assert active.json()["models"]["answer"]["temperature"] == 0.3
    assert restored.status_code == 200
    assert restored.json()["models"]["answer"]["model"] == "answer-default-v1"
    assert restored.json()["model_overrides_active"] is False


@pytest.mark.asyncio
async def test_model_configuration_rejects_incompatible_provider(tmp_path: Path) -> None:
    settings = Settings(environment="test", data_dir=tmp_path / "data")
    app.dependency_overrides[get_settings] = lambda: settings
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.put(
                "/api/config/models",
                json={"models": {"embedding": {"provider": "anthropic", "model": "x"}}},
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 422
    assert not (settings.data_dir / "model-overrides.json").exists()


def test_alembic_upgrade_creates_core_tables(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "alembic.db"
    monkeypatch.setenv("IW_DATABASE_URL", f"sqlite:///{db_path}")
    get_settings.cache_clear()
    backend_dir = Path(__file__).resolve().parents[1]
    config = Config(str(backend_dir / "alembic.ini"))
    config.set_main_option("script_location", str(backend_dir / "alembic"))

    try:
        command.upgrade(config, "head")
        engine = create_engine(f"sqlite:///{db_path}")
        try:
            table_names = set(inspect(engine).get_table_names())
        finally:
            engine.dispose()
    finally:
        get_settings.cache_clear()

    assert {
        "documents",
        "document_versions",
        "chunks",
        "assertions",
        "evidence_spans",
        "qa_turns",
        "answer_citations",
        "import_batches",
        "import_batch_items",
        "qa_turn_search_documents",
        "qa_turn_search_terms",
        "research_memory_topics",
        "research_memory_topic_support",
        "research_memory_traits",
        "research_memory_trait_support",
        "research_memory_snapshots",
    }.issubset(table_names)
