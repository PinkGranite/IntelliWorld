from app.services.graph_query import (
    EvidenceAssertion,
    GraphEdge,
    GraphNode,
    GraphQueryService,
)


class FakeGraphRepository:
    def __init__(self) -> None:
        self.nodes = {
            "method": GraphNode("method", "Method", "DeltaGraph"),
            "claim": GraphNode("claim", "Claim", "Incremental updates reduce cost"),
            "dataset": GraphNode("dataset", "Dataset", "SyntheticScholar"),
            "unreachable": GraphNode("unreachable", "Concept", "Unreachable"),
        }
        self.edges = [
            GraphEdge("e1", "method", "claim", "ASSERTS"),
            GraphEdge("e2", "claim", "dataset", "EVALUATED_ON"),
            GraphEdge("e3", "dataset", "method", "RELATED_TO"),
        ]

    async def get_nodes(self, node_ids):
        return [self.nodes[node_id] for node_id in node_ids]

    async def edges_touching(self, node_ids, *, limit):
        selected = [
            edge
            for edge in self.edges
            if edge.source_node_id in node_ids or edge.target_node_id in node_ids
        ]
        return selected[:limit]

    async def assertions_for_edges(self, edge_ids):
        return [
            EvidenceAssertion(
                id=f"a-{edge_id}",
                edge_id=edge_id,
                node_id=None,
                evidence_span_id=f"span-{edge_id}",
                document_version_id="version-1",
                document_id="document-1",
                document_title="Synthetic paper",
                excerpt=f"Evidence for {edge_id}",
            )
            for edge_id in edge_ids
        ]


async def test_neighborhood_is_bounded_and_cycle_safe() -> None:
    result = await GraphQueryService(FakeGraphRepository()).neighborhood(
        "method", max_hops=2, max_nodes=10, max_edges=10
    )

    assert {node.id for node in result.nodes} == {"method", "claim", "dataset"}
    assert {edge.id for edge in result.edges} == {"e1", "e2", "e3"}
    assert len(result.assertions) == 3
    assert not result.truncated
    assert all(len(path.node_ids) <= 3 for path in result.paths)


async def test_neighborhood_marks_node_limit_truncation() -> None:
    result = await GraphQueryService(FakeGraphRepository()).neighborhood(
        "method", max_hops=2, max_nodes=2, max_edges=10
    )

    assert result.truncated
    assert len(result.nodes) == 2


class ScopedGraphRepository:
    def __init__(self) -> None:
        self.nodes = {
            name: GraphNode(name, "Concept", name.upper()) for name in ("a", "b", "c", "x")
        }
        self.edges = {
            "e1": GraphEdge("e1", "a", "b", "SUPPORTS"),
            "e2": GraphEdge("e2", "b", "c", "EXTENDS"),
            "e3": GraphEdge("e3", "a", "x", "RELATED_TO"),
        }
        self.support = {"e1": ("v1", "d1"), "e2": ("v2", "d2"), "e3": ("v3", "d3")}

    async def get_nodes(self, node_ids):
        return [self.nodes[node_id] for node_id in node_ids]

    async def edges_touching(self, node_ids, *, limit, document_version_ids=None):
        allowed = set(document_version_ids or (version for version, _ in self.support.values()))
        return [
            edge
            for edge_id, edge in self.edges.items()
            if self.support[edge_id][0] in allowed
            and (edge.source_node_id in node_ids or edge.target_node_id in node_ids)
        ][:limit]

    async def assertions_for_edges(self, edge_ids, *, document_version_ids=None):
        allowed = set(document_version_ids or (version for version, _ in self.support.values()))
        return [
            EvidenceAssertion(
                id=f"a-{edge_id}",
                edge_id=edge_id,
                node_id=None,
                evidence_span_id=f"span-{edge_id}",
                document_version_id=self.support[edge_id][0],
                document_id=self.support[edge_id][1],
                document_title=self.support[edge_id][1].upper(),
                excerpt=f"Evidence for {edge_id}",
            )
            for edge_id in edge_ids
            if self.support[edge_id][0] in allowed
        ]


async def test_scoped_paths_require_selected_support_and_expose_cross_material_hops() -> None:
    service = GraphQueryService(ScopedGraphRepository())

    one_source = await service.neighborhood(
        "a", document_version_ids=["v1"], max_hops=2
    )
    assert {edge.id for edge in one_source.edges} == {"e1"}
    assert {assertion.document_id for assertion in one_source.assertions} == {"d1"}

    combined = await service.neighborhood(
        "a", document_version_ids=["v1", "v2"], max_hops=2
    )
    cross_path = next(path for path in combined.paths if path.edge_ids == ("e1", "e2"))
    assert cross_path.cross_material is True
    assert [hop.supporting_documents for hop in cross_path.hop_provenance] == [
        ("d1",),
        ("d2",),
    ]
    assert "e3" not in {edge.id for edge in combined.edges}
