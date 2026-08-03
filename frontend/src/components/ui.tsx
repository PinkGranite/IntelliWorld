import type { PropsWithChildren, ReactNode } from "react";
import type {
  CitationRef,
  DocumentState,
  JobState,
  SourceType,
  StageState,
} from "../types";

export function Spinner({ label = "Loading" }: { label?: string }) {
  return (
    <span className="spinner-wrap" role="status">
      <span className="spinner" aria-hidden="true" />
      <span>{label}</span>
    </span>
  );
}

export function LoadingBlock({ lines = 3 }: { lines?: number }) {
  return (
    <div className="loading-block" aria-label="Loading content" aria-busy="true">
      {Array.from({ length: lines }, (_, index) => (
        <span
          className="skeleton-line"
          style={{ width: `${Math.max(48, 96 - index * 13)}%` }}
          key={index}
        />
      ))}
    </div>
  );
}

export function ErrorNotice({
  title = "Something went wrong",
  message,
  onRetry,
}: {
  title?: string;
  message: string;
  onRetry?: () => void;
}) {
  return (
    <div className="notice notice-error" role="alert">
      <span className="notice-mark" aria-hidden="true">
        !
      </span>
      <div>
        <strong>{title}</strong>
        <p>{message}</p>
      </div>
      {onRetry && (
        <button className="text-button" type="button" onClick={onRetry}>
          Try again
        </button>
      )}
    </div>
  );
}

export function InfoNotice({
  title,
  children,
  tone = "neutral",
}: PropsWithChildren<{
  title: string;
  tone?: "neutral" | "warning" | "success";
}>) {
  return (
    <div className={`notice notice-${tone}`}>
      <span className="notice-mark" aria-hidden="true">
        {tone === "warning" ? "!" : tone === "success" ? "✓" : "i"}
      </span>
      <div>
        <strong>{title}</strong>
        <div className="notice-content">{children}</div>
      </div>
    </div>
  );
}

export function EmptyState({
  eyebrow,
  title,
  description,
  action,
}: {
  eyebrow: string;
  title: string;
  description: string;
  action?: ReactNode;
}) {
  return (
    <div className="empty-state">
      <span className="eyebrow">{eyebrow}</span>
      <h3>{title}</h3>
      <p>{description}</p>
      {action && <div className="empty-action">{action}</div>}
    </div>
  );
}

export function SourceBadge({ type }: { type: SourceType }) {
  return <span className={`source-badge source-${type}`}>{type.toUpperCase()}</span>;
}

export function DocumentStatus({ status }: { status: DocumentState }) {
  const labels: Record<DocumentState, string> = {
    queued: "Queued",
    processing: "Processing",
    ready: "Ready",
    failed: "Failed",
    partial: "Needs review",
    removed: "Removed",
  };
  return <span className={`status status-${status}`}>{labels[status]}</span>;
}

export function JobStatus({ status }: { status: JobState }) {
  const labels: Record<JobState, string> = {
    queued: "Queued",
    running: "In progress",
    completed: "Published",
    failed: "Failed",
    duplicate: "Already in library",
    cancelled: "Cancelled",
  };
  return <span className={`status status-${status}`}>{labels[status]}</span>;
}

export function StageMarker({ status }: { status: StageState }) {
  return (
    <span className={`stage-marker stage-${status}`} aria-label={status}>
      {status === "completed" ? "✓" : status === "failed" ? "!" : ""}
    </span>
  );
}

export function CitationButtons({
  citations,
  onSelect,
}: {
  citations: CitationRef[];
  onSelect: (citation: CitationRef) => void;
}) {
  if (citations.length === 0) return null;
  return (
    <span className="citation-list" aria-label="Sources">
      {citations.map((citation, index) => (
        <button
          className="citation-button"
          type="button"
          onClick={() => onSelect(citation)}
          title={[citation.documentTitle, citation.location].filter(Boolean).join(" · ")}
          aria-label={`Open source ${citation.label || index + 1}`}
          key={`${citation.id}-${index}`}
        >
          {citation.label || index + 1}
        </button>
      ))}
    </span>
  );
}

export function PageHeader({
  eyebrow,
  title,
  description,
  actions,
}: {
  eyebrow: string;
  title: string;
  description: string;
  actions?: ReactNode;
}) {
  return (
    <header className="page-header">
      <div>
        <span className="eyebrow">{eyebrow}</span>
        <h1>{title}</h1>
        <p>{description}</p>
      </div>
      {actions && <div className="page-actions">{actions}</div>}
    </header>
  );
}
