"""Deterministic pre-retrieval planning for conversational, memory-aware QA."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Any, Protocol
from uuid import UUID

from sqlalchemy import select

from app import models


@dataclass(slots=True)
class PriorTurnSignal:
    id: str
    question: str


@dataclass(slots=True)
class MemorySignal:
    id: str
    label: str
    confidence: float
    status: str


@dataclass(slots=True)
class QueryPlan:
    raw_question: str
    resolved_query_text: str
    referenced_prior_turn_ids: list[str]
    memory_signal_ids_used: list[str]
    ranking_hints: list[str]
    reasoning_notes: list[str]
    fallback_used: bool = False

    def audit_payload(self) -> dict[str, Any]:
        return asdict(self)


class QueryPlanningRepository(Protocol):
    async def recent_turns(
        self, session_id: str, *, limit: int = 3
    ) -> list[PriorTurnSignal]: ...

    async def eligible_memory_signals(
        self, *, limit: int = 5
    ) -> list[MemorySignal]: ...


class SQLAlchemyQueryPlanningRepository:
    def __init__(self, session: Any):
        self.session = session

    async def recent_turns(
        self, session_id: str, *, limit: int = 3
    ) -> list[PriorTurnSignal]:
        try:
            parsed_id: Any = UUID(session_id)
        except (TypeError, ValueError):
            parsed_id = session_id
        rows = (
            await self.session.scalars(
                select(models.QATurn)
                .where(
                    models.QATurn.qa_session_id == parsed_id,
                    models.QATurn.status.in_(
                        [
                            models.QATurnStatus.SUCCEEDED,
                            models.QATurnStatus.COMPLETED,
                        ]
                    ),
                )
                .order_by(models.QATurn.created_at.desc())
                .limit(limit)
            )
        ).all()
        return [
            PriorTurnSignal(id=str(turn.id), question=turn.question)
            for turn in reversed(rows)
        ]

    async def eligible_memory_signals(
        self, *, limit: int = 5
    ) -> list[MemorySignal]:
        rows = (
            await self.session.scalars(
                select(models.ResearchMemoryTrait)
                .where(
                    models.ResearchMemoryTrait.status.in_(
                        [
                            models.ResearchMemoryTraitStatus.INFERRED,
                            models.ResearchMemoryTraitStatus.CONFIRMED,
                            models.ResearchMemoryTraitStatus.EDITED,
                        ]
                    ),
                    models.ResearchMemoryTrait.confidence >= 0.6,
                )
                .order_by(
                    models.ResearchMemoryTrait.status.desc(),
                    models.ResearchMemoryTrait.confidence.desc(),
                    models.ResearchMemoryTrait.updated_at.desc(),
                )
                .limit(limit)
            )
        ).all()
        return [
            MemorySignal(
                id=str(trait.id),
                label=trait.label,
                confidence=float(trait.confidence),
                status=trait.status.value,
            )
            for trait in rows
        ]


class QueryPlanningService:
    """Resolve conversational references without turning memory into evidence."""

    def __init__(self, repository_or_session: QueryPlanningRepository | Any):
        if callable(getattr(repository_or_session, "recent_turns", None)):
            self.repository = repository_or_session
        else:
            self.repository = SQLAlchemyQueryPlanningRepository(repository_or_session)

    async def plan(self, question: str, *, session_id: str | None) -> QueryPlan:
        raw_question = question.strip()
        try:
            prior_turns = (
                await self.repository.recent_turns(session_id, limit=3)
                if session_id
                else []
            )
            memory_signals = await self.repository.eligible_memory_signals(limit=5)
        except Exception:
            return QueryPlan(
                raw_question=raw_question,
                resolved_query_text=raw_question,
                referenced_prior_turn_ids=[],
                memory_signal_ids_used=[],
                ranking_hints=[],
                reasoning_notes=["Planning data was unavailable; raw-question retrieval was used."],
                fallback_used=True,
            )

        referenced_prior_turns: list[PriorTurnSignal] = []
        resolved_query = raw_question
        notes: list[str] = []
        if prior_turns and _needs_conversation_context(raw_question):
            referenced_prior_turns = prior_turns[-2:]
            context_text = " | ".join(item.question for item in referenced_prior_turns)
            resolved_query = f"{raw_question}\nConversation context: {context_text}"
            notes.append(
                "Recent questions were used only to resolve conversational references."
            )

        ranking_hints = [signal.label for signal in memory_signals]
        if ranking_hints:
            notes.append(
                "Question-derived memory supplied non-exclusive ranking hints; "
                "it did not constrain documents, assertions, evidence, or graph paths."
            )

        return QueryPlan(
            raw_question=raw_question,
            resolved_query_text=resolved_query,
            referenced_prior_turn_ids=[item.id for item in referenced_prior_turns],
            memory_signal_ids_used=[item.id for item in memory_signals],
            ranking_hints=ranking_hints,
            reasoning_notes=notes,
        )


_FOLLOW_UP_MARKERS = re.compile(
    r"(^|\s)(it|that|those|these|they|them|其中|这个|这些|上述|前面|后者|前者)(\s|$)",
    re.IGNORECASE,
)


def _needs_conversation_context(question: str) -> bool:
    if _FOLLOW_UP_MARKERS.search(question):
        return True
    normalized = question.strip().casefold()
    return len(normalized) <= 80 and normalized.startswith(
        (
            "and ",
            "what about",
            "how about",
            "why ",
            "which ",
            "那",
            "那么",
            "为什么",
            "哪一种",
        )
    )
