"""Deterministic, fail-closed validation for grounded answer segments.

The answer model is not trusted to decide whether its own citations are valid.
This module only accepts knowledge-base segments whose assertion and graph-path
identifiers were present in the exact context package used for generation.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

Origin = Literal["knowledge_base", "model_prior"]


@dataclass(frozen=True, slots=True)
class AuditIssue:
    code: str
    message: str
    segment_index: int
    identifier: str | None = None


@dataclass(slots=True)
class CitationAuditResult:
    accepted_knowledge_base: list[dict[str, Any]] = field(default_factory=list)
    accepted_model_prior: list[dict[str, Any]] = field(default_factory=list)
    rejected: list[dict[str, Any]] = field(default_factory=list)
    issues: list[AuditIssue] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not self.issues


class CitationAuditor:
    """Validate answer provenance against a frozen retrieval context.

    Invalid grounded segments are removed. They are deliberately *not*
    auto-converted to model-prior content: a generation that was instructed to
    use retrieved evidence may contain an unsupported synthesis, and silently
    changing its label would hide that failure.
    """

    def audit(
        self,
        *,
        knowledge_base_segments: Iterable[Mapping[str, Any]],
        model_prior_segments: Iterable[Mapping[str, Any]],
        retrieved_assertions: Mapping[str, Any] | Iterable[Any],
        retrieved_graph_path_ids: Iterable[str],
        retrieved_graph_paths: Mapping[str, Any] | Iterable[Any] | None = None,
    ) -> CitationAuditResult:
        active_assertion_ids = _active_assertion_ids(retrieved_assertions)
        path_ids = {str(value) for value in retrieved_graph_path_ids}
        assertion_targets = _assertion_targets(retrieved_assertions)
        path_targets = _path_targets(retrieved_graph_paths)
        result = CitationAuditResult()

        for index, raw_segment in enumerate(knowledge_base_segments):
            segment = dict(raw_segment)
            issues = self._audit_grounded_segment(
                segment=segment,
                index=index,
                active_assertion_ids=active_assertion_ids,
                graph_path_ids=path_ids,
                assertion_targets=assertion_targets,
                path_targets=path_targets,
            )
            if issues:
                result.rejected.append(segment)
                result.issues.extend(issues)
            else:
                segment["origin"] = "knowledge_base"
                segment["assertion_ids"] = _unique_strings(segment.get("assertion_ids", ()))
                segment["graph_path_ids"] = _unique_strings(segment.get("graph_path_ids", ()))
                result.accepted_knowledge_base.append(segment)

        offset = len(result.accepted_knowledge_base) + len(result.rejected)
        for index, raw_segment in enumerate(model_prior_segments, start=offset):
            segment = dict(raw_segment)
            issues = self._audit_model_prior_segment(segment=segment, index=index)
            if issues:
                result.rejected.append(segment)
                result.issues.extend(issues)
            else:
                segment["origin"] = "model_prior"
                segment["label"] = "Model background — not verified by this knowledge base"
                # A model-prior segment must never look grounded to API clients.
                segment.pop("assertion_ids", None)
                segment.pop("graph_path_ids", None)
                result.accepted_model_prior.append(segment)

        return result

    @staticmethod
    def _audit_grounded_segment(
        *,
        segment: Mapping[str, Any],
        index: int,
        active_assertion_ids: set[str],
        graph_path_ids: set[str],
        assertion_targets: Mapping[str, tuple[str | None, str | None]],
        path_targets: Mapping[str, tuple[set[str], set[str]]],
    ) -> list[AuditIssue]:
        issues: list[AuditIssue] = []
        if segment.get("origin", "knowledge_base") != "knowledge_base":
            issues.append(
                AuditIssue(
                    code="invalid_origin",
                    message="A grounded segment must declare knowledge_base origin.",
                    segment_index=index,
                )
            )

        if not _nonempty_text(segment.get("text")):
            issues.append(
                AuditIssue(
                    code="empty_segment",
                    message="A grounded segment must contain non-empty text.",
                    segment_index=index,
                )
            )

        assertion_ids = _unique_strings(segment.get("assertion_ids", ()))
        if not assertion_ids:
            issues.append(
                AuditIssue(
                    code="missing_assertion",
                    message="A grounded segment must cite at least one assertion.",
                    segment_index=index,
                )
            )
        for assertion_id in assertion_ids:
            if assertion_id not in active_assertion_ids:
                issues.append(
                    AuditIssue(
                        code="assertion_not_retrieved_or_inactive",
                        message=(
                            "The cited assertion was not active in the retrieval "
                            "context supplied to the answer model."
                        ),
                        segment_index=index,
                        identifier=assertion_id,
                    )
                )

        cited_path_ids = _unique_strings(segment.get("graph_path_ids", ()))
        if not cited_path_ids:
            issues.append(
                AuditIssue(
                    code="missing_graph_path",
                    message="A grounded segment must cite at least one graph path.",
                    segment_index=index,
                )
            )
        for path_id in cited_path_ids:
            if path_id not in graph_path_ids:
                issues.append(
                    AuditIssue(
                        code="graph_path_not_retrieved",
                        message=("The cited graph path was not supplied to the answer model."),
                        segment_index=index,
                        identifier=path_id,
                    )
                )
        for assertion_id in assertion_ids:
            target = assertion_targets.get(assertion_id)
            if (
                assertion_id in active_assertion_ids
                and target is not None
                and path_targets
                and not any(
                    _path_supports_assertion(target, path_targets.get(path_id))
                    for path_id in cited_path_ids
                )
            ):
                issues.append(
                    AuditIssue(
                        code="graph_path_does_not_support_assertion",
                        message=(
                            "None of the cited graph paths contains the cited "
                            "assertion's node or edge."
                        ),
                        segment_index=index,
                        identifier=assertion_id,
                    )
                )
        return issues

    @staticmethod
    def _audit_model_prior_segment(*, segment: Mapping[str, Any], index: int) -> list[AuditIssue]:
        issues: list[AuditIssue] = []
        if segment.get("origin", "model_prior") != "model_prior":
            issues.append(
                AuditIssue(
                    code="invalid_origin",
                    message="A model supplement must declare model_prior origin.",
                    segment_index=index,
                )
            )
        if not _nonempty_text(segment.get("text")):
            issues.append(
                AuditIssue(
                    code="empty_segment",
                    message="A model-prior segment must contain non-empty text.",
                    segment_index=index,
                )
            )
        if _unique_strings(segment.get("assertion_ids", ())):
            issues.append(
                AuditIssue(
                    code="model_prior_has_assertions",
                    message="Model-prior content cannot carry knowledge-base citations.",
                    segment_index=index,
                )
            )
        if _unique_strings(segment.get("graph_path_ids", ())):
            issues.append(
                AuditIssue(
                    code="model_prior_has_graph_paths",
                    message="Model-prior content cannot carry graph-path citations.",
                    segment_index=index,
                )
            )
        return issues


def audit_citations(
    *,
    knowledge_base_segments: Iterable[Mapping[str, Any]],
    model_prior_segments: Iterable[Mapping[str, Any]],
    retrieved_assertions: Mapping[str, Any] | Iterable[Any],
    retrieved_graph_path_ids: Iterable[str],
    retrieved_graph_paths: Mapping[str, Any] | Iterable[Any] | None = None,
) -> CitationAuditResult:
    """Functional entry point used by API and tests."""

    return CitationAuditor().audit(
        knowledge_base_segments=knowledge_base_segments,
        model_prior_segments=model_prior_segments,
        retrieved_assertions=retrieved_assertions,
        retrieved_graph_path_ids=retrieved_graph_path_ids,
        retrieved_graph_paths=retrieved_graph_paths,
    )


def _active_assertion_ids(
    assertions: Mapping[str, Any] | Iterable[Any],
) -> set[str]:
    items: Iterable[tuple[Any, Any]]
    if isinstance(assertions, Mapping):
        items = assertions.items()
    else:
        items = ((_read(item, "id"), item) for item in assertions)

    active: set[str] = set()
    for assertion_id, value in items:
        if assertion_id is None:
            continue
        is_active = _read(value, "is_active", _read(value, "active", True))
        has_evidence = _read(
            value,
            "has_evidence",
            bool(
                _read(value, "evidence_span_id")
                or _read(value, "evidence")
                or _read(value, "excerpt")
            ),
        )
        if bool(is_active) and bool(has_evidence):
            active.add(str(assertion_id))
    return active


def _assertion_targets(
    assertions: Mapping[str, Any] | Iterable[Any],
) -> dict[str, tuple[str | None, str | None]]:
    if isinstance(assertions, Mapping):
        items: Iterable[tuple[Any, Any]] = assertions.items()
    else:
        items = ((_read(item, "id"), item) for item in assertions)
    targets: dict[str, tuple[str | None, str | None]] = {}
    for assertion_id, value in items:
        if assertion_id is None:
            continue
        edge_id = _read(value, "edge_id", _read(value, "knowledge_edge_id"))
        node_id = _read(value, "node_id", _read(value, "knowledge_node_id"))
        if edge_id is not None or node_id is not None:
            targets[str(assertion_id)] = (
                str(edge_id) if edge_id is not None else None,
                str(node_id) if node_id is not None else None,
            )
    return targets


def _path_targets(
    paths: Mapping[str, Any] | Iterable[Any] | None,
) -> dict[str, tuple[set[str], set[str]]]:
    if paths is None:
        return {}
    if isinstance(paths, Mapping):
        items: Iterable[tuple[Any, Any]] = paths.items()
    else:
        items = ((_read(path, "id"), path) for path in paths)
    targets: dict[str, tuple[set[str], set[str]]] = {}
    for path_id, value in items:
        if path_id is None:
            continue
        node_ids = set(_unique_strings(_read(value, "node_ids", ())))
        edge_ids = set(_unique_strings(_read(value, "edge_ids", ())))
        targets[str(path_id)] = (node_ids, edge_ids)
    return targets


def _path_supports_assertion(
    assertion_target: tuple[str | None, str | None],
    path_target: tuple[set[str], set[str]] | None,
) -> bool:
    if path_target is None:
        return False
    edge_id, node_id = assertion_target
    node_ids, edge_ids = path_target
    return bool((edge_id is not None and edge_id in edge_ids) or (node_id and node_id in node_ids))


def _read(value: Any, name: str, default: Any = None) -> Any:
    if isinstance(value, Mapping):
        return value.get(name, default)
    return getattr(value, name, default)


def _unique_strings(values: Any) -> list[str]:
    if isinstance(values, (str, bytes)) or values is None:
        values = () if values is None else (values,)
    return list(dict.fromkeys(str(value) for value in values if value is not None))


def _nonempty_text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())
