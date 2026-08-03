# MergeRAG: Periodic Graph Consolidation

MergeRAG is a synthetic update strategy that batches new assertions before a
scheduled consolidation pass. The report claims that batching reduces write
amplification for large research collections.

This claim contradicts the recommendation that every newly imported paper must
trigger an immediate full graph rebuild.
