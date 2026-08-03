from __future__ import annotations

import json
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app import models
from app.config import Settings
from app.database import Base
from app.providers import ProviderRegistry
from app.services.ingestion import IngestionService, process_job
from app.services.qa import QAService


@pytest.mark.asyncio
async def test_ten_document_evaluation_corpus_has_perfect_grounding_precision(
    tmp_path: Path,
) -> None:
    fixture_dir = Path(__file__).parent / "fixtures"
    manifest = json.loads((fixture_dir / "gold_graph.json").read_text())
    fixture_files = manifest["fixture_files"]
    assert len(fixture_files) >= 10

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    settings = Settings(environment="test", data_dir=tmp_path)
    registry = ProviderRegistry.from_settings(settings)

    try:
        for relative_name in fixture_files:
            fixture_path = fixture_dir / relative_name
            async with factory() as session:
                queued = await IngestionService(session, settings).enqueue_file(
                    filename=fixture_path.name,
                    content=fixture_path.read_bytes(),
                    media_type="text/markdown",
                )
            await process_job(factory, queued.job_id, settings, registry)

        async with factory() as session:
            document_count = await session.scalar(select(func.count(models.Document.id)))
            assert document_count == len(fixture_files)

            answer = await QAService(session, registry).ask(
                "What do the sources report about DeltaGraph and BatchGraph?",
                include_model_prior=False,
            )

        assert answer["knowledge_base_answer"]
        assert answer["audit"]["passed"] is True
        assert answer["audit"]["rejected_segment_count"] == 0
        assert {item["relationship"] for item in answer["conflicts"]} >= {
            "CONTRADICTS",
            "QUALIFIES",
        }

        subgraph = answer["retrieved_subgraph"]
        assertions = {item["id"]: item for item in subgraph["assertions"]}
        paths = {item["id"]: item for item in subgraph["paths"]}
        citation_count = 0
        supported_citation_count = 0
        for segment in answer["knowledge_base_answer"]:
            for assertion_id in segment["assertion_ids"]:
                citation_count += 1
                assertion = assertions[assertion_id]
                matching_path = any(
                    (assertion["edge_id"] and assertion["edge_id"] in paths[path_id]["edge_ids"])
                    or (assertion["node_id"] and assertion["node_id"] in paths[path_id]["node_ids"])
                    for path_id in segment["graph_path_ids"]
                )
                if assertion["is_active"] and assertion["has_evidence"] and matching_path:
                    supported_citation_count += 1

        grounded_citation_precision = supported_citation_count / citation_count
        unsupported_grounded_claims = citation_count - supported_citation_count
        assert grounded_citation_precision == 1.0
        assert unsupported_grounded_claims == 0
    finally:
        await engine.dispose()
