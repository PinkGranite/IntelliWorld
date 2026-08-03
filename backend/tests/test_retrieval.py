import pytest

from app.providers.base import EmbeddingResult, ModelUsage
from app.services.graph_query import EvidenceAssertion, GraphEdge, GraphNeighborhood, GraphPath
from app.services.retrieval import RetrievalService


class FakeEmbeddingProvider:
    provider_name = "mock"
    model = "embed-v1"

    async def embed(self, texts, *, input_type="document"):
        return EmbeddingResult(
            vectors=[[0.4, 0.6]],
            provider=self.provider_name,
            model=self.model,
            dimension=2,
            usage=ModelUsage(),
        )


class ExplodingEmbeddingProvider:
    provider_name = "mock"
    model = "broken"

    async def embed(self, texts, *, input_type="document"):
        raise RuntimeError("embedding backend unavailable")


class FakeProviderRegistry:
    def __init__(self, embedding_provider) -> None:
        self._embedding_provider = embedding_provider

    def embedding(self, stage="embedding"):
        return self._embedding_provider


class FakeRetrievalRepository:
    def __init__(self) -> None:
        self.graph_repository = object()
        self.vector_queries = []

    async def exact_alias_hits(self, candidates, *, limit):
        return [("claim-node", 1.0)] if "delta graph updates" in candidates else []

    async def lexical_node_hits(self, query, *, limit):
        return [("method-node", 0.9), ("claim-node", 0.7)]

    async def vector_node_hits(self, query_vector, *, limit):
        self.vector_queries.append((tuple(query_vector), limit))
        return [("dataset-node", 0.8), ("method-node", 0.4)]


class FakeGraphQuery:
    async def neighborhood(self, node_ids, *, max_hops, max_nodes, max_edges):
        return GraphNeighborhood(
            seed_node_ids=list(node_ids),
            nodes=[],
            edges=[
                GraphEdge("edge-1", "claim-node", "dataset-node", "CONTRADICTS"),
                GraphEdge("edge-2", "method-node", "dataset-node", "SUPPORTS"),
            ],
            assertions=[
                EvidenceAssertion(
                    id="assert-1",
                    edge_id="edge-1",
                    node_id=None,
                    evidence_span_id="span-1",
                    document_version_id="version-1",
                    document_id="doc-1",
                    document_title="Paper",
                    excerpt="Conflict excerpt",
                )
            ],
            paths=[
                GraphPath("path:edge-1", ("claim-node", "dataset-node"), ("edge-1",)),
                GraphPath("path:edge-2", ("method-node", "dataset-node"), ("edge-2",)),
            ],
            truncated=True,
        )


class EmptyRetrievalRepository(FakeRetrievalRepository):
    async def exact_alias_hits(self, candidates, *, limit):
        return []

    async def lexical_node_hits(self, query, *, limit):
        return []

    async def vector_node_hits(self, query_vector, *, limit):
        return []


@pytest.mark.asyncio
async def test_retrieval_service_fuses_channels_and_reports_conflicts() -> None:
    service = RetrievalService(
        FakeRetrievalRepository(),
        provider_registry=FakeProviderRegistry(FakeEmbeddingProvider()),
        graph_query=FakeGraphQuery(),
    )

    result = await service.retrieve("Delta graph updates")

    assert [hit.node_id for hit in result.seed_hits] == [
        "claim-node",
        "method-node",
        "dataset-node",
    ]
    assert result.conflicts == [
        {
            "relationship": "CONTRADICTS",
            "source_node_id": "claim-node",
            "target_node_id": "dataset-node",
            "edge_id": "edge-1",
            "assertion_ids": ["assert-1"],
            "graph_path_ids": ["path:edge-1"],
        }
    ]
    assert (
        "The retrieved graph neighborhood reached its safety limit."
        in result.missing_evidence_notes
    )


@pytest.mark.asyncio
async def test_retrieval_service_falls_back_when_embedding_channel_fails() -> None:
    service = RetrievalService(
        FakeRetrievalRepository(),
        provider_registry=FakeProviderRegistry(ExplodingEmbeddingProvider()),
        graph_query=FakeGraphQuery(),
    )

    result = await service.retrieve("Delta graph updates")

    assert [hit.channels for hit in result.seed_hits][:2] == [
        ("alias", "lexical"),
        ("lexical",),
    ]
    assert any(
        "Semantic retrieval was unavailable" in note for note in result.missing_evidence_notes
    )


@pytest.mark.asyncio
async def test_retrieval_service_reports_when_no_seed_hits_match_question() -> None:
    service = RetrievalService(
        EmptyRetrievalRepository(),
        provider_registry=FakeProviderRegistry(FakeEmbeddingProvider()),
        graph_query=FakeGraphQuery(),
    )

    result = await service.retrieve("Unknown concept")

    assert result.seed_hits == []
    assert result.subgraph.seed_node_ids == []
    assert not any(
        "Semantic retrieval was unavailable" in note for note in result.missing_evidence_notes
    )
    assert "No graph entities or claims matched the question." in result.missing_evidence_notes
