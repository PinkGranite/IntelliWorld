"""Graph-grounded question answering with persisted provenance."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any, Literal, Protocol
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field

from .citation_audit import AuditIssue, CitationAuditor
from .material_scope import (
    MaterialScope,
    MaterialScopeResolver,
    SQLAlchemyMaterialScopeResolver,
)
from .query_planning import QueryPlan, QueryPlanningService
from .retrieval import RetrievalPackage, RetrievalService

MODEL_PRIOR_LABEL = "Model background — not verified by this knowledge base"


class KnowledgeBaseSegmentDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1)
    origin: Literal["knowledge_base"] = "knowledge_base"
    assertion_ids: list[str] = Field(min_length=1)
    graph_path_ids: list[str] = Field(min_length=1)


class ModelPriorSegmentDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1)
    origin: Literal["model_prior"] = "model_prior"
    label: str = MODEL_PRIOR_LABEL


class AnswerDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    knowledge_base_answer: list[KnowledgeBaseSegmentDraft] = Field(default_factory=list)
    coverage_note: str = ""
    model_prior_supplement: list[ModelPriorSegmentDraft] = Field(default_factory=list)


@dataclass(slots=True)
class QAResult:
    turn_id: str
    session_id: str
    knowledge_base_answer: list[dict[str, Any]]
    conflicts: list[dict[str, Any]]
    coverage_note: str
    model_prior_supplement: list[dict[str, Any]]
    retrieved_subgraph: dict[str, Any]
    audit: dict[str, Any]
    material_scope: list[dict[str, Any]]
    cross_material_synthesis: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class QARepository(Protocol):
    async def save_turn(
        self,
        *,
        session_id: str | None,
        question: str,
        include_model_prior: bool,
        retrieval: Mapping[str, Any],
        answer: Mapping[str, Any],
        audit: Mapping[str, Any],
        material_scope: list[dict[str, Any]] | None = None,
    ) -> tuple[str, str]: ...


class QAService:
    """Orchestrate retrieval, typed generation, citation audit, and storage."""

    def __init__(
        self,
        session_or_repository: Any,
        provider_registry: Any,
        *,
        retrieval_service: RetrievalService | None = None,
        citation_auditor: CitationAuditor | None = None,
        query_planner: QueryPlanningService | None = None,
        material_scope_resolver: MaterialScopeResolver | None = None,
    ):
        if callable(getattr(session_or_repository, "save_turn", None)):
            self.repository: QARepository = session_or_repository
            if retrieval_service is None:
                raise ValueError("retrieval_service is required with a standalone QA repository")
            self.retrieval = retrieval_service
            self.query_planner = query_planner
            self.material_scope_resolver = material_scope_resolver
        else:
            self.repository = SQLAlchemyQARepository(session_or_repository)
            self.retrieval = retrieval_service or RetrievalService(
                session_or_repository, provider_registry=provider_registry
            )
            self.query_planner = query_planner or QueryPlanningService(
                session_or_repository
            )
            self.material_scope_resolver = (
                material_scope_resolver
                or SQLAlchemyMaterialScopeResolver(session_or_repository)
            )
        self.provider_registry = provider_registry
        self.citation_auditor = citation_auditor or CitationAuditor()

    async def ask(
        self,
        question: str,
        *,
        include_model_prior: bool = True,
        session_id: str | UUID | None = None,
        document_ids: list[UUID] | None = None,
    ) -> dict[str, Any]:
        question = question.strip()
        if not question:
            raise ValueError("question must not be empty")

        session_value = str(session_id) if session_id is not None else None
        material_scope: MaterialScope | None = None
        if document_ids:
            if self.material_scope_resolver is None:
                raise ValueError("Material-scoped QA is unavailable for this repository.")
            material_scope = await self.material_scope_resolver.resolve(document_ids)
        plan = (
            await self.query_planner.plan(question, session_id=session_value)
            if self.query_planner is not None
            else QueryPlan(
                raw_question=question,
                resolved_query_text=question,
                referenced_prior_turn_ids=[],
                memory_signal_ids_used=[],
                ranking_hints=[],
                reasoning_notes=[],
            )
        )
        if material_scope is None:
            retrieval = await self.retrieval.retrieve(plan.resolved_query_text)
        else:
            retrieval = await self.retrieval.retrieve(
                plan.resolved_query_text,
                material_scope=material_scope,
            )
        context = retrieval.to_context_dict()
        context["material_scope"] = (
            material_scope.to_list() if material_scope is not None else []
        )
        context["query_planning"] = plan.audit_payload()
        citation_options = _citation_options(retrieval)
        context["citation_options"] = citation_options
        draft = await self._generate_answer(
            question=question,
            retrieval=retrieval,
            context=context,
            include_model_prior=include_model_prior,
        )

        kb_segments = [item.model_dump(mode="json") for item in draft.knowledge_base_answer]
        prior_segments = (
            [item.model_dump(mode="json") for item in draft.model_prior_supplement]
            if include_model_prior
            else []
        )
        generation_audit = self.citation_auditor.audit(
            knowledge_base_segments=kb_segments,
            model_prior_segments=prior_segments,
            retrieved_assertions=retrieval.active_assertions,
            retrieved_graph_path_ids=retrieval.graph_path_ids,
            retrieved_graph_paths=retrieval.subgraph.paths,
        )
        accepted_knowledge_base = generation_audit.accepted_knowledge_base
        accepted_model_prior = generation_audit.accepted_model_prior
        final_issues = generation_audit.issues
        fallback_used = False
        generation_issues: list[AuditIssue] = []
        fallback_rejected_count = 0
        if (
            not accepted_knowledge_base
            and retrieval.has_grounded_evidence
            and citation_options
        ):
            fallback_audit = self.citation_auditor.audit(
                knowledge_base_segments=_fallback_grounded_segments(
                    question,
                    citation_options,
                ),
                model_prior_segments=[],
                retrieved_assertions=retrieval.active_assertions,
                retrieved_graph_path_ids=retrieval.graph_path_ids,
                retrieved_graph_paths=retrieval.subgraph.paths,
            )
            accepted_knowledge_base = fallback_audit.accepted_knowledge_base
            final_issues = fallback_audit.issues
            fallback_rejected_count = len(fallback_audit.rejected)
            fallback_used = bool(accepted_knowledge_base)
            generation_issues = generation_audit.issues
        coverage_note = _coverage_note(
            model_note=(
                draft.coverage_note
                + (
                    " A deterministic evidence fallback was used because the "
                    "generated citations did not pass validation."
                    if fallback_used
                    else ""
                )
            ),
            retrieval=retrieval,
            rejected_count=len(generation_audit.rejected),
        )
        audit_payload = {
            "passed": not final_issues,
            "issues": [_issue_dict(issue) for issue in final_issues],
            "rejected_segment_count": (
                len(generation_audit.rejected) + fallback_rejected_count
            ),
            "fallback_used": fallback_used,
            "generation_issues": [
                _issue_dict(issue) for issue in generation_issues
            ],
            "query_planning": plan.audit_payload(),
            "cross_material_synthesis": retrieval.cross_material_synthesis,
        }
        answer_payload = {
            "knowledge_base_answer": accepted_knowledge_base,
            "conflicts": retrieval.conflicts,
            "coverage_note": coverage_note,
            "model_prior_supplement": accepted_model_prior,
            "retrieved_subgraph": retrieval.subgraph.to_dict(),
            "audit": audit_payload,
            "material_scope": (
                material_scope.to_list() if material_scope is not None else []
            ),
            "cross_material_synthesis": retrieval.cross_material_synthesis,
        }
        if material_scope is None:
            saved_turn_id, saved_session_id = await self.repository.save_turn(
                session_id=session_value,
                question=question,
                include_model_prior=include_model_prior,
                retrieval=context,
                answer=answer_payload,
                audit=audit_payload,
            )
        else:
            saved_turn_id, saved_session_id = await self.repository.save_turn(
                session_id=session_value,
                question=question,
                include_model_prior=include_model_prior,
                retrieval=context,
                answer=answer_payload,
                audit=audit_payload,
                material_scope=material_scope.to_list(),
            )
        return QAResult(
            turn_id=saved_turn_id,
            session_id=saved_session_id,
            knowledge_base_answer=accepted_knowledge_base,
            conflicts=retrieval.conflicts,
            coverage_note=coverage_note,
            model_prior_supplement=accepted_model_prior,
            retrieved_subgraph=retrieval.subgraph.to_dict(),
            audit=audit_payload,
            material_scope=(
                material_scope.to_list() if material_scope is not None else []
            ),
            cross_material_synthesis=retrieval.cross_material_synthesis,
        ).to_dict()

    async def _generate_answer(
        self,
        *,
        question: str,
        retrieval: RetrievalPackage,
        context: Mapping[str, Any],
        include_model_prior: bool,
    ) -> AnswerDraft:
        if not retrieval.has_grounded_evidence and not include_model_prior:
            return AnswerDraft(
                coverage_note=(
                    "The current knowledge base does not contain enough active, "
                    "traceable evidence to answer this question."
                )
            )

        generator = self.provider_registry.generation("answer")
        generation = await generator.generate_structured(
            _answer_system_prompt(include_model_prior=include_model_prior),
            json.dumps(
                {"question": question, "retrieval_context": context},
                ensure_ascii=False,
                separators=(",", ":"),
            ),
            AnswerDraft,
        )
        return AnswerDraft.model_validate(generation.data)


class SQLAlchemyQARepository:
    """Persist QA audit records and one citation row per accepted assertion."""

    def __init__(self, session: Any):
        self.session = session

    async def save_turn(
        self,
        *,
        session_id: str | None,
        question: str,
        include_model_prior: bool,
        retrieval: Mapping[str, Any],
        answer: Mapping[str, Any],
        audit: Mapping[str, Any],
        material_scope: list[dict[str, Any]] | None = None,
    ) -> tuple[str, str]:
        from sqlalchemy import select

        from app import models

        session_model = models.QASession
        turn_model = models.QATurn
        citation_model = models.AnswerCitation

        qa_session = None
        if session_id:
            try:
                parsed_session_id: Any = UUID(session_id)
            except ValueError:
                parsed_session_id = session_id
            result = await self.session.execute(
                select(session_model).where(_column(session_model, "id") == parsed_session_id)
            )
            qa_session = result.scalar_one_or_none()
        if qa_session is None:
            qa_session = _construct(
                session_model,
                id=uuid4(),
                title=question[:120],
            )
            self.session.add(qa_session)
            await self.session.flush()

        qa_session_id = _value(qa_session, "id")
        turn = _construct(
            turn_model,
            id=uuid4(),
            qa_session_id=qa_session_id,
            session_id=qa_session_id,
            question=question,
            include_model_prior=include_model_prior,
            retrieval_payload=dict(retrieval),
            answer_payload=dict(answer),
            audit_payload=dict(audit),
            material_scope=list(material_scope or ()),
            knowledge_base_answer=list(answer.get("knowledge_base_answer", ())),
            conflicts=list(answer.get("conflicts", ())),
            coverage_note=answer.get("coverage_note"),
            model_prior_supplement=list(answer.get("model_prior_supplement", ())),
            retrieved_subgraph=dict(answer.get("retrieved_subgraph", {})),
            retrieved_assertion_ids=sorted(
                {
                    str(assertion_id)
                    for segment in answer.get("knowledge_base_answer", ())
                    for assertion_id in segment.get("assertion_ids", ())
                }
            ),
            status=models.QATurnStatus.SUCCEEDED,
            created_at=datetime.now(UTC),
            completed_at=datetime.now(UTC),
        )
        self.session.add(turn)
        await self.session.flush()

        turn_id = _value(turn, "id")
        assertion_context = {
            str(item["id"]): item
            for item in retrieval.get("graph", {}).get("assertions", ())
            if item.get("id")
        }
        for segment_index, segment in enumerate(answer.get("knowledge_base_answer", ())):
            path_ids = list(segment.get("graph_path_ids", ()))
            for assertion_id in segment.get("assertion_ids", ()):
                evidence = assertion_context.get(str(assertion_id), {})
                citation = _construct(
                    citation_model,
                    id=uuid4(),
                    qa_turn_id=turn_id,
                    turn_id=turn_id,
                    answer_segment_index=segment_index,
                    segment_index=segment_index,
                    assertion_id=_uuid_or_string(assertion_id),
                    evidence_span_id=_uuid_or_string(evidence.get("evidence_span_id")),
                    graph_path_ids=path_ids,
                    quote_snapshot=evidence.get("excerpt", ""),
                )
                self.session.add(citation)
        await _persist_search_projection(self.session, turn, answer)
        from .research_memory import ResearchMemoryService

        await ResearchMemoryService(self.session).refresh(commit=False)
        await self.session.commit()
        return str(turn_id), str(qa_session_id)


async def _persist_search_projection(
    session: Any,
    turn: Any,
    answer: Mapping[str, Any],
) -> None:
    """Create a portable, weighted search projection for a persisted turn."""

    from app import models

    answer_text = "\n".join(
        str(segment.get("text", ""))
        for segment in answer.get("knowledge_base_answer", ())
        if segment.get("text")
    )
    conflict_text = "\n".join(
        str(conflict.get("statement", ""))
        for conflict in answer.get("conflicts", ())
        if conflict.get("statement")
    )
    normalized_text = " ".join(
        _search_terms(
            " ".join(
                [
                    str(_value(turn, "question") or ""),
                    answer_text,
                    conflict_text,
                ]
            )
        )
    )
    session.add(
        models.QATurnSearchDocument(
            turn_id=_value(turn, "id"),
            question_text=str(_value(turn, "question") or ""),
            answer_text=answer_text,
            conflict_text=conflict_text,
            normalized_text=normalized_text,
        )
    )
    weighted_fields = (
        ("question", str(_value(turn, "question") or ""), 3.0),
        ("answer", answer_text, 1.5),
        ("conflict", conflict_text, 2.0),
    )
    for field, text, weight in weighted_fields:
        for term in sorted(set(_search_terms(text))):
            session.add(
                models.QATurnSearchTerm(
                    turn_id=_value(turn, "id"),
                    term=term,
                    field=field,
                    weight=weight,
                )
            )


async def backfill_search_projection(session: Any) -> int:
    """Idempotently project legacy QA turns into the portable search tables."""

    from sqlalchemy import select

    from app import models

    turns = list(
        (
            await session.scalars(
                select(models.QATurn)
                .outerjoin(
                    models.QATurnSearchDocument,
                    models.QATurnSearchDocument.turn_id == models.QATurn.id,
                )
                .where(models.QATurnSearchDocument.turn_id.is_(None))
                .order_by(models.QATurn.created_at, models.QATurn.id)
            )
        ).all()
    )
    for turn in turns:
        await _persist_search_projection(
            session,
            turn,
            turn.answer_payload
            or {
                "knowledge_base_answer": turn.knowledge_base_answer,
                "conflicts": turn.conflicts,
            },
        )
    if turns:
        await session.commit()
    return len(turns)


def _search_terms(text: str) -> list[str]:
    return [
        token[:160]
        for token in re.findall(
            r"[a-zA-Z][a-zA-Z0-9_-]{1,}|[\u4e00-\u9fff]{2,12}",
            text.casefold(),
        )
    ]


def _answer_system_prompt(*, include_model_prior: bool) -> str:
    prior_instruction = (
        "You may add pretrained background only in model_prior_supplement. "
        f'Every such item must use origin="model_prior" and label="{MODEL_PRIOR_LABEL}".'
        if include_model_prior
        else "Do not produce model_prior_supplement content."
    )
    return f"""You answer research questions from a frozen graph retrieval package.

Trust rules:
- Knowledge-base statements may use only assertion IDs and graph path IDs that
  occur verbatim in the supplied retrieval_context.
- Use retrieval_context.citation_options as the citation allowlist. Copy an
  assertion_id and one of the graph_path_ids from the same option. Do not use
  node IDs, edge IDs, evidence-span IDs, or IDs from different options.
- Every knowledge_base_answer item must cite at least one assertion and path.
- Describe sources as claims made by their authors; do not convert source
  conclusions into objective truth.
- Surface SUPPORTS, CONTRADICTS, and QUALIFIES relations without collapsing
  disagreement.
- If evidence is incomplete, say so clearly in coverage_note.
- Never invent an identifier, quotation, page, source, node, or relationship.
- Do not put citation markers in prose; citations are structured fields.
- Answer in the language of the user's question.
- {prior_instruction}
"""


def _citation_options(retrieval: RetrievalPackage) -> list[dict[str, Any]]:
    seed_ids = set(retrieval.subgraph.seed_node_ids)
    conflict_assertion_ids = {
        str(assertion_id)
        for conflict in retrieval.conflicts
        for assertion_id in conflict.get("assertion_ids", ())
    }
    edge_by_id = {edge.id: edge for edge in retrieval.subgraph.edges}

    def priority(assertion: Any) -> tuple[int, int, str]:
        edge = edge_by_id.get(assertion.edge_id or "")
        touches_seed = bool(
            assertion.node_id in seed_ids
            or (
                edge is not None
                and (
                    edge.source_node_id in seed_ids
                    or edge.target_node_id in seed_ids
                )
            )
        )
        return (
            0 if assertion.id in conflict_assertion_ids else 1,
            0 if touches_seed else 1,
            assertion.id,
        )

    options: list[dict[str, Any]] = []
    for assertion in sorted(retrieval.active_assertions.values(), key=priority):
        path_ids = [
            path.id
            for path in retrieval.subgraph.paths
            if (
                assertion.edge_id is not None
                and assertion.edge_id in path.edge_ids
            )
            or (
                assertion.node_id is not None
                and assertion.node_id in path.node_ids
            )
        ]
        if not path_ids:
            continue
        options.append(
            {
                "assertion_id": assertion.id,
                "graph_path_ids": path_ids[:3],
                "excerpt": assertion.excerpt,
                "document_title": assertion.document_title,
                "page_number": assertion.page_number,
            }
        )
        if len(options) >= 80:
            break
    return options


def _fallback_grounded_segments(
    question: str,
    citation_options: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    chinese = bool(re.search(r"[\u3400-\u9fff]", question))
    segments: list[dict[str, Any]] = []
    for option in citation_options[:5]:
        title = str(option.get("document_title") or "the retrieved source")
        page = option.get("page_number")
        excerpt = str(option["excerpt"]).strip()
        if chinese:
            locator = f"第 {page} 页" if page is not None else "页码未标注"
            text = f"《{title}》（{locator}）中的原文证据为：“{excerpt}”"
        else:
            locator = f", page {page}" if page is not None else ""
            text = (
                f'The retrieved evidence from "{title}"{locator} states: '
                f'"{excerpt}"'
            )
        segments.append(
            {
                "text": text,
                "origin": "knowledge_base",
                "assertion_ids": [str(option["assertion_id"])],
                "graph_path_ids": [str(option["graph_path_ids"][0])],
            }
        )
    return segments


def _coverage_note(
    *,
    model_note: str,
    retrieval: RetrievalPackage,
    rejected_count: int,
) -> str:
    notes = [model_note.strip()]
    if retrieval.material_scope:
        titles = ", ".join(
            str(item.get("title") or "Untitled material")
            for item in retrieval.material_scope
        )
        notes.append(f"Search was restricted to the selected materials: {titles}.")
    notes.extend(retrieval.missing_evidence_notes)
    if not retrieval.has_grounded_evidence:
        notes.append("The current knowledge base is insufficient for a grounded answer.")
    if rejected_count:
        notes.append(
            f"{rejected_count} generated segment(s) were removed because their "
            "citations did not pass deterministic validation."
        )
    return " ".join(dict.fromkeys(note for note in notes if note))


def _issue_dict(issue: AuditIssue) -> dict[str, Any]:
    return asdict(issue)


def _construct(model: Any, **candidates: Any) -> Any:
    """Construct a model using only mapped columns that actually exist."""

    table = getattr(model, "__table__", None)
    if table is None:
        return model(**candidates)
    allowed = {column.name for column in table.columns}
    values = {
        name: value for name, value in candidates.items() if name in allowed and value is not None
    }
    return model(**values)


def _column(model: Any, *names: str) -> Any:
    for name in names:
        if hasattr(model, name):
            return getattr(model, name)
    raise RuntimeError(f"{model.__name__} is missing required column {names!r}")


def _value(value: Any, *names: str, default: Any = None) -> Any:
    for name in names:
        if hasattr(value, name):
            candidate = getattr(value, name)
            if candidate is not None:
                return candidate
    return default


def _uuid_or_string(value: Any) -> Any:
    try:
        return UUID(str(value))
    except ValueError:
        return str(value)
