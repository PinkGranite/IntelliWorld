from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.providers import ProviderRegistry, StructuredOutputError


@dataclass(frozen=True, slots=True)
class MentionToResolve:
    local_id: str
    name: str
    node_type: str
    description: str | None = None
    identifiers: dict[str, str] | None = None


@dataclass(frozen=True, slots=True)
class CanonicalCandidate:
    node_id: str
    name: str
    node_type: str
    aliases: tuple[str, ...] = ()
    description: str | None = None
    identifiers: dict[str, str] | None = None


@dataclass(frozen=True, slots=True)
class ResolutionDecision:
    local_id: str
    canonical_node_id: str | None
    create_new: bool
    confidence: float
    method: str
    explanation: str
    candidate_ids: tuple[str, ...]
    provider: str | None = None
    model: str | None = None
    usage: dict[str, int] | None = None


class ResolutionModelOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    chosen_candidate_id: str | None
    create_new: bool
    confidence: float = Field(ge=0, le=1)
    explanation: str


class IncrementalResolver:
    """Resolve only new mentions against existing and current-document nodes."""

    def __init__(
        self,
        registry: ProviderRegistry,
        *,
        max_candidates: int = 8,
        deterministic_threshold: float = 1.0,
        candidate_threshold: float = 0.42,
    ) -> None:
        self.registry = registry
        self.max_candidates = max_candidates
        self.deterministic_threshold = deterministic_threshold
        self.candidate_threshold = candidate_threshold

    async def resolve(
        self,
        mentions: Iterable[MentionToResolve],
        existing: Iterable[CanonicalCandidate],
    ) -> list[ResolutionDecision]:
        candidate_pool = list(existing)
        decisions: list[ResolutionDecision] = []
        for mention in mentions:
            ranked = rank_candidates(
                mention,
                candidate_pool,
                limit=self.max_candidates,
                minimum_score=self.candidate_threshold,
            )
            deterministic = deterministic_match(mention, ranked)
            if deterministic is not None:
                decision = ResolutionDecision(
                    local_id=mention.local_id,
                    canonical_node_id=deterministic.node_id,
                    create_new=False,
                    confidence=1.0,
                    method="deterministic",
                    explanation="normalized name/identifier and node type match",
                    candidate_ids=tuple(candidate.node_id for candidate, _ in ranked),
                )
            elif mention.node_type.casefold() == "claim":
                decision = ResolutionDecision(
                    local_id=mention.local_id,
                    canonical_node_id=None,
                    create_new=True,
                    confidence=1.0,
                    method="claim_identity",
                    explanation=(
                        "non-identical claims remain separate to preserve wording "
                        "and disagreement"
                    ),
                    candidate_ids=tuple(candidate.node_id for candidate, _ in ranked),
                )
            elif ranked and all(
                candidate.node_id.startswith("local:")
                for candidate, _score in ranked
            ):
                decision = ResolutionDecision(
                    local_id=mention.local_id,
                    canonical_node_id=None,
                    create_new=True,
                    confidence=1.0,
                    method="local_identity",
                    explanation=(
                        "non-identical mentions within one document remain separate; "
                        "fuzzy model resolution is reserved for persisted candidates"
                    ),
                    candidate_ids=tuple(candidate.node_id for candidate, _ in ranked),
                )
            elif not ranked:
                decision = ResolutionDecision(
                    local_id=mention.local_id,
                    canonical_node_id=None,
                    create_new=True,
                    confidence=1.0,
                    method="no_candidate",
                    explanation="no plausible existing canonical node",
                    candidate_ids=(),
                )
            else:
                decision = await self._model_decision(mention, ranked)
            decisions.append(decision)
            if decision.create_new:
                # Give later mentions from the same document a deterministic local
                # candidate without forcing a corpus-wide second pass.
                candidate_pool.append(
                    CanonicalCandidate(
                        node_id=f"local:{mention.local_id}",
                        name=mention.name,
                        node_type=mention.node_type,
                        description=mention.description,
                        identifiers=mention.identifiers,
                    )
                )
        return decisions

    async def _model_decision(
        self,
        mention: MentionToResolve,
        ranked: list[tuple[CanonicalCandidate, float]],
    ) -> ResolutionDecision:
        candidates = [
            {
                "id": candidate.node_id,
                "name": candidate.name,
                "type": candidate.node_type,
                "aliases": list(candidate.aliases),
                "description": candidate.description,
                "identifiers": candidate.identifiers or {},
                "lexical_score": round(score, 4),
            }
            for candidate, score in ranked
        ]
        system = (
            "Resolve a source mention to the same real-world/research object only "
            "when identity is justified. Similar or related concepts are not identical. "
            "Choose create_new when evidence is insufficient."
        )
        user = f"MENTION\n{_json(mention)}\n\nCANONICAL_CANDIDATES\n{_json(candidates)}"
        result = None
        for attempt in range(2):
            retry_instruction = ""
            if attempt:
                retry_instruction = (
                    " Your previous response failed schema validation. Return exactly "
                    "chosen_candidate_id, create_new, confidence, and explanation."
                )
            try:
                result = await self.registry.generation(
                    "resolution"
                ).generate_structured(
                    system + retry_instruction,
                    user,
                    ResolutionModelOutput,
                )
                break
            except StructuredOutputError:
                if attempt == 1:
                    return ResolutionDecision(
                        local_id=mention.local_id,
                        canonical_node_id=None,
                        create_new=True,
                        confidence=0,
                        method="model_fallback",
                        explanation=(
                            "resolution model failed structured validation; "
                            "created a separate node conservatively"
                        ),
                        candidate_ids=tuple(
                            candidate.node_id for candidate, _ in ranked
                        ),
                    )
        if result is None:
            raise ValueError("resolution model produced no decision")
        output = ResolutionModelOutput.model_validate(result.data)
        allowed = {candidate.node_id for candidate, _ in ranked}
        chosen = output.chosen_candidate_id
        if output.create_new:
            chosen = None
        elif chosen not in allowed:
            # Never allow the model to invent a canonical target.
            chosen = None
            output = output.model_copy(
                update={
                    "create_new": True,
                    "confidence": 0,
                    "explanation": "model returned a candidate outside the supplied set",
                }
            )
        return ResolutionDecision(
            local_id=mention.local_id,
            canonical_node_id=chosen,
            create_new=output.create_new,
            confidence=output.confidence,
            method="model",
            explanation=output.explanation,
            candidate_ids=tuple(candidate.node_id for candidate, _ in ranked),
            provider=result.provider,
            model=result.model,
            usage={
                "input_tokens": result.usage.input_tokens,
                "output_tokens": result.usage.output_tokens,
                "total_tokens": result.usage.total_tokens,
            },
        )


def normalize_entity_name(value: str) -> str:
    value = unicodedata.normalize("NFKC", value).casefold()
    value = re.sub(r"[\W_]+", " ", value, flags=re.UNICODE)
    return " ".join(value.split())


def rank_candidates(
    mention: MentionToResolve,
    candidates: Iterable[CanonicalCandidate],
    *,
    limit: int = 8,
    minimum_score: float = 0.42,
) -> list[tuple[CanonicalCandidate, float]]:
    ranked: list[tuple[CanonicalCandidate, float]] = []
    for candidate in candidates:
        if candidate.node_type.casefold() != mention.node_type.casefold():
            continue
        identifier_score = _identifier_score(mention.identifiers or {}, candidate.identifiers or {})
        names = (candidate.name, *candidate.aliases)
        name_score = max(
            (_name_similarity(mention.name, candidate_name) for candidate_name in names),
            default=0,
        )
        score = max(identifier_score, name_score)
        if score >= minimum_score:
            ranked.append((candidate, score))
    ranked.sort(key=lambda item: (-item[1], item[0].node_id))
    return ranked[:limit]


def deterministic_match(
    mention: MentionToResolve,
    ranked: Iterable[tuple[CanonicalCandidate, float]],
) -> CanonicalCandidate | None:
    mention_name = normalize_entity_name(mention.name)
    mention_identifiers = _normalized_identifiers(mention.identifiers or {})
    exact: list[CanonicalCandidate] = []
    for candidate, _ in ranked:
        candidate_names = {
            normalize_entity_name(value) for value in (candidate.name, *candidate.aliases)
        }
        candidate_identifiers = _normalized_identifiers(candidate.identifiers or {})
        shared_identifier = bool(
            set(mention_identifiers.items()) & set(candidate_identifiers.items())
        )
        if mention_name in candidate_names or shared_identifier:
            exact.append(candidate)
    return exact[0] if len(exact) == 1 else None


def _identifier_score(left: dict[str, str], right: dict[str, str]) -> float:
    left_items = set(_normalized_identifiers(left).items())
    right_items = set(_normalized_identifiers(right).items())
    return 1.0 if left_items & right_items else 0.0


def _normalized_identifiers(value: dict[str, str]) -> dict[str, str]:
    return {
        normalize_entity_name(str(key)): normalize_entity_name(str(item))
        for key, item in value.items()
        if item
    }


def _name_similarity(left: str, right: str) -> float:
    left_normalized = normalize_entity_name(left)
    right_normalized = normalize_entity_name(right)
    if not left_normalized or not right_normalized:
        return 0
    left_tokens = set(left_normalized.split())
    right_tokens = set(right_normalized.split())
    jaccard = len(left_tokens & right_tokens) / len(left_tokens | right_tokens)
    sequence = SequenceMatcher(None, left_normalized, right_normalized).ratio()
    return max(jaccard, sequence * 0.9)


def _json(value: Any) -> str:
    import json

    if hasattr(value, "__dataclass_fields__"):
        from dataclasses import asdict

        value = asdict(value)
    return json.dumps(value, ensure_ascii=False, sort_keys=True)
