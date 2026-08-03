import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app import models
from app.database import Base
from app.services.qa import backfill_search_projection


@pytest.mark.asyncio
async def test_legacy_search_projection_backfill_is_weighted_and_idempotent() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)

    try:
        async with factory() as session:
            qa_session = models.QASession(title="Update strategies")
            session.add(qa_session)
            await session.flush()
            turn = models.QATurn(
                qa_session_id=qa_session.id,
                question="How does DeltaGraph update knowledge?",
                status=models.QATurnStatus.SUCCEEDED,
                answer_payload={
                    "knowledge_base_answer": [
                        {
                            "text": "DeltaGraph applies incremental resolution.",
                            "origin": "knowledge_base",
                        }
                    ],
                    "conflicts": [
                        {
                            "statement": "One source qualifies the latency result."
                        }
                    ],
                },
            )
            session.add(turn)
            await session.commit()

            assert await backfill_search_projection(session) == 1
            assert await backfill_search_projection(session) == 0

            document = await session.get(models.QATurnSearchDocument, turn.id)
            terms = list(
                (
                    await session.scalars(
                        select(models.QATurnSearchTerm).where(
                            models.QATurnSearchTerm.turn_id == turn.id
                        )
                    )
                ).all()
            )
            projection_count = int(
                await session.scalar(
                    select(func.count(models.QATurnSearchDocument.turn_id))
                )
                or 0
            )

        assert document is not None
        assert "incremental" in document.answer_text.casefold()
        assert projection_count == 1
        weights = {(item.term, item.field): item.weight for item in terms}
        assert weights[("deltagraph", "question")] == 3.0
        assert weights[("incremental", "answer")] == 1.5
        assert weights[("qualifies", "conflict")] == 2.0
    finally:
        await engine.dispose()
