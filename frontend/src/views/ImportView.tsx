import {
  type ChangeEvent,
  type DragEvent,
  type FormEvent,
  useEffect,
  useRef,
  useState,
} from "react";
import { api, getErrorMessage } from "../api/client";
import {
  ErrorNotice,
  JobStatus,
  Spinner,
  StageMarker,
} from "../components/ui";
import type { ImportBatch } from "../types";
import { formatDate } from "../utils/format";

interface ImportViewProps {
  batches: ImportBatch[];
  onClose: () => void;
  onBatchCreated: (batch: ImportBatch) => void;
  onRetry: (itemId: string) => Promise<void>;
}

const ACCEPTED_EXTENSIONS = [".pdf", ".md", ".markdown", ".txt"];

export function ImportView({
  batches,
  onClose,
  onBatchCreated,
  onRetry,
}: ImportViewProps) {
  const [files, setFiles] = useState<File[]>([]);
  const [urls, setUrls] = useState("");
  const [dragging, setDragging] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [retryingId, setRetryingId] = useState<string>();
  const [error, setError] = useState("");
  const fileInputRef = useRef<HTMLInputElement>(null);
  const drawerRef = useRef<HTMLElement>(null);

  useEffect(() => {
    const handleKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        onClose();
        return;
      }
      if (event.key !== "Tab" || !drawerRef.current) return;
      const controls = Array.from(
        drawerRef.current.querySelectorAll<HTMLElement>(
          'a[href], button:not([disabled]), input:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
        ),
      );
      if (controls.length === 0) return;
      const first = controls[0];
      const last = controls[controls.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };
    window.addEventListener("keydown", handleKey);
    return () => window.removeEventListener("keydown", handleKey);
  }, [onClose]);

  const addFiles = (nextFiles: File[]) => {
    const accepted: File[] = [];
    const errors: string[] = [];
    nextFiles.forEach((file) => {
      const extension = `.${file.name.split(".").pop()?.toLowerCase() ?? ""}`;
      if (!ACCEPTED_EXTENSIONS.includes(extension)) {
        errors.push(`${file.name}: unsupported file type`);
      } else if (file.size > 50 * 1024 * 1024) {
        errors.push(`${file.name}: larger than 50 MB`);
      } else {
        accepted.push(file);
      }
    });
    setFiles((current) => {
      const existing = new Set(current.map((file) => `${file.name}:${file.size}`));
      return [
        ...current,
        ...accepted.filter((file) => !existing.has(`${file.name}:${file.size}`)),
      ];
    });
    setError(errors.join(". "));
  };

  const handleDrop = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    setDragging(false);
    addFiles(Array.from(event.dataTransfer.files));
  };

  const handleFileChange = (event: ChangeEvent<HTMLInputElement>) => {
    addFiles(Array.from(event.target.files ?? []));
  };

  const parsedUrls = () =>
    urls
      .split(/\r?\n/)
      .map((url) => url.trim())
      .filter(Boolean);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setError("");
    const urlList = parsedUrls();
    if (files.length === 0 && urlList.length === 0) {
      setError("Add at least one local file or public URL.");
      return;
    }
    for (const url of urlList) {
      try {
        const parsed = new URL(url);
        if (!["http:", "https:"].includes(parsed.protocol)) throw new Error();
      } catch {
        setError(`Enter a complete HTTP or HTTPS URL: ${url}`);
        return;
      }
    }
    setSubmitting(true);
    try {
      const batch = await api.createImportBatch(files, urlList);
      onBatchCreated(batch);
      setFiles([]);
      setUrls("");
      if (fileInputRef.current) fileInputRef.current.value = "";
    } catch (submitError) {
      setError(getErrorMessage(submitError));
    } finally {
      setSubmitting(false);
    }
  };

  const retry = async (itemId: string) => {
    setRetryingId(itemId);
    setError("");
    try {
      await onRetry(itemId);
    } catch (retryError) {
      setError(getErrorMessage(retryError));
    } finally {
      setRetryingId(undefined);
    }
  };

  return (
    <>
      <button
        className="panel-scrim"
        type="button"
        aria-label="Close import panel"
        onClick={onClose}
      />
      <aside
        ref={drawerRef}
        className="import-drawer"
        role="dialog"
        aria-modal="true"
        aria-labelledby="import-drawer-title"
      >
        <header className="drawer-header">
          <div>
            <span className="eyebrow">Knowledge base</span>
            <h2 id="import-drawer-title">Add research sources</h2>
            <p>
              Start a batch, then continue asking questions while it runs.
            </p>
          </div>
          <button
            className="icon-button"
            type="button"
            onClick={onClose}
            aria-label="Close import panel"
            autoFocus
          >
            ×
          </button>
        </header>

        <div className="drawer-scroll">
          <form className="batch-import-form" onSubmit={submit}>
            <div
              className={`drop-zone compact ${dragging ? "is-dragging" : ""}`}
              onDragEnter={(event) => {
                event.preventDefault();
                setDragging(true);
              }}
              onDragOver={(event) => event.preventDefault()}
              onDragLeave={() => setDragging(false)}
              onDrop={handleDrop}
              onClick={() => fileInputRef.current?.click()}
              onKeyDown={(event) => {
                if (event.key === "Enter" || event.key === " ") {
                  event.preventDefault();
                  fileInputRef.current?.click();
                }
              }}
              role="button"
              tabIndex={0}
            >
              <input
                ref={fileInputRef}
                className="visually-hidden"
                type="file"
                multiple
                accept=".pdf,.md,.markdown,.txt,application/pdf,text/markdown,text/plain"
                onChange={handleFileChange}
              />
              <span className="upload-mark" aria-hidden="true">
                ↑
              </span>
              <strong>Drop several papers here</strong>
              <span>or choose files from your computer</span>
              <small>PDF, Markdown, or TXT · up to 50 MB each</small>
            </div>

            {files.length > 0 && (
              <div className="selected-source-list">
                {files.map((file) => (
                  <div key={`${file.name}:${file.size}`}>
                    <span>
                      <strong>{file.name}</strong>
                      <small>{formatFileSize(file.size)}</small>
                    </span>
                    <button
                      type="button"
                      aria-label={`Remove ${file.name}`}
                      onClick={() =>
                        setFiles((current) =>
                          current.filter((item) => item !== file),
                        )
                      }
                    >
                      ×
                    </button>
                  </div>
                ))}
              </div>
            )}

            <label className="field">
              <span>Public URLs — one per line</span>
              <textarea
                value={urls}
                onChange={(event) => setUrls(event.target.value)}
                placeholder={
                  "https://example.org/paper.pdf\nhttps://example.org/report"
                }
                rows={4}
              />
              <small>Each URL is imported independently within this batch.</small>
            </label>

            {error && <ErrorNotice title="Import needs attention" message={error} />}

            <div className="form-footer">
              <p>
                A source becomes available to QA only after its own Publish stage
                succeeds.
              </p>
              <button className="primary-button" type="submit" disabled={submitting}>
                {submitting ? <Spinner label="Creating batch" /> : "Start batch"}
              </button>
            </div>
          </form>

          <section className="drawer-batches" aria-labelledby="drawer-batches-title">
            <div className="section-heading">
              <div>
                <span className="eyebrow">Persistent background work</span>
                <h3 id="drawer-batches-title">Recent batches</h3>
              </div>
            </div>
            {batches.length === 0 ? (
              <div className="quiet-placeholder">
                <p>Batch progress will remain here after navigation or refresh.</p>
              </div>
            ) : (
              batches.map((batch) => (
                <article className="batch-card" key={batch.id}>
                  <header>
                    <div>
                      <strong>{batch.totalItems} sources</strong>
                      <time>{formatDate(batch.createdAt)}</time>
                    </div>
                    <span className={`batch-status batch-status-${batch.status}`}>
                      {batch.status}
                    </span>
                  </header>
                  <div className="batch-items">
                    {batch.items.map((item) => (
                      <div className="batch-item" key={item.id}>
                        <div className="batch-item-title">
                          <span>
                            <strong>{item.sourceLabel}</strong>
                            <small>{item.sourceType === "url" ? "Web URL" : "Local file"}</small>
                          </span>
                          <JobStatus status={item.status} />
                        </div>
                        {item.job && (
                          <div className="mini-stage-track">
                            {item.job.stages.map((stage) => (
                              <span key={stage.name} title={`${stage.label}: ${stage.status}`}>
                                <StageMarker status={stage.status} />
                                <small>{stage.label}</small>
                              </span>
                            ))}
                          </div>
                        )}
                        {(item.errorMessage || item.job?.message) && (
                          <p className="batch-item-error">
                            {item.errorMessage || item.job?.message}
                          </p>
                        )}
                        {item.status === "failed" && item.job && (
                          <button
                            className="text-button"
                            type="button"
                            disabled={retryingId === item.id}
                            onClick={() => void retry(item.id)}
                          >
                            {retryingId === item.id ? "Retrying…" : "Retry source"}
                          </button>
                        )}
                      </div>
                    ))}
                  </div>
                </article>
              ))
            )}
          </section>
        </div>
      </aside>
    </>
  );
}

function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}
