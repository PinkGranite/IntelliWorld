import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, getErrorMessage } from "../api/client";
import {
  DocumentStatus,
  EmptyState,
  ErrorNotice,
  LoadingBlock,
  PageHeader,
  SourceBadge,
  Spinner,
} from "../components/ui";
import type {
  DocumentDetail,
  DocumentState,
  DocumentSummary,
  ImportBatch,
} from "../types";
import { formatDate } from "../utils/format";

interface LibraryViewProps {
  selectedDocumentId?: string;
  batches: ImportBatch[];
  onSelectDocument: (documentId?: string) => void;
  onOpenImport: () => void;
  onJobCreated: () => void;
}

type StatusFilter = "all" | DocumentState;

export function LibraryView({
  selectedDocumentId,
  batches,
  onSelectDocument,
  onOpenImport,
  onJobCreated,
}: LibraryViewProps) {
  const [documents, setDocuments] = useState<DocumentSummary[]>([]);
  const [total, setTotal] = useState(0);
  const [query, setQuery] = useState("");
  const [status, setStatus] = useState<StatusFilter>("all");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const selectedId = selectedDocumentId;
  const [detail, setDetail] = useState<DocumentDetail>();
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState("");
  const [action, setAction] = useState<"delete" | "reprocess">();
  const [confirmDelete, setConfirmDelete] = useState(false);
  const lastBatchRevision = useRef<string | undefined>(undefined);

  const loadDocuments = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const result = await api.getDocuments(query, status);
      setDocuments(result.items);
      setTotal(result.total);
      if (
        selectedId &&
        !result.items.some((document) => document.id === selectedId)
      ) {
        onSelectDocument(undefined);
        setDetail(undefined);
      }
    } catch (loadError) {
      setError(getErrorMessage(loadError));
    } finally {
      setLoading(false);
    }
  }, [onSelectDocument, query, selectedId, status]);

  useEffect(() => {
    const timeout = window.setTimeout(() => void loadDocuments(), 250);
    return () => window.clearTimeout(timeout);
  }, [loadDocuments]);

  const batchRevision = batches
    .map(
      (batch) =>
        `${batch.id}:${batch.status}:${batch.items
          .map((item) => item.status)
          .join(",")}`,
    )
    .join("|");

  useEffect(() => {
    if (lastBatchRevision.current === undefined) {
      lastBatchRevision.current = batchRevision;
      return;
    }
    if (lastBatchRevision.current === batchRevision) return;
    lastBatchRevision.current = batchRevision;
    void loadDocuments();
  }, [batchRevision, loadDocuments]);

  useEffect(() => {
    if (!selectedId) return;
    let cancelled = false;
    setDetailLoading(true);
    setDetailError("");
    setConfirmDelete(false);
    api
      .getDocument(selectedId)
      .then((result) => {
        if (!cancelled) setDetail(result);
      })
      .catch((loadError: unknown) => {
        if (!cancelled) setDetailError(getErrorMessage(loadError));
      })
      .finally(() => {
        if (!cancelled) setDetailLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [selectedId]);

  const statusCounts = useMemo(() => {
    return documents.reduce<Record<string, number>>((counts, document) => {
      counts[document.status] = (counts[document.status] ?? 0) + 1;
      return counts;
    }, {});
  }, [documents]);

  const handleDelete = async () => {
    if (!detail) return;
    setAction("delete");
    setDetailError("");
    try {
      await api.deleteDocument(detail.id);
      onSelectDocument(undefined);
      setDetail(undefined);
      setConfirmDelete(false);
      await loadDocuments();
    } catch (deleteError) {
      setDetailError(getErrorMessage(deleteError));
    } finally {
      setAction(undefined);
    }
  };

  const handleReprocess = async () => {
    if (!detail) return;
    setAction("reprocess");
    setDetailError("");
    try {
      await api.reprocessDocument(detail.id);
      onJobCreated();
      await loadDocuments();
    } catch (reprocessError) {
      setDetailError(getErrorMessage(reprocessError));
    } finally {
      setAction(undefined);
    }
  };

  return (
    <div className="page-stack">
      <PageHeader
        eyebrow="Your corpus"
        title="A library with a memory."
        description="Each source retains its version, ingestion history, extracted research objects, and active evidence."
        actions={
          <button className="primary-button" type="button" onClick={onOpenImport}>
            Add sources
          </button>
        }
      />

      {batches.length > 0 && (
        <section className="library-batch-strip" aria-label="Recent import batches">
          <div>
            <span className="eyebrow">Background imports</span>
            <strong>
              {batches.filter((batch) =>
                ["queued", "running"].includes(batch.status),
              ).length > 0
                ? `${batches.filter((batch) => ["queued", "running"].includes(batch.status)).length} active`
                : "All imports settled"}
            </strong>
          </div>
          <div className="batch-mini-list">
            {batches.slice(0, 3).map((batch) => (
              <button type="button" key={batch.id} onClick={onOpenImport}>
                <span>{batch.totalItems} sources</span>
                <strong>{batch.status}</strong>
                <small>{formatDate(batch.updatedAt)}</small>
              </button>
            ))}
          </div>
          <button className="text-button" type="button" onClick={onOpenImport}>
            View imports →
          </button>
        </section>
      )}

      <section className="library-shell">
        <div className="library-main">
          <div className="library-controls">
            <label className="search-field">
              <span className="visually-hidden">Search library</span>
              <span aria-hidden="true">⌕</span>
              <input
                type="search"
                placeholder="Search title, author, or source"
                value={query}
                onChange={(event) => setQuery(event.target.value)}
              />
            </label>
            <label className="select-field">
              <span className="visually-hidden">Filter by status</span>
              <select
                value={status}
                onChange={(event) => setStatus(event.target.value as StatusFilter)}
              >
                <option value="all">All statuses</option>
                <option value="ready">Ready</option>
                <option value="processing">Processing</option>
                <option value="partial">Needs review</option>
                <option value="failed">Failed</option>
              </select>
            </label>
            <button
              className="icon-button"
              type="button"
              onClick={() => void loadDocuments()}
              aria-label="Refresh library"
              title="Refresh library"
            >
              ↻
            </button>
          </div>

          <div className="library-meta">
            <span>{total.toLocaleString()} sources</span>
            {status !== "all" && (
              <span>{statusCounts[status] ?? documents.length} shown</span>
            )}
          </div>

          {loading ? (
            <div className="document-loading">
              <LoadingBlock lines={4} />
              <LoadingBlock lines={4} />
              <LoadingBlock lines={4} />
            </div>
          ) : error ? (
            <ErrorNotice
              title="The library could not be loaded"
              message={error}
              onRetry={() => void loadDocuments()}
            />
          ) : documents.length === 0 ? (
            <EmptyState
              eyebrow={query || status !== "all" ? "No matches" : "Empty library"}
              title={
                query || status !== "all"
                  ? "No sources fit this view."
                  : "Your research graph starts with one source."
              }
              description={
                query || status !== "all"
                  ? "Try a broader search or clear the status filter."
                  : "Import a paper, report, or technical article to begin building traceable knowledge."
              }
              action={
                query || status !== "all" ? (
                  <button
                    className="secondary-button"
                    type="button"
                    onClick={() => {
                      setQuery("");
                      setStatus("all");
                    }}
                  >
                    Clear filters
                  </button>
                ) : (
                  <button className="primary-button" type="button" onClick={onOpenImport}>
                    Import a source
                  </button>
                )
              }
            />
          ) : (
            <div className="document-list">
              <div className="document-row document-header" aria-hidden="true">
                <span>Source</span>
                <span>Status</span>
                <span>Imported</span>
                <span />
              </div>
              {documents.map((document) => (
                <button
                  className={`document-row ${
                    selectedId === document.id ? "is-selected" : ""
                  }`}
                  type="button"
                  key={document.id}
                  onClick={() => onSelectDocument(document.id)}
                >
                  <span className="document-identity">
                    <SourceBadge type={document.sourceType} />
                    <span>
                      <strong>{document.title}</strong>
                      <small>
                        {document.authors?.slice(0, 2).join(", ") ||
                          document.sourceLabel}
                      </small>
                    </span>
                  </span>
                  <span>
                    <DocumentStatus status={document.status} />
                    {document.warning && <small>{document.warning}</small>}
                  </span>
                  <span>
                    {formatDate(document.importedAt)}
                    <small>Version {document.version}</small>
                  </span>
                  <span className="row-arrow" aria-hidden="true">
                    →
                  </span>
                </button>
              ))}
            </div>
          )}
        </div>

        <aside
          className={`document-detail ${selectedId ? "is-open" : ""}`}
          aria-label="Document details"
        >
          {!selectedId ? (
            <div className="detail-placeholder">
              <span aria-hidden="true">⌁</span>
              <strong>Select a source</strong>
              <p>Review its provenance, research objects, and processing history.</p>
            </div>
          ) : detailLoading ? (
            <LoadingBlock lines={8} />
          ) : detailError && !detail ? (
            <ErrorNotice title="Details unavailable" message={detailError} />
          ) : detail ? (
            <>
              <div className="detail-topline">
                <SourceBadge type={detail.sourceType} />
                <button
                  className="icon-button"
                  type="button"
                  aria-label="Close details"
                  onClick={() => {
                    onSelectDocument(undefined);
                    setDetail(undefined);
                  }}
                >
                  ×
                </button>
              </div>
              <h2>{detail.title}</h2>
              {detail.authors && detail.authors.length > 0 && (
                <p className="detail-authors">{detail.authors.join(", ")}</p>
              )}
              <div className="detail-status-line">
                <DocumentStatus status={detail.status} />
                <span>Version {detail.version}</span>
                {detail.pageCount && <span>{detail.pageCount} pages</span>}
              </div>

              {detail.warning && (
                <div className="detail-warning">
                  <strong>Processing note</strong>
                  <p>{detail.warning}</p>
                </div>
              )}
              {detail.abstract && (
                <section className="detail-section">
                  <h3>Summary</h3>
                  <p>{detail.abstract}</p>
                </section>
              )}

              <section className="detail-section">
                <h3>Research objects</h3>
                {detail.objectCounts.length > 0 ? (
                  <div className="count-grid">
                    {detail.objectCounts.map((item) => (
                      <div key={item.label}>
                        <strong>{item.count}</strong>
                        <span>{item.label}</span>
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className="muted-copy">
                    Object counts will appear after extraction is published.
                  </p>
                )}
                {detail.researchObjects.length > 0 && (
                  <div className="object-list">
                    {detail.researchObjects.slice(0, 8).map((object) => (
                      <div key={object.id}>
                        <span>{object.type}</span>
                        <strong>{object.name}</strong>
                        {object.description && <p>{object.description}</p>}
                      </div>
                    ))}
                  </div>
                )}
              </section>

              <section className="detail-section metadata-list">
                <h3>Source record</h3>
                <dl>
                  <div>
                    <dt>Imported</dt>
                    <dd>{formatDate(detail.importedAt)}</dd>
                  </div>
                  <div>
                    <dt>Source</dt>
                    <dd>{detail.sourceLabel}</dd>
                  </div>
                  {detail.contentHash && (
                    <div>
                      <dt>Fingerprint</dt>
                      <dd title={detail.contentHash}>
                        {detail.contentHash.slice(0, 12)}…
                      </dd>
                    </div>
                  )}
                  {detail.lastRun?.model && (
                    <div>
                      <dt>Extraction model</dt>
                      <dd>{detail.lastRun.model}</dd>
                    </div>
                  )}
                </dl>
              </section>

              {detailError && <ErrorNotice title="Action failed" message={detailError} />}

              <div className="detail-actions">
                <button
                  className="secondary-button"
                  type="button"
                  disabled={Boolean(action)}
                  onClick={() => void handleReprocess()}
                >
                  {action === "reprocess" ? (
                    <Spinner label="Starting" />
                  ) : (
                    "Reprocess"
                  )}
                </button>
                {confirmDelete ? (
                  <div className="confirm-actions">
                    <span>Remove this source?</span>
                    <button
                      className="danger-button"
                      type="button"
                      disabled={Boolean(action)}
                      onClick={() => void handleDelete()}
                    >
                      {action === "delete" ? "Removing…" : "Confirm"}
                    </button>
                    <button
                      className="text-button"
                      type="button"
                      onClick={() => setConfirmDelete(false)}
                    >
                      Cancel
                    </button>
                  </div>
                ) : (
                  <button
                    className="text-button danger-text"
                    type="button"
                    onClick={() => setConfirmDelete(true)}
                  >
                    Remove
                  </button>
                )}
              </div>
            </>
          ) : null}
        </aside>
      </section>
    </div>
  );
}
