from app.services.citation_audit import audit_citations


def test_audit_accepts_only_retrieved_grounded_evidence() -> None:
    result = audit_citations(
        knowledge_base_segments=[
            {
                "text": "DeltaGraph uses incremental updates.",
                "origin": "knowledge_base",
                "assertion_ids": ["a-1"],
                "graph_path_ids": ["p-1"],
            }
        ],
        model_prior_segments=[],
        retrieved_assertions={
            "a-1": {
                "is_active": True,
                "evidence_span_id": "e-1",
                "edge_id": "edge-1",
            }
        },
        retrieved_graph_path_ids=["p-1"],
        retrieved_graph_paths={"p-1": {"edge_ids": ["edge-1"], "node_ids": ["n-1", "n-2"]}},
    )

    assert result.passed
    assert len(result.accepted_knowledge_base) == 1
    assert result.rejected == []


def test_audit_rejects_hallucinated_grounded_citation() -> None:
    result = audit_citations(
        knowledge_base_segments=[
            {
                "text": "An unsupported statement.",
                "origin": "knowledge_base",
                "assertion_ids": ["missing"],
                "graph_path_ids": ["p-1"],
            }
        ],
        model_prior_segments=[],
        retrieved_assertions={"a-1": {"is_active": True, "evidence_span_id": "e-1"}},
        retrieved_graph_path_ids=["p-1"],
    )

    assert not result.passed
    assert result.accepted_knowledge_base == []
    assert {issue.code for issue in result.issues} == {"assertion_not_retrieved_or_inactive"}


def test_audit_rejects_valid_but_unrelated_graph_path() -> None:
    result = audit_citations(
        knowledge_base_segments=[
            {
                "text": "A real assertion paired with the wrong path.",
                "origin": "knowledge_base",
                "assertion_ids": ["a-1"],
                "graph_path_ids": ["p-1"],
            }
        ],
        model_prior_segments=[],
        retrieved_assertions={
            "a-1": {
                "is_active": True,
                "evidence_span_id": "e-1",
                "edge_id": "edge-1",
            }
        },
        retrieved_graph_path_ids=["p-1"],
        retrieved_graph_paths={"p-1": {"edge_ids": ["edge-2"], "node_ids": ["n-3", "n-4"]}},
    )

    assert not result.passed
    assert result.accepted_knowledge_base == []
    assert {issue.code for issue in result.issues} == {"graph_path_does_not_support_assertion"}


def test_model_prior_is_structurally_separated_and_labeled() -> None:
    result = audit_citations(
        knowledge_base_segments=[],
        model_prior_segments=[{"text": "General model background.", "origin": "model_prior"}],
        retrieved_assertions={},
        retrieved_graph_path_ids=[],
    )

    assert result.passed
    assert result.accepted_model_prior == [
        {
            "text": "General model background.",
            "origin": "model_prior",
            "label": "Model background — not verified by this knowledge base",
        }
    ]


def test_model_prior_cannot_masquerade_as_graph_grounded() -> None:
    result = audit_citations(
        knowledge_base_segments=[],
        model_prior_segments=[
            {
                "text": "General model background.",
                "origin": "model_prior",
                "assertion_ids": ["a-1"],
            }
        ],
        retrieved_assertions={},
        retrieved_graph_path_ids=[],
    )

    assert not result.passed
    assert result.accepted_model_prior == []
    assert result.issues[0].code == "model_prior_has_assertions"
