from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app import models


class GraphValidationError(ValueError):
    pass


class NodeType(StrEnum):
    DOCUMENT = "Document"
    PERSON = "Person"
    ORGANIZATION = "Organization"
    CONCEPT = "Concept"
    RESEARCH_PROBLEM = "ResearchProblem"
    METHOD = "Method"
    MODEL = "Model"
    DATASET = "Dataset"
    TASK = "Task"
    METRIC = "Metric"
    EXPERIMENT = "Experiment"
    RESULT = "Result"
    CLAIM = "Claim"
    ARTIFACT = "Artifact"


class Predicate(StrEnum):
    AUTHORED_BY = "AUTHORED_BY"
    DISCUSSES = "DISCUSSES"
    PROPOSES = "PROPOSES"
    ADDRESSES = "ADDRESSES"
    USES = "USES"
    EVALUATED_ON = "EVALUATED_ON"
    MEASURES = "MEASURES"
    REPORTS = "REPORTS"
    ASSERTS = "ASSERTS"
    SUPPORTS = "SUPPORTS"
    CONTRADICTS = "CONTRADICTS"
    QUALIFIES = "QUALIFIES"
    EXTENDS = "EXTENDS"
    COMPARES_WITH = "COMPARES_WITH"
    PART_OF = "PART_OF"
    INSTANCE_OF = "INSTANCE_OF"
    RELATED_TO = "RELATED_TO"


@dataclass(frozen=True, slots=True)
class PublishNode:
    local_id: str
    node_type: str
    canonical_name: str
    description: str | None
    canonical_node_id: str | None
    aliases: tuple[str, ...] = ()
    evidence_local_id: str | None = None
    confidence: float | None = None
    resolution_method: str = "new"
    resolution_explanation: str | None = None
    extraction_run_id: str | None = None
    resolution_run_id: str | None = None


@dataclass(frozen=True, slots=True)
class PublishEvidence:
    local_id: str
    chunk_id: str
    start_offset: int
    end_offset: int
    quote: str
    page_number: int | None = None
    heading_path: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class PublishRelation:
    source_local_id: str
    target_local_id: str
    predicate: str
    raw_predicate: str | None
    evidence_local_id: str
    confidence: float | None = None
    extraction_run_id: str | None = None


@dataclass(frozen=True, slots=True)
class ValidatedGraphPatch:
    nodes: tuple[PublishNode, ...]
    evidence: tuple[PublishEvidence, ...]
    relations: tuple[PublishRelation, ...]


def normalize_predicate(value: str) -> tuple[Predicate, str | None]:
    normalized = re.sub(r"[^A-Z0-9]+", "_", value.strip().upper()).strip("_")
    aliases = {
        "SUPPORTED_BY": "SUPPORTS",
        "SUPPORT": "SUPPORTS",
        "OPPOSES": "CONTRADICTS",
        "CONTRADICT": "CONTRADICTS",
        "QUALIFY": "QUALIFIES",
        "EXTEND": "EXTENDS",
        "COMPARES": "COMPARES_WITH",
        "EVALUATES_ON": "EVALUATED_ON",
        "EVALUATES": "EVALUATED_ON",
        "PROPOSED_BY": "PROPOSES",
        "RELATED": "RELATED_TO",
    }
    normalized = aliases.get(normalized, normalized)
    try:
        return Predicate(normalized), None
    except ValueError:
        return Predicate.RELATED_TO, value


def validate_graph_patch(
    *,
    nodes: Iterable[PublishNode],
    evidence: Iterable[PublishEvidence],
    relations: Iterable[PublishRelation],
    chunk_lengths: dict[str, int],
    max_nodes: int = 20_000,
    max_relations: int = 40_000,
) -> ValidatedGraphPatch:
    node_items = tuple(nodes)
    evidence_items = tuple(evidence)
    relation_items = tuple(relations)
    if len(node_items) > max_nodes or len(relation_items) > max_relations:
        raise GraphValidationError("graph patch exceeds configured document caps")

    node_ids = [node.local_id for node in node_items]
    if len(node_ids) != len(set(node_ids)):
        raise GraphValidationError("graph patch has duplicate local node IDs")
    evidence_ids = [item.local_id for item in evidence_items]
    if len(evidence_ids) != len(set(evidence_ids)):
        raise GraphValidationError("graph patch has duplicate evidence IDs")
    node_id_set = set(node_ids)
    evidence_id_set = set(evidence_ids)

    for node in node_items:
        try:
            NodeType(node.node_type)
        except ValueError as exc:
            raise GraphValidationError(f"unsupported node type: {node.node_type}") from exc
        if not node.canonical_name.strip():
            raise GraphValidationError(f"node {node.local_id} has an empty name")
        if node.evidence_local_id not in evidence_id_set:
            raise GraphValidationError(f"node {node.local_id} has no valid evidence span")

    for item in evidence_items:
        chunk_length = chunk_lengths.get(item.chunk_id)
        if chunk_length is None:
            raise GraphValidationError(f"evidence {item.local_id} references an unknown chunk")
        if (
            item.start_offset < 0
            or item.end_offset <= item.start_offset
            or item.end_offset > chunk_length
        ):
            raise GraphValidationError(f"evidence {item.local_id} is outside its source chunk")
        if not item.quote.strip():
            raise GraphValidationError(f"evidence {item.local_id} has an empty quote")

    normalized_relations: list[PublishRelation] = []
    seen_assertions: set[tuple[str, str, str, str]] = set()
    for relation in relation_items:
        if relation.source_local_id not in node_id_set:
            raise GraphValidationError("relation source endpoint was not extracted")
        if relation.target_local_id not in node_id_set:
            raise GraphValidationError("relation target endpoint was not extracted")
        if relation.evidence_local_id not in evidence_id_set:
            raise GraphValidationError("relation has no valid evidence span")
        predicate, raw = normalize_predicate(relation.predicate)
        raw_predicate = relation.raw_predicate or raw
        key = (
            relation.source_local_id,
            relation.target_local_id,
            predicate.value,
            relation.evidence_local_id,
        )
        if key in seen_assertions:
            continue
        seen_assertions.add(key)
        normalized_relations.append(
            PublishRelation(
                source_local_id=relation.source_local_id,
                target_local_id=relation.target_local_id,
                predicate=predicate.value,
                raw_predicate=raw_predicate,
                evidence_local_id=relation.evidence_local_id,
                confidence=relation.confidence,
                extraction_run_id=relation.extraction_run_id,
            )
        )

    return ValidatedGraphPatch(
        nodes=node_items,
        evidence=evidence_items,
        relations=tuple(normalized_relations),
    )


async def publish_graph_patch(
    session: AsyncSession,
    *,
    extraction_run_id: object,
    document_version_id: object,
    patch: ValidatedGraphPatch,
) -> dict[str, int]:
    """Atomically publish a validated patch using the repository SQLAlchemy model.

    The caller owns the surrounding transaction. Validation occurs before any
    writes, and a single flush/commit boundary publishes the patch atomically.
    """

    return await _SqlAlchemyGraphPublisher(
        session=session,
        extraction_run_id=extraction_run_id,
        document_version_id=document_version_id,
    ).publish(patch)


class _SqlAlchemyGraphPublisher:
    def __init__(
        self,
        *,
        session: AsyncSession,
        extraction_run_id: object,
        document_version_id: object,
    ) -> None:
        self.session = session
        self.extraction_run_id = extraction_run_id
        self.document_version_id = document_version_id

    async def publish(self, patch: ValidatedGraphPatch) -> dict[str, int]:
        from sqlalchemy import select

        # Evidence is immutable and source-specific. It is materialized first so
        # both node and edge assertions can point to the exact same excerpt.
        evidence_by_local: dict[str, models.EvidenceSpan] = {}
        for evidence_item in patch.evidence:
            evidence = models.EvidenceSpan(
                document_version_id=self.document_version_id,
                chunk_id=UUID(evidence_item.chunk_id),
                page_number=evidence_item.page_number,
                heading_path=list(evidence_item.heading_path),
                char_start=evidence_item.start_offset,
                char_end=evidence_item.end_offset,
                quote=evidence_item.quote,
                locator={
                    "page": evidence_item.page_number,
                    "heading_path": list(evidence_item.heading_path),
                    "chunk_start": evidence_item.start_offset,
                    "chunk_end": evidence_item.end_offset,
                },
                content_hash=hashlib.sha256(evidence_item.quote.encode("utf-8")).hexdigest(),
            )
            self.session.add(evidence)
            await self.session.flush()
            evidence_by_local[evidence_item.local_id] = evidence

        nodes_by_local: dict[str, models.KnowledgeNode] = {}
        created_nodes = 0
        node_assertions_created = 0
        for node_item in patch.nodes:
            node_extraction_run_id = _run_id(
                node_item.extraction_run_id, fallback=self.extraction_run_id
            )
            node_resolution_run_id = _run_id(
                node_item.resolution_run_id, fallback=self.extraction_run_id
            )
            node: models.KnowledgeNode | None = None
            if node_item.canonical_node_id and not node_item.canonical_node_id.startswith("local:"):
                node = await self.session.get(
                    models.KnowledgeNode, UUID(node_item.canonical_node_id)
                )
            normalized_name = _normalize_alias(node_item.canonical_name)
            canonical_key = f"{node_item.node_type}:{normalized_name}"
            if node is None:
                node = await self.session.scalar(
                    select(models.KnowledgeNode).where(
                        models.KnowledgeNode.canonical_key == canonical_key
                    )
                )
            if node is None:
                node = models.KnowledgeNode(
                    node_type=node_item.node_type,
                    canonical_name=node_item.canonical_name,
                    normalized_name=normalized_name,
                    canonical_key=canonical_key,
                    description=node_item.description,
                    schema_version="graph-v1",
                    created_by_run_id=node_extraction_run_id,
                )
                self.session.add(node)
                await self.session.flush()
                created_nodes += 1
            nodes_by_local[node_item.local_id] = node
            for alias in {node_item.canonical_name, *node_item.aliases}:
                normalized_alias = _normalize_alias(alias)
                existing_alias = await self.session.scalar(
                    select(models.NodeAlias.id).where(
                        models.NodeAlias.knowledge_node_id == node.id,
                        models.NodeAlias.normalized_alias == normalized_alias,
                    )
                )
                if existing_alias is None:
                    self.session.add(
                        models.NodeAlias(
                            knowledge_node_id=node.id,
                            alias=alias,
                            normalized_alias=normalized_alias,
                            resolution_method=node_item.resolution_method,
                            resolution_run_id=node_resolution_run_id,
                            confidence=node_item.confidence or 1,
                        )
                    )

            evidence_local_id = node_item.evidence_local_id
            if evidence_local_id is None:
                raise GraphValidationError(f"node {node_item.local_id} has no evidence span")
            evidence = evidence_by_local[evidence_local_id]
            self.session.add(
                models.NodeMention(
                    document_version_id=self.document_version_id,
                    chunk_id=evidence.chunk_id,
                    evidence_span_id=evidence.id,
                    knowledge_node_id=node.id,
                    extraction_run_id=node_extraction_run_id,
                    surface_form=node_item.canonical_name,
                    normalized_surface=normalized_name,
                    proposed_type=node_item.node_type,
                    description=node_item.description,
                    extraction_confidence=node_item.confidence,
                    resolution_confidence=node_item.confidence,
                    resolution_status="resolved",
                    resolution_candidates=[],
                    resolution_explanation=node_item.resolution_explanation,
                    properties={},
                )
            )
            assertion_hash = _assertion_hash(
                "node", str(node.id), str(evidence.id), str(self.document_version_id)
            )
            existing_assertion = await self.session.scalar(
                select(models.Assertion.id).where(models.Assertion.assertion_hash == assertion_hash)
            )
            if existing_assertion is None:
                self.session.add(
                    models.Assertion(
                        kind=models.AssertionKind.NODE,
                        knowledge_node_id=node.id,
                        knowledge_edge_id=None,
                        document_version_id=self.document_version_id,
                        evidence_span_id=evidence.id,
                        extraction_run_id=node_extraction_run_id,
                        status=models.AssertionStatus.ACTIVE,
                        confidence=node_item.confidence,
                        qualifiers={},
                        assertion_hash=assertion_hash,
                    )
                )
                node_assertions_created += 1

        edges_created = 0
        edge_assertions_created = 0
        for relation_item in patch.relations:
            relation_extraction_run_id = _run_id(
                relation_item.extraction_run_id, fallback=self.extraction_run_id
            )
            source = nodes_by_local[relation_item.source_local_id]
            target = nodes_by_local[relation_item.target_local_id]
            raw_predicate = relation_item.raw_predicate or ""
            edge = await self.session.scalar(
                select(models.KnowledgeEdge).where(
                    models.KnowledgeEdge.source_node_id == source.id,
                    models.KnowledgeEdge.target_node_id == target.id,
                    models.KnowledgeEdge.predicate == relation_item.predicate,
                    models.KnowledgeEdge.raw_predicate == raw_predicate,
                    models.KnowledgeEdge.schema_version == "graph-v1",
                )
            )
            if edge is None:
                edge = models.KnowledgeEdge(
                    source_node_id=source.id,
                    target_node_id=target.id,
                    predicate=relation_item.predicate,
                    raw_predicate=raw_predicate,
                    qualifiers={},
                    schema_version="graph-v1",
                    created_by_run_id=relation_extraction_run_id,
                )
                self.session.add(edge)
                await self.session.flush()
                edges_created += 1
            evidence = evidence_by_local[relation_item.evidence_local_id]
            assertion_hash = _assertion_hash(
                "edge", str(edge.id), str(evidence.id), str(self.document_version_id)
            )
            existing_assertion = await self.session.scalar(
                select(models.Assertion.id).where(models.Assertion.assertion_hash == assertion_hash)
            )
            if existing_assertion is None:
                self.session.add(
                    models.Assertion(
                        kind=models.AssertionKind.EDGE,
                        knowledge_node_id=None,
                        knowledge_edge_id=edge.id,
                        document_version_id=self.document_version_id,
                        evidence_span_id=evidence.id,
                        extraction_run_id=relation_extraction_run_id,
                        confidence=relation_item.confidence,
                        status=models.AssertionStatus.ACTIVE,
                        qualifiers={},
                        assertion_hash=assertion_hash,
                    )
                )
                edge_assertions_created += 1
        await self.session.flush()
        return {
            "nodes_created": created_nodes,
            "edges_created": edges_created,
            "assertions_created": node_assertions_created + edge_assertions_created,
            "evidence_created": len(evidence_by_local),
        }


def _normalize_alias(value: str) -> str:
    return " ".join(re.sub(r"[\W_]+", " ", value.casefold()).split())


def _assertion_hash(*parts: str) -> str:
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()


def _run_id(value: str | None, *, fallback: object) -> object:
    return UUID(value) if value is not None else fallback
