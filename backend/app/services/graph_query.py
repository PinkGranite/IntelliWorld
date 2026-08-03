"""Bounded graph traversal and provenance projection.

Traversal is intentionally bounded in application code. This keeps cycle,
node and edge limits explicit and makes the same behavior available in
PostgreSQL production and lightweight test databases.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any, Protocol
from uuid import UUID


@dataclass(frozen=True, slots=True)
class GraphNode:
    id: str
    node_type: str
    name: str
    description: str | None = None


@dataclass(frozen=True, slots=True)
class GraphEdge:
    id: str
    source_node_id: str
    target_node_id: str
    predicate: str
    raw_predicate: str | None = None


@dataclass(frozen=True, slots=True)
class EvidenceAssertion:
    id: str
    edge_id: str | None
    node_id: str | None
    evidence_span_id: str
    document_version_id: str
    document_id: str | None
    document_title: str | None
    excerpt: str
    page_number: int | None = None
    heading_path: list[str] | None = None
    source_url: str | None = None
    is_active: bool = True

    @property
    def has_evidence(self) -> bool:
        return bool(self.evidence_span_id and self.excerpt.strip())


@dataclass(frozen=True, slots=True)
class GraphPath:
    id: str
    node_ids: tuple[str, ...]
    edge_ids: tuple[str, ...]
    hop_provenance: tuple[GraphHopProvenance, ...] = ()
    cross_material: bool = False


@dataclass(frozen=True, slots=True)
class GraphHopProvenance:
    edge_id: str
    supporting_documents: tuple[str, ...]


@dataclass(slots=True)
class GraphNeighborhood:
    seed_node_ids: list[str]
    nodes: list[GraphNode] = field(default_factory=list)
    edges: list[GraphEdge] = field(default_factory=list)
    assertions: list[EvidenceAssertion] = field(default_factory=list)
    paths: list[GraphPath] = field(default_factory=list)
    truncated: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "seed_node_ids": self.seed_node_ids,
            "nodes": [asdict(item) for item in self.nodes],
            "edges": [asdict(item) for item in self.edges],
            "assertions": [
                {**asdict(item), "has_evidence": item.has_evidence} for item in self.assertions
            ],
            "paths": [
                {
                    "id": item.id,
                    "node_ids": list(item.node_ids),
                    "edge_ids": list(item.edge_ids),
                    "hop_provenance": [
                        {
                            "edge_id": hop.edge_id,
                            "supporting_documents": list(hop.supporting_documents),
                        }
                        for hop in item.hop_provenance
                    ],
                    "cross_material": item.cross_material,
                }
                for item in self.paths
            ],
            "truncated": self.truncated,
        }


class GraphRepository(Protocol):
    async def get_nodes(self, node_ids: Sequence[str]) -> list[GraphNode]: ...

    async def edges_touching(
        self,
        node_ids: Sequence[str],
        *,
        limit: int,
        document_version_ids: Sequence[str] | None = None,
    ) -> list[GraphEdge]: ...

    async def assertions_for_edges(
        self,
        edge_ids: Sequence[str],
        *,
        document_version_ids: Sequence[str] | None = None,
    ) -> list[EvidenceAssertion]: ...

    async def assertions_for_nodes(
        self,
        node_ids: Sequence[str],
        *,
        document_version_ids: Sequence[str] | None = None,
    ) -> list[EvidenceAssertion]: ...


class GraphQueryService:
    """Return cycle-safe graph neighborhoods with their active provenance."""

    def __init__(self, repository_or_session: GraphRepository | Any):
        if _looks_like_repository(repository_or_session):
            self.repository: GraphRepository = repository_or_session
        else:
            self.repository = SQLAlchemyGraphRepository(repository_or_session)

    async def neighborhood(
        self,
        node_ids: str | Iterable[str],
        *,
        max_hops: int = 2,
        max_nodes: int = 80,
        max_edges: int = 160,
        max_assertions: int = 240,
        document_version_ids: Sequence[str] | None = None,
    ) -> GraphNeighborhood:
        if not 0 <= max_hops <= 3:
            raise ValueError("max_hops must be between 0 and 3")
        if max_nodes < 1 or max_nodes > 500:
            raise ValueError("max_nodes must be between 1 and 500")
        if max_edges < 0 or max_edges > 1_000:
            raise ValueError("max_edges must be between 0 and 1000")
        if max_assertions < 1 or max_assertions > 2_000:
            raise ValueError("max_assertions must be between 1 and 2000")

        if isinstance(node_ids, str):
            seeds = [node_ids]
        else:
            seeds = _unique(node_ids)
        seeds = seeds[:max_nodes]
        if not seeds:
            return GraphNeighborhood(seed_node_ids=[])

        discovered = set(seeds)
        frontier = list(seeds)
        selected_edges: dict[str, GraphEdge] = {}
        depth_by_node = {node_id: 0 for node_id in seeds}
        predecessor: dict[str, tuple[str, str]] = {}
        truncated = False

        for depth in range(max_hops):
            if not frontier or len(selected_edges) >= max_edges:
                break
            edge_arguments: dict[str, Any] = {
                "limit": max_edges - len(selected_edges) + 1
            }
            if document_version_ids is not None:
                edge_arguments["document_version_ids"] = document_version_ids
            candidate_edges = await self.repository.edges_touching(frontier, **edge_arguments)
            next_frontier: list[str] = []
            for edge in sorted(candidate_edges, key=lambda item: item.id):
                if len(selected_edges) >= max_edges:
                    truncated = True
                    break
                selected_edges.setdefault(edge.id, edge)
                for current, neighbor in (
                    (edge.source_node_id, edge.target_node_id),
                    (edge.target_node_id, edge.source_node_id),
                ):
                    if current not in discovered or neighbor in discovered:
                        continue
                    if len(discovered) >= max_nodes:
                        truncated = True
                        continue
                    discovered.add(neighbor)
                    depth_by_node[neighbor] = depth + 1
                    predecessor[neighbor] = (current, edge.id)
                    next_frontier.append(neighbor)
            frontier = _unique(next_frontier)

        nodes = await self.repository.get_nodes(sorted(discovered))
        edges = list(selected_edges.values())
        if edges:
            if document_version_ids is None:
                edge_assertions = await self.repository.assertions_for_edges(
                    [edge.id for edge in edges]
                )
            else:
                edge_assertions = await self.repository.assertions_for_edges(
                    [edge.id for edge in edges],
                    document_version_ids=document_version_ids,
                )
        else:
            edge_assertions = []
        node_assertions_method = getattr(self.repository, "assertions_for_nodes", None)
        if callable(node_assertions_method):
            if document_version_ids is None:
                node_assertions = await node_assertions_method(list(discovered))
            else:
                node_assertions = await node_assertions_method(
                    list(discovered), document_version_ids=document_version_ids
                )
        else:
            node_assertions = []
        all_assertions = [
            assertion
            for assertion in [*edge_assertions, *node_assertions]
            if assertion.is_active and assertion.has_evidence
        ]
        assertions = _source_diverse_assertions(all_assertions, limit=max_assertions)
        if len(assertions) < len(all_assertions):
            truncated = True

        paths_by_id: dict[str, GraphPath] = {}
        edge_support = _edge_support(edge_assertions)
        for node_id in sorted(discovered, key=lambda value: (depth_by_node[value], value)):
            node_path, edge_path = _trace_path(node_id, predecessor)
            path = GraphPath(
                id=_path_id(edge_path, node_path),
                node_ids=tuple(node_path),
                edge_ids=tuple(edge_path),
                hop_provenance=_hop_provenance(edge_path, edge_support),
                cross_material=_is_cross_material(edge_path, edge_support),
            )
            paths_by_id[path.id] = path
        # Every retrieved edge gets a directly citeable path, including cycle
        # and cross edges that are not part of the BFS predecessor tree.
        for edge in edges:
            path = GraphPath(
                id=_path_id([edge.id], [edge.source_node_id, edge.target_node_id]),
                node_ids=(edge.source_node_id, edge.target_node_id),
                edge_ids=(edge.id,),
                hop_provenance=_hop_provenance([edge.id], edge_support),
                cross_material=_is_cross_material([edge.id], edge_support),
            )
            paths_by_id[path.id] = path

        return GraphNeighborhood(
            seed_node_ids=seeds,
            nodes=nodes,
            edges=edges,
            assertions=assertions,
            paths=list(paths_by_id.values()),
            truncated=truncated,
        )


class SQLAlchemyGraphRepository:
    """SQLAlchemy adapter isolated from traversal policy.

    Model imports are delayed so pure graph and citation tests do not require a
    configured database. The adapter uses the canonical model names defined by
    ``app.models``.
    """

    def __init__(self, session: Any):
        self.session = session

    async def get_nodes(self, node_ids: Sequence[str]) -> list[GraphNode]:
        if not node_ids:
            return []
        from sqlalchemy import select

        from app import models

        model = models.KnowledgeNode
        id_column = _column(model, "id")
        result = await self.session.execute(
            select(model).where(id_column.in_(_database_ids(node_ids)))
        )
        return [
            GraphNode(
                id=str(_value(row, "id")),
                node_type=_enum_string(_value(row, "node_type", "type", default="Concept")),
                name=str(
                    _value(
                        row,
                        "canonical_name",
                        "name",
                        "label",
                        default=_value(row, "id"),
                    )
                ),
                description=_value(row, "description"),
            )
            for row in result.scalars().all()
            if _is_active(row)
        ]

    async def edges_touching(
        self,
        node_ids: Sequence[str],
        *,
        limit: int,
        document_version_ids: Sequence[str] | None = None,
    ) -> list[GraphEdge]:
        if not node_ids or limit <= 0:
            return []
        from sqlalchemy import or_, select

        from app import models

        model = models.KnowledgeEdge
        source = _column(model, "source_node_id", "source_id")
        target = _column(model, "target_node_id", "target_id")
        database_ids = _database_ids(node_ids)
        statement = select(model).where(or_(source.in_(database_ids), target.in_(database_ids)))
        active_column = _optional_column(model, "is_active", "active")
        if active_column is not None:
            statement = statement.where(active_column.is_(True))
        if document_version_ids is not None:
            assertion_model = models.Assertion
            statement = (
                statement.join(
                    assertion_model,
                    _column(assertion_model, "knowledge_edge_id", "edge_id")
                    == _column(model, "id"),
                )
                .where(
                    _column(assertion_model, "document_version_id").in_(
                        _database_ids(document_version_ids)
                    ),
                    _column(assertion_model, "status") == models.AssertionStatus.ACTIVE,
                )
                .distinct()
            )
        result = await self.session.execute(statement.limit(limit))
        return [
            GraphEdge(
                id=str(_value(row, "id")),
                source_node_id=str(_value(row, "source_node_id", "source_id")),
                target_node_id=str(_value(row, "target_node_id", "target_id")),
                predicate=_enum_string(_value(row, "predicate", "edge_type")),
                raw_predicate=_value(row, "raw_predicate"),
            )
            for row in result.scalars().all()
        ]

    async def assertions_for_edges(
        self,
        edge_ids: Sequence[str],
        *,
        document_version_ids: Sequence[str] | None = None,
    ) -> list[EvidenceAssertion]:
        if not edge_ids:
            return []
        from app import models

        assertion_model = models.Assertion
        edge_column = _column(assertion_model, "knowledge_edge_id", "edge_id")
        return await self._assertions(
            edge_column.in_(_database_ids(edge_ids)),
            document_version_ids=document_version_ids,
        )

    async def assertions_for_nodes(
        self,
        node_ids: Sequence[str],
        *,
        document_version_ids: Sequence[str] | None = None,
    ) -> list[EvidenceAssertion]:
        if not node_ids:
            return []
        from app import models

        assertion_model = models.Assertion
        node_column = _column(assertion_model, "knowledge_node_id", "node_id")
        return await self._assertions(
            node_column.in_(_database_ids(node_ids)),
            document_version_ids=document_version_ids,
        )

    async def _assertions(
        self,
        target_clause: Any,
        *,
        document_version_ids: Sequence[str] | None = None,
    ) -> list[EvidenceAssertion]:
        from sqlalchemy import select

        from app import models

        assertion_model = models.Assertion
        evidence_model = models.EvidenceSpan
        version_model = models.DocumentVersion
        document_model = models.Document
        evidence_fk = _column(assertion_model, "evidence_span_id")
        statement = (
            select(
                assertion_model,
                evidence_model,
                version_model,
                document_model,
            )
            .join(evidence_model, _column(evidence_model, "id") == evidence_fk)
            .join(
                version_model,
                _column(version_model, "id") == _column(evidence_model, "document_version_id"),
            )
            .join(
                document_model,
                _column(document_model, "id") == _column(version_model, "document_id"),
            )
            .where(target_clause)
            .where(
                _column(version_model, "is_active").is_(True),
                _column(document_model, "status") == models.DocumentStatus.READY,
                _column(document_model, "active_version_id")
                == _column(version_model, "id"),
            )
        )
        status_column = _optional_column(assertion_model, "status")
        if status_column is not None and hasattr(models, "AssertionStatus"):
            statement = statement.where(status_column == models.AssertionStatus.ACTIVE)
        else:
            active_column = _optional_column(assertion_model, "is_active", "active")
            if active_column is not None:
                statement = statement.where(active_column.is_(True))
        if document_version_ids is not None:
            statement = statement.where(
                _column(assertion_model, "document_version_id").in_(
                    _database_ids(document_version_ids)
                )
            )
        result = await self.session.execute(statement)

        values: list[EvidenceAssertion] = []
        for assertion, evidence, version, document in result.all():
            locator = _value(evidence, "locator", default={}) or {}
            values.append(
                EvidenceAssertion(
                    id=str(_value(assertion, "id")),
                    edge_id=_optional_str(_value(assertion, "knowledge_edge_id", "edge_id")),
                    node_id=_optional_str(_value(assertion, "knowledge_node_id", "node_id")),
                    evidence_span_id=str(_value(evidence, "id")),
                    document_version_id=str(_value(version, "id")),
                    document_id=_optional_str(_value(document, "id")),
                    document_title=_value(document, "title"),
                    excerpt=str(_value(evidence, "quote", "excerpt", "text", default="")),
                    page_number=_value(evidence, "page_number", "page"),
                    heading_path=_heading_path(_value(evidence, "heading_path", "heading")),
                    source_url=_value(document, "source_uri") or locator.get("url"),
                    is_active=_assertion_is_active(assertion),
                )
            )
        return values


def _trace_path(
    node_id: str, predecessor: dict[str, tuple[str, str]]
) -> tuple[list[str], list[str]]:
    nodes: deque[str] = deque([node_id])
    edges: deque[str] = deque()
    cursor = node_id
    while cursor in predecessor:
        parent, edge_id = predecessor[cursor]
        nodes.appendleft(parent)
        edges.appendleft(edge_id)
        cursor = parent
    return list(nodes), list(edges)


def _path_id(edge_ids: Sequence[str], node_ids: Sequence[str]) -> str:
    body = ":".join(edge_ids) if edge_ids else f"node:{node_ids[0]}"
    return f"path:{body}"


def _edge_support(
    assertions: Sequence[EvidenceAssertion],
) -> dict[str, set[str]]:
    support: dict[str, set[str]] = {}
    for assertion in assertions:
        if assertion.edge_id and assertion.document_id:
            support.setdefault(assertion.edge_id, set()).add(assertion.document_id)
    return support


def _hop_provenance(
    edge_ids: Sequence[str], support: dict[str, set[str]]
) -> tuple[GraphHopProvenance, ...]:
    return tuple(
        GraphHopProvenance(
            edge_id=edge_id,
            supporting_documents=tuple(sorted(support.get(edge_id, ()))),
        )
        for edge_id in edge_ids
    )


def _is_cross_material(
    edge_ids: Sequence[str], support: dict[str, set[str]]
) -> bool:
    if len(edge_ids) < 2:
        return False
    hop_sources = [support.get(edge_id, set()) for edge_id in edge_ids]
    if any(not sources for sources in hop_sources):
        return False
    return not set.intersection(*hop_sources) and len(set.union(*hop_sources)) > 1


def _looks_like_repository(value: Any) -> bool:
    return all(
        callable(getattr(value, name, None))
        for name in ("get_nodes", "edges_touching", "assertions_for_edges")
    )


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


def _is_active(value: Any) -> bool:
    marker = _value(value, "is_active", "active", default=True)
    return bool(marker)


def _assertion_is_active(value: Any) -> bool:
    status = _value(value, "status")
    if status is not None:
        return _enum_string(status).casefold() == "active"
    return _is_active(value)


def _enum_string(value: Any) -> str:
    return str(getattr(value, "value", value))


def _heading_path(value: Any) -> list[str] | None:
    if value is None:
        return None
    if isinstance(value, list):
        return [str(item) for item in value]
    return [str(value)]


def _optional_str(value: Any) -> str | None:
    return None if value is None else str(value)


def _unique(values: Iterable[Any]) -> list[str]:
    return list(dict.fromkeys(str(value) for value in values if value is not None))


def _database_ids(values: Sequence[str]) -> list[UUID]:
    converted: list[UUID] = []
    for value in values:
        try:
            converted.append(UUID(str(value)))
        except ValueError:
            continue
    return converted


def _source_diverse_assertions(
    assertions: Sequence[EvidenceAssertion], *, limit: int
) -> list[EvidenceAssertion]:
    """Round-robin sources so one prolific document cannot consume context."""

    by_document: dict[str, deque[EvidenceAssertion]] = {}
    for assertion in sorted(assertions, key=lambda item: item.id):
        source_key = assertion.document_id or assertion.document_version_id
        by_document.setdefault(source_key, deque()).append(assertion)

    selected: list[EvidenceAssertion] = []
    source_keys = deque(sorted(by_document))
    while source_keys and len(selected) < limit:
        source_key = source_keys.popleft()
        queue = by_document[source_key]
        selected.append(queue.popleft())
        if queue:
            source_keys.append(source_key)
    return selected
