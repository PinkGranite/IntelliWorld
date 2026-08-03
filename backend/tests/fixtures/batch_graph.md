# BatchGraph: Rebuilding Research Graphs from Immutable Snapshots

BatchGraph is a synthetic Graph RAG maintenance method. It reconstructs the
complete graph from an immutable document snapshot after every update cycle.

The authors claim that full rebuilds are the only reliable way to prevent
entity-resolution drift. This claim contradicts the DeltaGraph conclusion that
incremental upserts are suitable for continuously growing collections.

An experiment on the SyntheticScholar dataset reports higher update latency
than incremental processing but fewer stale aliases after deliberately
changing the ontology. The authors qualify their conclusion: full rebuilding
is recommended after ontology changes, not necessarily after every new
document.
