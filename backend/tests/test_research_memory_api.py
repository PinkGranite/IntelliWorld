from collections.abc import AsyncIterator

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app import models
from app.database import Base, get_session
from app.main import app


@pytest.mark.asyncio
async def test_research_memory_api_exposes_support_and_trait_lifecycle() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    async with factory() as session:
        qa_session = models.QASession(title="Graph updates")
        session.add(qa_session)
        await session.flush()
        session.add_all(
            [
                models.QATurn(
                    qa_session_id=qa_session.id,
                    question="How does GraphRAG update knowledge?",
                    status=models.QATurnStatus.SUCCEEDED,
                ),
                models.QATurn(
                    qa_session_id=qa_session.id,
                    question="Which GraphRAG update is incremental?",
                    status=models.QATurnStatus.SUCCEEDED,
                ),
            ]
        )
        await session.commit()

    async def override_session() -> AsyncIterator[AsyncSession]:
        async with factory() as session:
            yield session

    app.dependency_overrides[get_session] = override_session
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as client:
            refreshed = await client.post("/api/research-memory/refresh")
            topics = await client.get("/api/research-memory/topics")
            traits = await client.get("/api/research-memory/traits")
            trait = traits.json()[0]
            confirmed = await client.patch(
                f"/api/research-memory/traits/{trait['id']}",
                json={"status": "confirmed"},
            )
            edited = await client.patch(
                f"/api/research-memory/traits/{trait['id']}",
                json={
                    "label": "Graph retrieval update systems",
                    "summary": "A user-corrected interpretation.",
                },
            )
            overview_after_edit = await client.get("/api/research-memory")
            deleted = await client.delete(
                f"/api/research-memory/traits/{trait['id']}"
            )
            traits_after_delete = await client.get("/api/research-memory/traits")
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()

    assert refreshed.status_code == 200
    assert refreshed.json()["question_count"] == 2
    assert refreshed.json()["snapshot"]["synthesis_metadata"]["source"] == "heuristic"
    assert topics.status_code == 200
    graph_topic = next(
        topic for topic in topics.json() if topic["topic_key"] == "graphrag"
    )
    assert len(graph_topic["supports"]) == 2
    assert traits.status_code == 200
    assert trait["status"] == "inferred"
    assert trait["supports"]
    assert confirmed.status_code == 200
    assert confirmed.json()["status"] == "confirmed"
    assert edited.status_code == 200
    assert edited.json()["status"] == "edited"
    assert edited.json()["source"] == "user"
    assert overview_after_edit.status_code == 200
    assert any(
        item["label"] == "Graph retrieval update systems"
        for item in overview_after_edit.json()["traits"]
    )
    assert deleted.status_code == 204
    assert traits_after_delete.status_code == 200
    assert all(
        item["id"] != trait["id"] for item in traits_after_delete.json()
    )
