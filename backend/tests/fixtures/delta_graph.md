# DeltaGraph: Incremental Knowledge Updates for Graph Retrieval

DeltaGraph is a synthetic research method for maintaining a Graph RAG index.
It updates the graph whenever a new document arrives. The method resolves new
entity mentions against existing canonical entities, then inserts only new
claims and relations.

The authors claim that incremental upserts reduce update cost compared with a
full graph rebuild. They evaluate DeltaGraph on the SyntheticScholar dataset
using update latency and entity-resolution precision.

The experiment reports lower update latency for DeltaGraph while preserving
entity-resolution precision. The result supports the claim that incremental
upserts are suitable for continuously growing research collections.
