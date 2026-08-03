# StreamGraph: Continuous Paper Ingestion

StreamGraph processes papers as an append-only event stream. The authors claim
that delta publication reduces update latency while preserving prior evidence.

The experiment reports that idempotent content hashes prevent duplicate
assertions when the same paper is imported twice.
