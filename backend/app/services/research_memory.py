"""Deterministic, question-derived research memory with auditable support links."""

from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol
from uuid import UUID

from sqlalchemy import delete, func, select

from app import models

_WORD_RE = re.compile(r"[a-zA-Z][a-zA-Z0-9_-]{2,}|[\u4e00-\u9fff]{2,12}")
_ALGORITHM_VERSION = "research-memory-v3"
_STOPWORDS = {
    "according",
    "about",
    "after",
    "also",
    "and",
    "are",
    "can",
    "could",
    "does",
    "for",
    "from",
    "have",
    "how",
    "imported",
    "into",
    "more",
    "most",
    "not",
    "report",
    "reported",
    "should",
    "that",
    "the",
    "their",
    "these",
    "this",
    "update",
    "updated",
    "updates",
    "what",
    "when",
    "where",
    "which",
    "why",
    "with",
    "一般",
    "什么",
    "可以",
    "如何",
    "是否",
    "这个",
    "这些",
    "哪些",
    "进行",
}


class ResearchMemoryRepository(Protocol):
    async def completed_turns(self) -> list[models.QATurn]: ...

    async def latest_snapshot(self) -> models.ResearchMemorySnapshot | None: ...


class SQLAlchemyResearchMemoryRepository:
    def __init__(self, session: Any):
        self.session = session

    async def completed_turns(self) -> list[models.QATurn]:
        return list(
            (
                await self.session.scalars(
                    select(models.QATurn)
                    .where(
                        models.QATurn.status.in_(
                            [
                                models.QATurnStatus.SUCCEEDED,
                                models.QATurnStatus.COMPLETED,
                            ]
                        )
                    )
                    .order_by(models.QATurn.created_at, models.QATurn.id)
                )
            ).all()
        )

    async def latest_snapshot(self) -> models.ResearchMemorySnapshot | None:
        result: models.ResearchMemorySnapshot | None = await self.session.scalar(
            select(models.ResearchMemorySnapshot)
            .order_by(models.ResearchMemorySnapshot.created_at.desc())
            .limit(1)
        )
        return result


class ResearchMemoryService:
    """Build transparent memory artifacts from questions, never from evidence."""

    def __init__(self, session: Any):
        self.session = session
        self.repository: ResearchMemoryRepository = SQLAlchemyResearchMemoryRepository(session)

    async def refresh(self, *, commit: bool = True) -> dict[str, Any]:
        await self.session.flush()
        turns = await self.repository.completed_turns()
        fingerprint = _turn_fingerprint(turns)
        latest = await self.repository.latest_snapshot()
        if (
            latest is not None
            and latest.synthesis_metadata.get("fingerprint") == fingerprint
        ):
            return await self.overview()

        support_by_topic: dict[str, list[models.QATurn]] = defaultdict(list)
        for turn in turns:
            for topic_token in _question_topics(turn.question):
                support_by_topic[topic_token].append(turn)

        ranked_topics = sorted(
            support_by_topic.items(),
            key=lambda item: (-len(item[1]), item[0]),
        )[:30]
        active_keys = {key for key, _ in ranked_topics}
        existing_topics = {
            topic.topic_key: topic
            for topic in (
                await self.session.scalars(select(models.ResearchMemoryTopic))
            ).all()
        }
        for existing_topic in existing_topics.values():
            if existing_topic.topic_key not in active_keys:
                existing_topic.status = models.ResearchMemoryStatus.ARCHIVED

        for topic_key, support_turns in ranked_topics:
            first_seen = min(_as_utc(turn.created_at) for turn in support_turns)
            last_seen = max(_as_utc(turn.created_at) for turn in support_turns)
            current_topic = existing_topics.get(topic_key)
            if current_topic is None:
                current_topic = models.ResearchMemoryTopic(
                    topic_key=topic_key,
                    display_label=_display_label(topic_key),
                    first_seen_at=first_seen,
                    last_seen_at=last_seen,
                    turn_count=len(support_turns),
                    status=models.ResearchMemoryStatus.ACTIVE,
                )
                self.session.add(current_topic)
                await self.session.flush()
                existing_topics[topic_key] = current_topic
            else:
                current_topic.display_label = _display_label(topic_key)
                current_topic.first_seen_at = first_seen
                current_topic.last_seen_at = last_seen
                current_topic.turn_count = len(support_turns)
                current_topic.status = models.ResearchMemoryStatus.ACTIVE
                await self.session.execute(
                    delete(models.ResearchMemoryTopicSupport).where(
                        models.ResearchMemoryTopicSupport.topic_id
                        == current_topic.id
                    )
                )
            for turn in support_turns:
                self.session.add(
                    models.ResearchMemoryTopicSupport(
                        topic_id=current_topic.id,
                        turn_id=turn.id,
                    )
                )

        await self._refresh_traits(ranked_topics)
        summary = _recent_summary(ranked_topics, len(turns))
        attention_deltas = _attention_deltas(ranked_topics)
        unresolved = [
            {
                "topic_key": topic_key,
                "label": _display_label(topic_key),
                "question_count": len(support_turns),
                "turn_ids": [str(turn.id) for turn in support_turns[-5:]],
            }
            for topic_key, support_turns in ranked_topics
            if len(support_turns) >= 2
        ][:8]
        self.session.add(
            models.ResearchMemorySnapshot(
                recent_exploration_summary=summary,
                attention_deltas=attention_deltas,
                unresolved_patterns=unresolved,
                synthesis_metadata={
                    "source": "heuristic",
                    "schema_version": _ALGORITHM_VERSION,
                    "fingerprint": fingerprint,
                    "question_count": len(turns),
                },
            )
        )
        if commit:
            await self.session.commit()
        else:
            await self.session.flush()
        return await self.overview()

    async def _refresh_traits(
        self, ranked_topics: list[tuple[str, list[models.QATurn]]]
    ) -> None:
        traits = list(
            (
                await self.session.scalars(select(models.ResearchMemoryTrait))
            ).all()
        )
        traits_by_kind = {trait.trait_kind: trait for trait in traits}
        traits_by_label = {trait.label: trait for trait in traits}
        active_candidate_ids: set[UUID] = set()
        for topic_key, support_turns in ranked_topics:
            distinct_question_count = len(
                {turn.question.strip().casefold() for turn in support_turns}
            )
            if distinct_question_count < 2:
                continue
            label = f"Recurring research interest: {_display_label(topic_key)}"
            stable_kind = f"research_interest:{topic_key}"
            confidence = min(
                0.95,
                0.55
                + (distinct_question_count - 2) * 0.1
                + min(len(support_turns) - distinct_question_count, 2) * 0.04,
            )
            trait = traits_by_kind.get(stable_kind) or traits_by_label.get(label)
            inference_summary = (
                f"Inferred from {len(support_turns)} questions across "
                f"{distinct_question_count} distinct prompts that repeatedly "
                f"mention {_display_label(topic_key)}."
            )
            if trait is None:
                trait = models.ResearchMemoryTrait(
                    trait_kind=stable_kind,
                    label=label,
                    summary=inference_summary,
                    confidence=confidence,
                    source=models.ResearchMemorySource.HEURISTIC,
                    status=models.ResearchMemoryTraitStatus.INFERRED,
                )
                self.session.add(trait)
                await self.session.flush()
                traits.append(trait)
                traits_by_kind[stable_kind] = trait
                traits_by_label[label] = trait
            else:
                # ``trait_kind`` is the stable identity. The label remains
                # user-editable without allowing a later refresh to recreate
                # the original inference as a duplicate.
                trait.trait_kind = stable_kind
                if trait.status == models.ResearchMemoryTraitStatus.INFERRED:
                    trait.summary = inference_summary
                    trait.confidence = confidence
            active_candidate_ids.add(trait.id)
            await self.session.execute(
                delete(models.ResearchMemoryTraitSupport).where(
                    models.ResearchMemoryTraitSupport.trait_id == trait.id
                )
            )
            for turn in support_turns:
                self.session.add(
                    models.ResearchMemoryTraitSupport(
                        trait_id=trait.id,
                        turn_id=turn.id,
                    )
                )

        for trait in traits:
            if (
                trait.id not in active_candidate_ids
                and trait.source == models.ResearchMemorySource.HEURISTIC
                and trait.status == models.ResearchMemoryTraitStatus.INFERRED
            ):
                trait.status = models.ResearchMemoryTraitStatus.DELETED

    async def overview(self) -> dict[str, Any]:
        topics = await self.list_topics()
        traits = await self.list_traits()
        snapshot = await self.repository.latest_snapshot()
        question_count = int(
            await self.session.scalar(
                select(func.count(models.QATurn.id)).where(
                    models.QATurn.status.in_(
                        [
                            models.QATurnStatus.SUCCEEDED,
                            models.QATurnStatus.COMPLETED,
                        ]
                    )
                )
            )
            or 0
        )
        return {
            "topics": topics,
            "traits": traits,
            "snapshot": _snapshot_dict(snapshot) if snapshot else None,
            "question_count": question_count,
            "refreshed_at": snapshot.created_at if snapshot else None,
        }

    async def list_topics(self) -> list[dict[str, Any]]:
        topics = list(
            (
                await self.session.scalars(
                    select(models.ResearchMemoryTopic)
                    .where(
                        models.ResearchMemoryTopic.status
                        == models.ResearchMemoryStatus.ACTIVE
                    )
                    .order_by(
                        models.ResearchMemoryTopic.turn_count.desc(),
                        models.ResearchMemoryTopic.last_seen_at.desc(),
                    )
                )
            ).all()
        )
        return [
            {
                "id": topic.id,
                "topic_key": topic.topic_key,
                "display_label": topic.display_label,
                "first_seen_at": topic.first_seen_at,
                "last_seen_at": topic.last_seen_at,
                "turn_count": topic.turn_count,
                "status": topic.status,
                "supports": await self._support_rows(
                    models.ResearchMemoryTopicSupport,
                    models.ResearchMemoryTopicSupport.topic_id,
                    topic.id,
                ),
            }
            for topic in topics
        ]

    async def list_traits(self) -> list[dict[str, Any]]:
        traits = list(
            (
                await self.session.scalars(
                    select(models.ResearchMemoryTrait)
                    .where(
                        models.ResearchMemoryTrait.status
                        != models.ResearchMemoryTraitStatus.DELETED
                    )
                    .order_by(
                        models.ResearchMemoryTrait.status.desc(),
                        models.ResearchMemoryTrait.confidence.desc(),
                        models.ResearchMemoryTrait.updated_at.desc(),
                    )
                )
            ).all()
        )
        return [await self.trait_dict(trait) for trait in traits]

    async def trait_dict(self, trait: models.ResearchMemoryTrait) -> dict[str, Any]:
        return {
            "id": trait.id,
            "trait_kind": trait.trait_kind,
            "label": trait.label,
            "summary": trait.summary,
            "confidence": trait.confidence,
            "source": trait.source,
            "status": trait.status,
            "created_at": trait.created_at,
            "updated_at": trait.updated_at,
            "supports": await self._support_rows(
                models.ResearchMemoryTraitSupport,
                models.ResearchMemoryTraitSupport.trait_id,
                trait.id,
            ),
        }

    async def _support_rows(
        self, support_model: Any, foreign_key: Any, parent_id: UUID
    ) -> list[dict[str, Any]]:
        rows = (
            await self.session.execute(
                select(support_model, models.QATurn)
                .join(models.QATurn, support_model.turn_id == models.QATurn.id)
                .where(foreign_key == parent_id)
                .order_by(models.QATurn.created_at.desc())
            )
        ).all()
        return [
            {
                "turn_id": turn.id,
                "session_id": turn.qa_session_id,
                "question": turn.question,
                "created_at": turn.created_at,
            }
            for _, turn in rows
        ]

    async def update_trait(
        self,
        trait_id: UUID,
        *,
        label: str | None = None,
        summary: str | None = None,
        status: str | None = None,
    ) -> dict[str, Any]:
        trait = await self.session.get(models.ResearchMemoryTrait, trait_id)
        if trait is None:
            raise LookupError("research memory trait not found")
        if label is not None:
            trait.label = label.strip()
        if summary is not None:
            trait.summary = summary.strip()
        if status is not None:
            trait.status = models.ResearchMemoryTraitStatus(status)
        elif label is not None or summary is not None:
            trait.status = models.ResearchMemoryTraitStatus.EDITED
        if label is not None or summary is not None:
            trait.source = models.ResearchMemorySource.USER
            trait.confidence = 1.0
        await self.session.commit()
        await self.session.refresh(trait)
        return await self.trait_dict(trait)

    async def delete_trait(self, trait_id: UUID) -> None:
        trait = await self.session.get(models.ResearchMemoryTrait, trait_id)
        if trait is None:
            raise LookupError("research memory trait not found")
        trait.status = models.ResearchMemoryTraitStatus.DELETED
        await self.session.commit()


def _question_topics(question: str) -> list[str]:
    topics: list[str] = []
    for token in _WORD_RE.findall(question.casefold()):
        normalized = token.strip("_-")
        if len(normalized) < 2 or normalized in _STOPWORDS:
            continue
        if normalized not in topics:
            topics.append(normalized[:240])
    return topics[:12]


def _display_label(topic_key: str) -> str:
    if re.fullmatch(r"[a-z0-9_-]+", topic_key):
        return topic_key.replace("_", " ").replace("-", " ").title()
    return topic_key


def _turn_fingerprint(turns: list[models.QATurn]) -> str:
    payload = "\n".join(
        [_ALGORITHM_VERSION, *(f"{turn.id}:{turn.question}" for turn in turns)]
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _recent_summary(
    ranked_topics: list[tuple[str, list[models.QATurn]]], question_count: int
) -> str:
    if not ranked_topics:
        return "No research questions have been recorded yet."
    labels = [_display_label(topic) for topic, _ in ranked_topics[:3]]
    if len(labels) == 1:
        focus = labels[0]
    else:
        focus = ", ".join(labels[:-1]) + f" and {labels[-1]}"
    return (
        f"Across {question_count} recorded questions, recent exploration most often "
        f"returns to {focus}. This is a question-derived summary, not a mastery judgment."
    )


def _attention_deltas(
    ranked_topics: list[tuple[str, list[models.QATurn]]],
) -> list[dict[str, Any]]:
    now = datetime.now(UTC)
    recent_cutoff = now - timedelta(days=30)
    previous_cutoff = now - timedelta(days=60)
    deltas: list[dict[str, Any]] = []
    for topic, turns in ranked_topics[:10]:
        recent = sum(_as_utc(turn.created_at) >= recent_cutoff for turn in turns)
        previous = sum(
            previous_cutoff
            <= _as_utc(turn.created_at)
            < recent_cutoff
            for turn in turns
        )
        deltas.append(
            {
                "topic_key": topic,
                "label": _display_label(topic),
                "recent_count": recent,
                "previous_count": previous,
                "delta": recent - previous,
            }
        )
    return deltas


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _snapshot_dict(snapshot: models.ResearchMemorySnapshot) -> dict[str, Any]:
    return {
        "id": snapshot.id,
        "recent_exploration_summary": snapshot.recent_exploration_summary,
        "attention_deltas": snapshot.attention_deltas,
        "unresolved_patterns": snapshot.unresolved_patterns,
        "synthesis_metadata": snapshot.synthesis_metadata,
        "created_at": snapshot.created_at,
    }
