import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app import models
from app.database import Base
from app.services.research_memory import ResearchMemoryService


@pytest.mark.asyncio
async def test_research_memory_is_deterministic_traceable_and_editable() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)

    try:
        async with factory() as session:
            qa_session = models.QASession(title="Graph RAG")
            session.add(qa_session)
            await session.flush()
            session.add_all(
                [
                    models.QATurn(
                        qa_session_id=qa_session.id,
                        question="How does GraphRAG update knowledge incrementally?",
                        status=models.QATurnStatus.SUCCEEDED,
                    ),
                    models.QATurn(
                        qa_session_id=qa_session.id,
                        question="Which GraphRAG update method is cheapest?",
                        status=models.QATurnStatus.SUCCEEDED,
                    ),
                ]
            )
            await session.commit()

            service = ResearchMemoryService(session)
            first = await service.refresh()
            second = await service.refresh()

            assert first["question_count"] == 2
            assert first["topics"]
            graph_topic = next(
                topic
                for topic in first["topics"]
                if topic["topic_key"] == "graphrag"
            )
            assert graph_topic["turn_count"] == 2
            assert len(graph_topic["supports"]) == 2
            assert first["traits"]
            assert first["snapshot"]["synthesis_metadata"]["source"] == "heuristic"
            assert second["snapshot"]["id"] == first["snapshot"]["id"]
            snapshot_count = await session.scalar(
                select(func.count(models.ResearchMemorySnapshot.id))
            )
            assert snapshot_count == 1

            trait = first["traits"][0]
            confirmed = await service.update_trait(
                trait["id"],
                status="confirmed",
            )
            assert confirmed["status"] == models.ResearchMemoryTraitStatus.CONFIRMED

            edited = await service.update_trait(
                trait["id"],
                label="Graph retrieval systems",
                summary="A user-corrected research interest.",
            )
            assert edited["status"] == models.ResearchMemoryTraitStatus.EDITED
            assert edited["source"] == models.ResearchMemorySource.USER
            assert edited["confidence"] == 1.0

            session.add(
                models.QATurn(
                    qa_session_id=qa_session.id,
                    question="What evidence compares GraphRAG update strategies?",
                    status=models.QATurnStatus.SUCCEEDED,
                )
            )
            await session.commit()
            after_new_question = await service.refresh()
            matching_traits = [
                item
                for item in after_new_question["traits"]
                if item["id"] == trait["id"]
            ]
            assert len(matching_traits) == 1
            assert matching_traits[0]["label"] == "Graph retrieval systems"
            assert all(
                item["label"] != "Recurring research interest: Graphrag"
                for item in after_new_question["traits"]
            )

            await service.delete_trait(trait["id"])
            remaining_traits = await service.list_traits()
            assert all(item["id"] != trait["id"] for item in remaining_traits)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_duplicate_question_text_does_not_create_identity_traits() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)

    try:
        async with factory() as session:
            qa_session = models.QASession(title="Duplicates")
            session.add(qa_session)
            await session.flush()
            duplicate = "According to the imported report, what should be updated?"
            session.add_all(
                [
                    models.QATurn(
                        qa_session_id=qa_session.id,
                        question=duplicate,
                        status=models.QATurnStatus.SUCCEEDED,
                    ),
                    models.QATurn(
                        qa_session_id=qa_session.id,
                        question=duplicate,
                        status=models.QATurnStatus.SUCCEEDED,
                    ),
                ]
            )
            await session.commit()

            overview = await ResearchMemoryService(session).refresh()

        assert overview["traits"] == []
        assert all(
            topic["topic_key"]
            not in {"according", "imported", "report", "should", "updated"}
            for topic in overview["topics"]
        )
    finally:
        await engine.dispose()
