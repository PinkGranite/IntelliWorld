"""Hybrid retrieval for research graph question answering."""

from __future__ import annotations

import math
import re
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any, Protocol
from uuid import UUID

from .graph_query import (
    EvidenceAssertion,
    GraphNeighborhood,
    GraphQueryService,
)
from .material_scope import MaterialScope

_TOKEN_RE = re.compile(r"[\w\-]+", flags=re.UNICODE)
_CONFLICT_PREDICATES = {"CONTRADICTS", "QUALIFIES"}


@dataclass(frozen=True, slots=True)
class SeedHit:
    node_id: str
    score: float
    channels: tuple[str, ...]


@dataclass(slots=True)
class RetrievalPackage:
    question: str
    seed_hits: list[SeedHit]
    subgraph: GraphNeighborhood
    conflicts: list[dict[str, Any]] = field(default_factory=list)
    missing_evidence_notes: list[str] = field(default_factory=list)
    material_scope: list[dict[str, Any]] = field(default_factory=list)

    @property
    def active_assertions(self) -> dict[str, EvidenceAssertion]:
        return {
            item.id: item
            for item in self.subgraph.assertions
            if item.is_active and item.has_evidence
        }

    @property
    def graph_path_ids(self) -> set[str]:
        return {path.id for path in self.subgraph.paths}

    @property
    def has_grounded_evidence(self) -> bool:
        return bool(self.active_assertions)

    @property
    def cross_material_synthesis(self) -> bool:
        return any(path.cross_material for path in self.subgraph.paths)

    def to_context_dict(self) -> dict[str, Any]:
        """Create the frozen context sent to the answer model."""

        graph = self.subgraph.to_dict()
        active_ids = set(self.active_assertions)
        graph["assertions"] = [
            assertion for assertion in graph["assertions"] if assertion["id"] in active_ids
        ]
        return {
            "question": self.question,
            "seed_hits": [asdict(item) for item in self.seed_hits],
            "graph": graph,
            "conflicts": self.conflicts,
            "missing_evidence_notes": self.missing_evidence_notes,
            "material_scope": self.material_scope,
            "cross_material_synthesis": self.cross_material_synthesis,
        }


class RetrievalRepository(Protocol):
    async def eligible_node_ids(
        self, document_version_ids: Sequence[str]
    ) -> list[str]: ...

    async def lexical_node_hits(
        self,
        query: str,
        *,
        limit: int,
        document_version_ids: Sequence[str] | None = None,
        eligible_node_ids: Sequence[str] | None = None,
    ) -> list[tuple[str, float]]: ...

    async def exact_alias_hits(
        self,
        candidates: Sequence[str],
        *,
        limit: int,
        eligible_node_ids: Sequence[str] | None = None,
    ) -> list[tuple[str, float]]: ...

    async def vector_node_hits(
        self,
        query_vector: Sequence[float],
        *,
        limit: int,
        document_version_ids: Sequence[str] | None = None,
        eligible_node_ids: Sequence[str] | None = None,
    ) -> list[tuple[str, float]]: ...


class RetrievalService:
    """Fuse exact, lexical and vector seeds, then expand at most two hops."""

    def __init__(
        self,
        repository_or_session: RetrievalRepository | Any,
        *,
        provider_registry: Any | None = None,
        graph_query: GraphQueryService | None = None,
    ):
        if _looks_like_repository(repository_or_session):
            self.repository: RetrievalRepository = repository_or_session
            graph_source = getattr(repository_or_session, "graph_repository", None)
            if graph_query is None and graph_source is None:
                raise ValueError("graph_query is required when a retrieval-only repository is used")
            self.graph_query = graph_query or GraphQueryService(graph_source)
        else:
            self.repository = SQLAlchemyRetrievalRepository(repository_or_session)
            self.graph_query = graph_query or GraphQueryService(repository_or_session)
        self.provider_registry = provider_registry

    async def retrieve(
        self,
        question: str,
        *,
        seed_limit: int = 12,
        max_hops: int = 2,
        max_nodes: int = 80,
        max_edges: int = 160,
        material_scope: MaterialScope | None = None,
    ) -> RetrievalPackage:
        question = question.strip()
        if not question:
            raise ValueError("question must not be empty")
        if not 1 <= seed_limit <= 50:
            raise ValueError("seed_limit must be between 1 and 50")

        aliases = _candidate_aliases(question)
        scoped_versions = (
            material_scope.document_version_ids if material_scope is not None else None
        )
        eligible_nodes: list[str] | None = None
        if scoped_versions is not None:
            eligible_method = getattr(self.repository, "eligible_node_ids", None)
            if not callable(eligible_method):
                raise ValueError("Retrieval repository does not support material scoping.")
            eligible_nodes = await eligible_method(scoped_versions)
            exact = await self.repository.exact_alias_hits(
                aliases,
                limit=seed_limit * 2,
                eligible_node_ids=eligible_nodes,
            )
            lexical = await self.repository.lexical_node_hits(
                question,
                limit=seed_limit * 3,
                document_version_ids=scoped_versions,
                eligible_node_ids=eligible_nodes,
            )
        else:
            exact = await self.repository.exact_alias_hits(aliases, limit=seed_limit * 2)
            lexical = await self.repository.lexical_node_hits(question, limit=seed_limit * 3)
        vector: list[tuple[str, float]] = []
        semantic_available = self.provider_registry is not None
        if self.provider_registry is not None:
            try:
                provider = self.provider_registry.embedding("embedding")
                result = await provider.embed([question], input_type="query")
                if result.vectors:
                    if scoped_versions is None:
                        vector = await self.repository.vector_node_hits(
                            result.vectors[0], limit=seed_limit * 3
                        )
                    else:
                        vector = await self.repository.vector_node_hits(
                            result.vectors[0],
                            limit=seed_limit * 3,
                            document_version_ids=scoped_versions,
                            eligible_node_ids=eligible_nodes or [],
                        )
            except Exception:
                # Lexical retrieval is a deliberate availability fallback. The
                # missing channel is reported to clients, never treated as zero
                # evidence.
                vector = []
                semantic_available = False

        seed_hits = _reciprocal_rank_fusion(
            {"alias": exact, "lexical": lexical, "vector": vector},
            limit=seed_limit,
        )
        notes: list[str] = []
        if not semantic_available and self.provider_registry is not None:
            notes.append(
                "Semantic retrieval was unavailable; results use exact and "
                "lexical graph matches only."
            )
        if not seed_hits:
            notes.append("No graph entities or claims matched the question.")
            if material_scope is not None:
                notes[-1] = "No graph entities or claims matched within the selected materials."
            return RetrievalPackage(
                question=question,
                seed_hits=[],
                subgraph=GraphNeighborhood(seed_node_ids=[]),
                missing_evidence_notes=notes,
                material_scope=(
                    material_scope.to_list() if material_scope is not None else []
                ),
            )

        graph_arguments: dict[str, Any] = {
            "max_hops": max_hops,
            "max_nodes": max_nodes,
            "max_edges": max_edges,
        }
        if scoped_versions is not None:
            graph_arguments["document_version_ids"] = scoped_versions
        subgraph = await self.graph_query.neighborhood(
            [hit.node_id for hit in seed_hits], **graph_arguments
        )
        if not subgraph.assertions:
            notes.append(
                "Matching graph structure exists, but it has no active source "
                "assertions with exact evidence excerpts."
            )
        if subgraph.truncated:
            notes.append("The retrieved graph neighborhood reached its safety limit.")
        return RetrievalPackage(
            question=question,
            seed_hits=seed_hits,
            subgraph=subgraph,
            conflicts=_group_conflicts(subgraph),
            missing_evidence_notes=notes,
            material_scope=(
                material_scope.to_list() if material_scope is not None else []
            ),
        )


class SQLAlchemyRetrievalRepository:
    """Database adapter for lexical, exact alias, and vector seed channels."""

    def __init__(self, session: Any, *, vector_candidate_cap: int = 5_000):
        self.session = session
        self.vector_candidate_cap = vector_candidate_cap

    async def eligible_node_ids(
        self, document_version_ids: Sequence[str]
    ) -> list[str]:
        if not document_version_ids:
            return []
        from sqlalchemy import select

        from app import models

        version_ids = _database_ids(document_version_ids)
        mention_nodes = (
            await self.session.execute(
                select(models.NodeMention.knowledge_node_id).where(
                    models.NodeMention.document_version_id.in_(version_ids),
                    models.NodeMention.knowledge_node_id.is_not(None),
                )
            )
        ).scalars().all()
        node_assertions = (
            await self.session.execute(
                select(models.Assertion.knowledge_node_id).where(
                    models.Assertion.document_version_id.in_(version_ids),
                    models.Assertion.status == models.AssertionStatus.ACTIVE,
                    models.Assertion.knowledge_node_id.is_not(None),
                )
            )
        ).scalars().all()
        edge_rows = (
            await self.session.execute(
                select(
                    models.KnowledgeEdge.source_node_id,
                    models.KnowledgeEdge.target_node_id,
                )
                .join(
                    models.Assertion,
                    models.Assertion.knowledge_edge_id == models.KnowledgeEdge.id,
                )
                .where(
                    models.Assertion.document_version_id.in_(version_ids),
                    models.Assertion.status == models.AssertionStatus.ACTIVE,
                    models.KnowledgeEdge.is_active.is_(True),
                )
            )
        ).all()
        return sorted(
            {
                str(identifier)
                for identifier in [
                    *mention_nodes,
                    *node_assertions,
                    *(value for row in edge_rows for value in row),
                ]
                if identifier is not None
            }
        )

    async def lexical_node_hits(
        self,
        query: str,
        *,
        limit: int,
        document_version_ids: Sequence[str] | None = None,
        eligible_node_ids: Sequence[str] | None = None,
    ) -> list[tuple[str, float]]:
        from sqlalchemy import func, or_, select

        from app import models

        model = models.KnowledgeNode
        name = _column(model, "canonical_name", "name", "label")
        description = _optional_column(model, "description")
        terms = _query_terms(query)
        if not terms:
            return []
        if eligible_node_ids is not None and not eligible_node_ids:
            return []
        clauses = [func.lower(name).like(f"%{_escape_like(term)}%", escape="\\") for term in terms]
        if description is not None:
            clauses.extend(
                func.lower(description).like(f"%{_escape_like(term)}%", escape="\\")
                for term in terms
            )
        statement = select(model).where(or_(*clauses))
        if eligible_node_ids is not None:
            statement = statement.where(
                _column(model, "id").in_(_database_ids(eligible_node_ids))
            )
        active = _optional_column(model, "is_active", "active")
        if active is not None:
            statement = statement.where(active.is_(True))
        result = await self.session.execute(statement.limit(limit * 4))

        scored: list[tuple[str, float]] = []
        for row in result.scalars().all():
            haystack = " ".join(
                str(value or "")
                for value in (
                    _value(row, "canonical_name", "name", "label"),
                    _value(row, "description"),
                )
            ).casefold()
            overlap = sum(1 for term in terms if term in haystack)
            scored.append((str(_value(row, "id")), overlap / len(terms)))
        # Source text is also a lexical seed channel. A matched chunk is
        # projected to the canonical nodes mentioned in it, rather than being
        # returned as an unconnected pseudo-node.
        mention_model = models.NodeMention
        chunk_model = models.Chunk
        chunk_text = _column(chunk_model, "text")
        chunk_clauses = [
            func.lower(chunk_text).like(f"%{_escape_like(term)}%", escape="\\") for term in terms
        ]
        chunk_statement = (
            select(
                _column(mention_model, "knowledge_node_id"),
                chunk_text,
            )
            .join(
                chunk_model,
                _column(chunk_model, "id") == _column(mention_model, "chunk_id"),
            )
            .where(
                _column(mention_model, "knowledge_node_id").is_not(None),
                or_(*chunk_clauses),
            )
        )
        if document_version_ids is not None:
            chunk_statement = chunk_statement.where(
                _column(chunk_model, "document_version_id").in_(
                    _database_ids(document_version_ids)
                )
            )
        chunk_rows = await self.session.execute(chunk_statement.limit(limit * 8))
        for node_identifier, text in chunk_rows.all():
            haystack = str(text or "").casefold()
            overlap = sum(1 for term in terms if term in haystack)
            scored.append((str(node_identifier), 0.9 * overlap / len(terms)))
        return _dedupe_ranked(scored, limit=limit)

    async def exact_alias_hits(
        self,
        candidates: Sequence[str],
        *,
        limit: int,
        eligible_node_ids: Sequence[str] | None = None,
    ) -> list[tuple[str, float]]:
        if not candidates or (eligible_node_ids is not None and not eligible_node_ids):
            return []
        from sqlalchemy import func, select

        from app import models

        model = models.NodeAlias
        alias = _column(model, "alias", "normalized_alias", "surface_form")
        node_id = _column(model, "knowledge_node_id", "node_id")
        normalized = list(dict.fromkeys(value.casefold() for value in candidates))
        normalized_alias = _optional_column(model, "normalized_alias")
        lookup_column = normalized_alias if normalized_alias is not None else func.lower(alias)
        statement = select(node_id, alias).where(lookup_column.in_(normalized))
        if eligible_node_ids is not None:
            statement = statement.where(
                node_id.in_(_database_ids(eligible_node_ids))
            )
        result = await self.session.execute(statement.limit(limit))
        return _dedupe_ranked([(str(row[0]), 1.0) for row in result.all()], limit=limit)

    async def vector_node_hits(
        self,
        query_vector: Sequence[float],
        *,
        limit: int,
        document_version_ids: Sequence[str] | None = None,
        eligible_node_ids: Sequence[str] | None = None,
    ) -> list[tuple[str, float]]:
        if not query_vector:
            return []
        from sqlalchemy import and_, or_, select

        from app import models

        model = _model(models, "Embedding", "EmbeddingRecord")
        owner_type = _column(model, "owner_type", "target_type")
        owner_id = _column(model, "owner_id", "target_id")
        vector_column = _column(model, "vector", "embedding")
        active = _optional_column(model, "is_active", "active")
        dialect_name = self.session.get_bind().dialect.name
        if dialect_name == "postgresql":
            distance = vector_column.op("<=>")(list(query_vector))
            statement = select(owner_type, owner_id, distance.label("distance"))
        else:
            statement = select(owner_type, owner_id, vector_column)
        if active is not None:
            statement = statement.where(active.is_(True))
        target_values: list[Any]
        if hasattr(models, "EmbeddingTarget"):
            target_values = [
                models.EmbeddingTarget.NODE,
                models.EmbeddingTarget.CLAIM,
                models.EmbeddingTarget.CHUNK,
            ]
        else:
            target_values = ["node", "claim", "chunk"]
        statement = statement.where(owner_type.in_(target_values))
        if document_version_ids is not None:
            version_ids = _database_ids(document_version_ids)
            eligible_ids = _database_ids(eligible_node_ids or ())
            scoped_conditions = [
                and_(
                    owner_type == models.EmbeddingTarget.CHUNK,
                    owner_id.in_(
                        select(models.Chunk.id).where(
                            models.Chunk.document_version_id.in_(version_ids)
                        )
                    ),
                ),
                and_(
                    owner_type == models.EmbeddingTarget.CLAIM,
                    owner_id.in_(
                        select(models.Assertion.id).where(
                            models.Assertion.document_version_id.in_(version_ids),
                            models.Assertion.status == models.AssertionStatus.ACTIVE,
                        )
                    ),
                ),
            ]
            if eligible_ids:
                scoped_conditions.append(
                    and_(
                        owner_type == models.EmbeddingTarget.NODE,
                        owner_id.in_(eligible_ids),
                    )
                )
            statement = statement.where(or_(*scoped_conditions))
        if dialect_name == "postgresql":
            # Rank globally in pgvector. Extra rows account for many chunks
            # collapsing onto the same canonical node.
            statement = statement.order_by(distance).limit(min(limit * 8, 1_000))
        else:
            statement = statement.limit(self.vector_candidate_cap)
        result = await self.session.execute(statement)
        scored: list[tuple[str, float]] = []
        chunk_scores: list[tuple[Any, float]] = []
        claim_scores: list[tuple[Any, float]] = []
        for target_type, identifier, vector_or_distance in result.all():
            score: float | None
            if dialect_name == "postgresql":
                score = 1.0 - float(vector_or_distance)
            else:
                candidate = _as_float_vector(vector_or_distance)
                score = _cosine_similarity(query_vector, candidate)
            if score is None:
                continue
            target_type_value = str(getattr(target_type, "value", target_type))
            if target_type_value == "chunk":
                chunk_scores.append((identifier, score))
            elif target_type_value == "claim":
                claim_scores.append((identifier, score))
            else:
                scored.append((str(identifier), score))

        if chunk_scores:
            mention_model = models.NodeMention
            chunk_ids = [identifier for identifier, _ in chunk_scores]
            score_by_chunk = {str(identifier): score for identifier, score in chunk_scores}
            mention_result = await self.session.execute(
                select(
                    _column(mention_model, "chunk_id"),
                    _column(mention_model, "knowledge_node_id"),
                ).where(
                    _column(mention_model, "chunk_id").in_(chunk_ids),
                    _column(mention_model, "knowledge_node_id").is_not(None),
                )
            )
            for chunk_id, node_identifier in mention_result.all():
                scored.append((str(node_identifier), score_by_chunk[str(chunk_id)]))
        if claim_scores:
            score_by_claim = {
                str(identifier): score for identifier, score in claim_scores
            }
            assertion_rows = (
                await self.session.execute(
                    select(
                        models.Assertion.id,
                        models.Assertion.knowledge_node_id,
                        models.Assertion.knowledge_edge_id,
                    ).where(
                        models.Assertion.id.in_(
                            [identifier for identifier, _ in claim_scores]
                        )
                    )
                )
            ).all()
            edge_scores: dict[str, float] = {}
            for assertion_id, node_identifier, edge_identifier in assertion_rows:
                score = score_by_claim[str(assertion_id)]
                if node_identifier is not None:
                    scored.append((str(node_identifier), score))
                elif edge_identifier is not None:
                    edge_key = str(edge_identifier)
                    edge_scores[edge_key] = max(score, edge_scores.get(edge_key, -math.inf))
            if edge_scores:
                edge_rows = (
                    await self.session.execute(
                        select(
                            models.KnowledgeEdge.id,
                            models.KnowledgeEdge.source_node_id,
                            models.KnowledgeEdge.target_node_id,
                        ).where(
                            models.KnowledgeEdge.id.in_(
                                _database_ids(list(edge_scores))
                            )
                        )
                    )
                ).all()
                for edge_id, source_id, target_id in edge_rows:
                    score = edge_scores[str(edge_id)]
                    scored.extend(
                        [(str(source_id), score), (str(target_id), score)]
                    )
        if eligible_node_ids is not None:
            allowed = set(str(identifier) for identifier in eligible_node_ids)
            scored = [item for item in scored if item[0] in allowed]
        return _dedupe_ranked(scored, limit=limit)


def _reciprocal_rank_fusion(
    channels: Mapping[str, Sequence[tuple[str, float]]],
    *,
    limit: int,
    rank_constant: int = 60,
) -> list[SeedHit]:
    scores: dict[str, float] = defaultdict(float)
    sources: dict[str, set[str]] = defaultdict(set)
    for channel, ranked in channels.items():
        for rank, (node_id, channel_score) in enumerate(ranked, start=1):
            if channel_score <= 0:
                continue
            identifier = str(node_id)
            scores[identifier] += (1.0 + min(channel_score, 1.0)) / (rank_constant + rank)
            sources[identifier].add(channel)
    ordered = sorted(scores, key=lambda key: (-scores[key], key))[:limit]
    return [
        SeedHit(
            node_id=node_id,
            score=round(scores[node_id], 8),
            channels=tuple(sorted(sources[node_id])),
        )
        for node_id in ordered
    ]


def _group_conflicts(graph: GraphNeighborhood) -> list[dict[str, Any]]:
    assertions_by_edge: dict[str, list[str]] = defaultdict(list)
    for assertion in graph.assertions:
        if assertion.edge_id:
            assertions_by_edge[assertion.edge_id].append(assertion.id)

    conflicts: list[dict[str, Any]] = []
    for edge in graph.edges:
        predicate = edge.predicate.upper()
        if predicate not in _CONFLICT_PREDICATES:
            continue
        assertion_ids = sorted(assertions_by_edge.get(edge.id, ()))
        if not assertion_ids:
            continue
        conflicts.append(
            {
                "relationship": predicate,
                "source_node_id": edge.source_node_id,
                "target_node_id": edge.target_node_id,
                "edge_id": edge.id,
                "assertion_ids": assertion_ids,
                "graph_path_ids": [path.id for path in graph.paths if edge.id in path.edge_ids],
            }
        )
    return conflicts


def _candidate_aliases(question: str) -> list[str]:
    terms = _query_terms(question)
    candidates = [question.strip()]
    candidates.extend(terms)
    candidates.extend(
        " ".join(terms[start:end])
        for start in range(len(terms))
        for end in range(start + 2, min(len(terms), start + 5) + 1)
    )
    return list(dict.fromkeys(value.casefold() for value in candidates if value))


def _query_terms(query: str) -> list[str]:
    return list(
        dict.fromkeys(token.casefold() for token in _TOKEN_RE.findall(query) if len(token) > 1)
    )


def _dedupe_ranked(values: Iterable[tuple[str, float]], *, limit: int) -> list[tuple[str, float]]:
    scores: dict[str, float] = {}
    for identifier, score in values:
        key = str(identifier)
        scores[key] = max(float(score), scores.get(key, -math.inf))
    return sorted(scores.items(), key=lambda item: (-item[1], item[0]))[:limit]


def _cosine_similarity(left: Sequence[float], right: Sequence[float]) -> float | None:
    if len(left) != len(right) or not left:
        return None
    dot = sum(float(a) * float(b) for a, b in zip(left, right, strict=True))
    left_norm = math.sqrt(sum(float(value) ** 2 for value in left))
    right_norm = math.sqrt(sum(float(value) ** 2 for value in right))
    if not left_norm or not right_norm:
        return None
    return dot / (left_norm * right_norm)


def _as_float_vector(value: Any) -> list[float]:
    if value is None:
        return []
    if hasattr(value, "tolist"):
        value = value.tolist()
    if isinstance(value, str):
        value = value.strip().strip("[]")
        return [float(item) for item in value.split(",") if item.strip()]
    return [float(item) for item in value]


def _database_ids(values: Sequence[str]) -> list[UUID]:
    converted: list[UUID] = []
    for value in values:
        try:
            converted.append(UUID(str(value)))
        except ValueError:
            continue
    return converted


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _looks_like_repository(value: Any) -> bool:
    return all(
        callable(getattr(value, name, None))
        for name in ("lexical_node_hits", "exact_alias_hits", "vector_node_hits")
    )


def _model(module: Any, *names: str) -> Any:
    for name in names:
        if hasattr(module, name):
            return getattr(module, name)
    raise RuntimeError(f"app.models is missing required model {names!r}")


def _column(model: Any, *names: str) -> Any:
    column = _optional_column(model, *names)
    if column is None:
        raise RuntimeError(f"{model.__name__} is missing required column {names!r}")
    return column


def _optional_column(model: Any, *names: str) -> Any:
    for name in names:
        if hasattr(model, name):
            return getattr(model, name)
    return None


def _value(value: Any, *names: str, default: Any = None) -> Any:
    for name in names:
        if hasattr(value, name):
            candidate = getattr(value, name)
            if candidate is not None:
                return candidate
    return default
