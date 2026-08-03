# AuditGraph: Versioned Extraction Runs

AuditGraph stores the provider, model, prompt, and schema version for each
extraction decision. The authors report that immutable run records improve the
reproducibility of graph updates.

The result supports preserving superseded assertions instead of deleting their
audit history.
