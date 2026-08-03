import pytest

from app.services.query_planning import (
    MemorySignal,
    PriorTurnSignal,
    QueryPlanningService,
)


class FakePlanningRepository:
    async def recent_turns(self, session_id: str, *, limit: int = 3):
        assert session_id == "session-1"
        return [
            PriorTurnSignal(id="turn-1", question="How does Graph RAG update knowledge?"),
            PriorTurnSignal(id="turn-2", question="Which approach is incremental?"),
        ][-limit:]

    async def eligible_memory_signals(self, *, limit: int = 5):
        return [
            MemorySignal(
                id="memory-1",
                label="Graph RAG",
                confidence=0.82,
                status="inferred",
            )
        ][:limit]


@pytest.mark.asyncio
async def test_follow_up_planning_discloses_context_and_memory_without_evidence_ids() -> None:
    plan = await QueryPlanningService(FakePlanningRepository()).plan(
        "Which of those is cheaper?",
        session_id="session-1",
    )

    assert "Conversation context:" in plan.resolved_query_text
    assert plan.referenced_prior_turn_ids == ["turn-1", "turn-2"]
    assert plan.memory_signal_ids_used == ["memory-1"]
    assert plan.ranking_hints == ["Graph RAG"]
    payload = plan.audit_payload()
    assert set(payload) == {
        "raw_question",
        "resolved_query_text",
        "referenced_prior_turn_ids",
        "memory_signal_ids_used",
        "ranking_hints",
        "reasoning_notes",
        "fallback_used",
    }
    assert not any(key.endswith("_ids") for key in payload if key.startswith("evidence"))


@pytest.mark.asyncio
async def test_standalone_question_keeps_raw_query_but_discloses_ranking_hints() -> None:
    question = "Compare knowledge graph update strategies across the imported papers."
    plan = await QueryPlanningService(FakePlanningRepository()).plan(
        question,
        session_id="session-1",
    )

    assert plan.resolved_query_text == question
    assert plan.referenced_prior_turn_ids == []
    assert plan.memory_signal_ids_used == ["memory-1"]


class BrokenPlanningRepository:
    async def recent_turns(self, session_id: str, *, limit: int = 3):
        raise RuntimeError("storage unavailable")

    async def eligible_memory_signals(self, *, limit: int = 5):
        raise RuntimeError("storage unavailable")


@pytest.mark.asyncio
async def test_planning_failure_falls_back_to_raw_question() -> None:
    plan = await QueryPlanningService(BrokenPlanningRepository()).plan(
        "What changed?",
        session_id="session-1",
    )

    assert plan.resolved_query_text == "What changed?"
    assert plan.fallback_used is True
    assert plan.memory_signal_ids_used == []
