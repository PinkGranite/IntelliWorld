import pytest

from app.providers.mock import MockGenerationProvider
from app.services.graph_query import EvidenceAssertion, GraphNeighborhood, GraphPath
from app.services.qa import QAService
from app.services.retrieval import RetrievalPackage, SeedHit


class FakeProviderRegistry:
    def __init__(self, answer_provider) -> None:
        self._answer_provider = answer_provider

    def generation(self, stage: str):
        assert stage == "answer"
        return self._answer_provider


class FakeRetrievalService:
    def __init__(self, package: RetrievalPackage) -> None:
        self.package = package

    async def retrieve(self, question: str) -> RetrievalPackage:
        return self.package


class FakeQARepository:
    def __init__(self) -> None:
        self.saved = []

    async def save_turn(
        self,
        *,
        session_id,
        question,
        include_model_prior,
        retrieval,
        answer,
        audit,
    ):
        self.saved.append(
            {
                "session_id": session_id,
                "question": question,
                "include_model_prior": include_model_prior,
                "retrieval": retrieval,
                "answer": answer,
                "audit": audit,
            }
        )
        return "turn-1", "session-1"


def _retrieval_package(*, include_assertion: bool = True) -> RetrievalPackage:
    assertions = (
        [
            EvidenceAssertion(
                id="assert-1",
                edge_id="edge-1",
                node_id=None,
                evidence_span_id="span-1",
                document_version_id="version-1",
                document_id="doc-1",
                document_title="Paper",
                excerpt="Evidence excerpt",
            )
        ]
        if include_assertion
        else []
    )
    return RetrievalPackage(
        question="What changed?",
        seed_hits=[SeedHit(node_id="claim-1", score=0.8, channels=("lexical",))],
        subgraph=GraphNeighborhood(
            seed_node_ids=["claim-1"],
            assertions=assertions,
            paths=[GraphPath("path:edge-1", ("claim-1", "method-1"), ("edge-1",))],
        ),
        missing_evidence_notes=["Existing graph note."],
    )


@pytest.mark.asyncio
async def test_qa_service_filters_invalid_grounded_segments_and_persists_audit() -> None:
    repository = FakeQARepository()
    retrieval = _retrieval_package()
    provider = MockGenerationProvider(
        stage="answer",
        responses=[
            {
                "knowledge_base_answer": [
                    {
                        "text": "Supported claim.",
                        "origin": "knowledge_base",
                        "assertion_ids": ["assert-1"],
                        "graph_path_ids": ["path:edge-1"],
                    },
                    {
                        "text": "Invented claim.",
                        "origin": "knowledge_base",
                        "assertion_ids": ["missing"],
                        "graph_path_ids": ["path:edge-1"],
                    },
                ],
                "coverage_note": "Model note.",
                "model_prior_supplement": [
                    {
                        "text": "Background context.",
                        "origin": "model_prior",
                        "label": "Model background — not verified by this knowledge base",
                    }
                ],
            }
        ],
    )

    result = await QAService(
        repository,
        FakeProviderRegistry(provider),
        retrieval_service=FakeRetrievalService(retrieval),
    ).ask("What changed?")

    assert [segment["text"] for segment in result["knowledge_base_answer"]] == ["Supported claim."]
    assert result["model_prior_supplement"][0]["origin"] == "model_prior"
    assert result["audit"]["passed"] is False
    assert result["audit"]["rejected_segment_count"] == 1
    assert "Model note." in result["coverage_note"]
    assert "Existing graph note." in result["coverage_note"]
    assert "1 generated segment(s) were removed" in result["coverage_note"]
    assert repository.saved[0]["answer"]["knowledge_base_answer"][0]["text"] == "Supported claim."


@pytest.mark.asyncio
async def test_qa_service_skips_generation_when_no_grounded_evidence_and_model_prior_disabled() -> (
    None
):
    repository = FakeQARepository()
    retrieval = _retrieval_package(include_assertion=False)
    provider = MockGenerationProvider(
        stage="answer",
        responses=[{"knowledge_base_answer": [{"text": "should not be used"}]}],
    )

    result = await QAService(
        repository,
        FakeProviderRegistry(provider),
        retrieval_service=FakeRetrievalService(retrieval),
    ).ask("What changed?", include_model_prior=False)

    assert result["knowledge_base_answer"] == []
    assert result["model_prior_supplement"] == []
    assert (
        "The current knowledge base does not contain enough active, traceable evidence"
        in result["coverage_note"]
    )
    assert (
        "The current knowledge base is insufficient for a grounded answer."
        in result["coverage_note"]
    )
    assert repository.saved[0]["include_model_prior"] is False


@pytest.mark.asyncio
async def test_qa_service_uses_audited_evidence_fallback_when_all_citations_fail() -> None:
    repository = FakeQARepository()
    retrieval = _retrieval_package()
    provider = MockGenerationProvider(
        stage="answer",
        responses=[
            {
                "knowledge_base_answer": [
                    {
                        "text": "Unsupported synthesis.",
                        "origin": "knowledge_base",
                        "assertion_ids": ["edge-1"],
                        "graph_path_ids": ["path:edge-1"],
                    }
                ],
                "coverage_note": "Model note.",
                "model_prior_supplement": [],
            }
        ],
    )

    result = await QAService(
        repository,
        FakeProviderRegistry(provider),
        retrieval_service=FakeRetrievalService(retrieval),
    ).ask("What changed?", include_model_prior=False)

    assert len(result["knowledge_base_answer"]) == 1
    segment = result["knowledge_base_answer"][0]
    assert segment["assertion_ids"] == ["assert-1"]
    assert segment["graph_path_ids"] == ["path:edge-1"]
    assert "Evidence excerpt" in segment["text"]
    assert result["audit"]["passed"] is True
    assert result["audit"]["fallback_used"] is True
    assert result["audit"]["issues"] == []
    assert result["audit"]["generation_issues"]
    assert repository.saved[0]["retrieval"]["citation_options"][0][
        "assertion_id"
    ] == "assert-1"
