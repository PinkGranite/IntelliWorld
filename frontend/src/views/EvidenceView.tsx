import { useEffect, useMemo, useRef, useState } from "react";
import { api, getErrorMessage } from "../api/client";
import { ErrorNotice, LoadingBlock, SourceBadge } from "../components/ui";
import type { EvidenceDetail } from "../types";
import { formatDate, relationLabel } from "../utils/format";

interface EvidenceViewProps {
  evidenceId: string;
  assertionId?: string;
  onClose: () => void;
}

export function EvidenceView({
  evidenceId,
  assertionId,
  onClose,
}: EvidenceViewProps) {
  const [evidence, setEvidence] = useState<EvidenceDetail>();
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [modal, setModal] = useState(() =>
    window.matchMedia("(max-width: 1050px)").matches,
  );
  const inspectorRef = useRef<HTMLElement>(null);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError("");
    api
      .getEvidence(evidenceId, assertionId)
      .then((result) => {
        if (!cancelled) setEvidence(result);
      })
      .catch((loadError: unknown) => {
        if (!cancelled) setError(getErrorMessage(loadError));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [assertionId, evidenceId]);

  useEffect(() => {
    const media = window.matchMedia("(max-width: 1050px)");
    const handleChange = () => setModal(media.matches);
    handleChange();
    media.addEventListener("change", handleChange);
    return () => media.removeEventListener("change", handleChange);
  }, []);

  useEffect(() => {
    const handleKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        onClose();
        return;
      }
      if (
        event.key !== "Tab" ||
        !modal ||
        !inspectorRef.current
      ) {
        return;
      }
      const controls = Array.from(
        inspectorRef.current.querySelectorAll<HTMLElement>(
          'a[href], button:not([disabled]), summary, [tabindex]:not([tabindex="-1"])',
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
  }, [modal, onClose]);

  const sourceHref = useMemo(() => {
    if (!evidence?.sourceUrl) return undefined;
    if (evidence.sourceType === "pdf" && evidence.page) {
      return `${evidence.sourceUrl}#page=${evidence.page}`;
    }
    return evidence.sourceUrl;
  }, [evidence]);

  return (
    <>
      {modal && (
        <button
          className="inspector-scrim"
          type="button"
          aria-label="Close evidence inspector"
          onClick={onClose}
        />
      )}
      <aside
        ref={inspectorRef}
        className="evidence-inspector"
        role="dialog"
        aria-modal={modal}
        aria-labelledby="evidence-inspector-title"
      >
        <header className="inspector-header">
          <div>
            <span className="eyebrow">Evidence inspector</span>
            <h2 id="evidence-inspector-title">
              {evidence?.documentTitle ?? "Tracing this citation"}
            </h2>
          </div>
          <button
            className="icon-button"
            type="button"
            onClick={onClose}
            aria-label="Close evidence inspector"
            autoFocus={modal}
          >
            ×
          </button>
        </header>

        <div className="inspector-content">
          {loading ? (
            <LoadingBlock lines={10} />
          ) : error ? (
            <ErrorNotice
              title="This evidence record could not be loaded"
              message={error}
            />
          ) : evidence ? (
            <>
              <section className="inspector-source-card">
                <div className="evidence-kicker">
                  <SourceBadge type={evidence.sourceType} />
                  <span>Version {evidence.documentVersion}</span>
                </div>
                <div className="source-location">
                  <div>
                    <strong>{evidence.locationLabel}</strong>
                    {evidence.section &&
                      evidence.section !== evidence.locationLabel && (
                        <span>{evidence.section}</span>
                      )}
                  </div>
                  {sourceHref && (
                    <a href={sourceHref} target="_blank" rel="noreferrer">
                      Open full source ↗
                    </a>
                  )}
                </div>
                {evidence.contextBefore && (
                  <p className="source-context">{evidence.contextBefore}</p>
                )}
                <blockquote>
                  <span className="quote-mark" aria-hidden="true">
                    “
                  </span>
                  <p>{evidence.excerpt}</p>
                  <cite>
                    {evidence.documentTitle}, {evidence.locationLabel}
                  </cite>
                </blockquote>
                {evidence.contextAfter && (
                  <p className="source-context">{evidence.contextAfter}</p>
                )}
              </section>

              <section className="inspector-trace">
                <span className="eyebrow">Graph path</span>
                <h3>Relationship trail</h3>
                {evidence.path.length === 0 ? (
                  <p className="quiet-copy">No multi-node path was required.</p>
                ) : (
                  <ol className="path-list">
                    {evidence.path.map((step, index) => (
                      <li key={step.id}>
                        <span className="path-number">{index + 1}</span>
                        <div className="path-step">
                          <strong>{step.from}</strong>
                          <span>
                            <i aria-hidden="true">→</i>{" "}
                            {relationLabel(step.relation)}
                          </span>
                          <strong>{step.to}</strong>
                        </div>
                      </li>
                    ))}
                  </ol>
                )}
              </section>

              <details className="audit-details">
                <summary>
                  <span>
                    <span className="eyebrow">Audit record</span>
                    <strong>How this evidence was produced</strong>
                  </span>
                  <span aria-hidden="true">＋</span>
                </summary>
                <dl>
                  <div>
                    <dt>Evidence ID</dt>
                    <dd>{evidence.id}</dd>
                  </div>
                  <div>
                    <dt>Document ID</dt>
                    <dd>{evidence.documentId}</dd>
                  </div>
                  {evidence.audit.provider && (
                    <div>
                      <dt>Provider</dt>
                      <dd>{evidence.audit.provider}</dd>
                    </div>
                  )}
                  {evidence.audit.model && (
                    <div>
                      <dt>Model</dt>
                      <dd>{evidence.audit.model}</dd>
                    </div>
                  )}
                  {evidence.audit.promptVersion && (
                    <div>
                      <dt>Prompt version</dt>
                      <dd>{evidence.audit.promptVersion}</dd>
                    </div>
                  )}
                  {evidence.audit.schemaVersion && (
                    <div>
                      <dt>Schema version</dt>
                      <dd>{evidence.audit.schemaVersion}</dd>
                    </div>
                  )}
                  {evidence.audit.generatedAt && (
                    <div>
                      <dt>Recorded</dt>
                      <dd>{formatDate(evidence.audit.generatedAt)}</dd>
                    </div>
                  )}
                </dl>
              </details>
            </>
          ) : null}
        </div>
      </aside>
    </>
  );
}
