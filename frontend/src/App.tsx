import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api } from "./api/client";
import {
  parseHash,
  serializeHash,
  type WorkspaceRoute,
} from "./routing/hashState";
import {
  batchAttentionCount,
  isBatchActive,
  replaceBatch,
  WorkspaceScrollStore,
} from "./state/workspaceData";
import {
  readPreferences,
  writePreferences,
  type WorkspacePreferences,
} from "./state/preferences";
import type { CitationRef, ImportBatch, ViewId } from "./types";
import { AskView } from "./views/AskView";
import { EvidenceView } from "./views/EvidenceView";
import { ImportView } from "./views/ImportView";
import { LibraryView } from "./views/LibraryView";
import { ResearchMemoryView } from "./views/ResearchMemoryView";
import { SettingsView } from "./views/SettingsView";

const WORKSPACES: Array<{
  id: ViewId;
  label: string;
}> = [
  { id: "ask", label: "Ask" },
  { id: "memory", label: "Research memory" },
  { id: "library", label: "Knowledge base" },
];

export default function App() {
  const [route, setRoute] = useState<WorkspaceRoute>(parseHash);
  const [batches, setBatches] = useState<ImportBatch[]>([]);
  const [batchError, setBatchError] = useState("");
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [preferences, setPreferences] = useState(readPreferences);
  const scrollStore = useRef(new WorkspaceScrollStore());
  const evidenceReturnFocus = useRef<HTMLElement | null>(null);
  const importReturnFocus = useRef<HTMLElement | null>(null);
  const settingsReturnFocus = useRef<HTMLElement | null>(null);

  const navigate = useCallback((next: WorkspaceRoute, replace = false) => {
    const nextHash = serializeHash(next);
    if (replace) {
      window.history.replaceState(null, "", nextHash);
      setRoute(next);
    } else if (window.location.hash === nextHash) {
      setRoute(next);
    } else {
      window.location.hash = nextHash;
    }
  }, []);

  useEffect(() => {
    const onHashChange = () => {
      setRoute(parseHash());
    };
    window.addEventListener("hashchange", onHashChange);
    if (!window.location.hash) navigate({ workspace: "ask" }, true);
    return () => window.removeEventListener("hashchange", onHashChange);
  }, [navigate]);

  useEffect(() => {
    writePreferences(preferences);
  }, [preferences]);

  const refreshBatches = useCallback(async () => {
    try {
      setBatches(await api.getImportBatches());
      setBatchError("");
    } catch (error) {
      setBatchError(error instanceof Error ? error.message : "Batch status unavailable.");
    }
  }, []);

  useEffect(() => {
    void refreshBatches();
  }, [refreshBatches]);

  useEffect(() => {
    if (!batches.some(isBatchActive)) return;
    const interval = window.setInterval(() => void refreshBatches(), 2_000);
    return () => window.clearInterval(interval);
  }, [batches, refreshBatches]);

  const openWorkspace = useCallback(
    (workspace: ViewId) => {
      if (workspace === "ask") {
        navigate({
          workspace,
          sessionId: route.sessionId,
          turnId: route.turnId,
        });
      } else {
        navigate({ workspace });
      }
    },
    [navigate, route.sessionId, route.turnId],
  );

  const openEvidence = useCallback(
    (citation: CitationRef, turnId?: string) => {
      const scrollKey = route.sessionId ?? "ask";
      scrollStore.current.save(scrollKey, window.scrollY);
      evidenceReturnFocus.current =
        document.activeElement instanceof HTMLElement
          ? document.activeElement
          : null;
      navigate({
        workspace: "ask",
        sessionId: route.sessionId,
        turnId: turnId ?? route.turnId,
        evidenceId: citation.evidenceId,
        assertionId: citation.assertionId,
      });
    },
    [navigate, route.sessionId, route.turnId],
  );

  const closeEvidence = useCallback(() => {
    const scrollKey = route.sessionId ?? "ask";
    navigate({
      workspace: "ask",
      sessionId: route.sessionId,
      turnId: route.turnId,
    });
    window.setTimeout(() => {
      const position = scrollStore.current.read(scrollKey);
      if (position !== undefined) window.scrollTo({ top: position });
      evidenceReturnFocus.current?.focus({ preventScroll: true });
      evidenceReturnFocus.current = null;
    }, 0);
  }, [navigate, route.sessionId, route.turnId]);

  const openImport = useCallback(() => {
    importReturnFocus.current =
      document.activeElement instanceof HTMLElement
        ? document.activeElement
        : null;
    navigate({
      workspace: "library",
      documentId: route.documentId,
      importOpen: true,
    });
  }, [navigate, route.documentId]);

  const closeImport = useCallback(() => {
    navigate({
      workspace: "library",
      documentId: route.documentId,
    });
    window.setTimeout(() => {
      importReturnFocus.current?.focus({ preventScroll: true });
      importReturnFocus.current = null;
    }, 0);
  }, [navigate, route.documentId]);

  const attentionCount = useMemo(
    () => batchAttentionCount(batches),
    [batches],
  );

  const updatePreferences = useCallback((next: WorkspacePreferences) => {
    setPreferences(next);
  }, []);

  const openSettings = useCallback(() => {
    settingsReturnFocus.current =
      document.activeElement instanceof HTMLElement
        ? document.activeElement
        : null;
    setSettingsOpen(true);
  }, []);

  const closeSettings = useCallback(() => {
    setSettingsOpen(false);
    window.setTimeout(() => {
      settingsReturnFocus.current?.focus({ preventScroll: true });
      settingsReturnFocus.current = null;
    }, 0);
  }, []);

  return (
    <div
      className={`app-shell ${route.evidenceId ? "has-evidence-inspector" : ""} ${preferences.compactLayout ? "compact-layout" : ""}`}
    >
      <a className="skip-link" href="#main-content">
        Skip to content
      </a>
      <header className="topbar">
        <div className="topbar-inner">
          <div className="brand">
            <button type="button" onClick={() => openWorkspace("ask")} aria-label="Home">
              <span className="brand-mark" aria-hidden="true">
                <i />
                <i />
                <i />
              </span>
              <span>
                <strong>IntelliWorld</strong>
                <small>Research workspace</small>
              </span>
            </button>
          </div>

          <nav className="primary-nav" aria-label="Primary navigation">
            {WORKSPACES.map((item) => (
              <button
                type="button"
                className={route.workspace === item.id ? "active" : ""}
                aria-current={route.workspace === item.id ? "page" : undefined}
                onClick={() => openWorkspace(item.id)}
                key={item.id}
              >
                <strong>{item.label}</strong>
                {item.id === "library" && attentionCount > 0 && (
                  <em className="nav-count" aria-label={`${attentionCount} import updates`}>
                    {attentionCount}
                  </em>
                )}
              </button>
            ))}
          </nav>

          <div className="topbar-actions">
            <div
              className="topbar-status"
              title={
                batchError ||
                (batches.some(isBatchActive)
                  ? "Imports continue while you work"
                  : "Evidence remains source-linked")
              }
            >
              <span className="system-dot" aria-hidden="true" />
              <span>
                {batches.some(isBatchActive) ? "Imports running" : "Ready"}
              </span>
            </div>
            <button
              className="settings-button"
              type="button"
              aria-label="Open settings"
              aria-haspopup="dialog"
              aria-expanded={settingsOpen}
              onClick={openSettings}
            >
              <span className="settings-icon" aria-hidden="true">⚙</span>
              <span>Settings</span>
            </button>
          </div>
        </div>
      </header>

      <div className="workspace">
        <main id="main-content">
          {route.workspace === "ask" && (
            <AskView
              sessionId={route.sessionId}
              focusedTurnId={route.turnId}
              includeModelPrior={preferences.includeModelPrior}
              onIncludeModelPriorChange={(includeModelPrior) =>
                setPreferences((current) => ({ ...current, includeModelPrior }))
              }
              onSessionChange={(sessionId, turnId) =>
                navigate({ workspace: "ask", sessionId, turnId })
              }
              onOpenEvidence={openEvidence}
            />
          )}
          {route.workspace === "memory" && (
            <ResearchMemoryView
              selectedTopicId={route.topicId}
              onOpenTopic={(topicId) =>
                navigate({ workspace: "memory", topicId })
              }
              onOpenTurn={(sessionId, turnId) =>
                navigate({ workspace: "ask", sessionId, turnId })
              }
            />
          )}
          {route.workspace === "library" && (
            <LibraryView
              selectedDocumentId={route.documentId}
              batches={batches}
              onSelectDocument={(documentId) =>
                navigate({
                  workspace: "library",
                  documentId,
                  importOpen: route.importOpen,
                })
              }
              onOpenImport={openImport}
              onJobCreated={() => void refreshBatches()}
            />
          )}
        </main>

        <footer className="site-footer">
          <span>IntelliWorld</span>
          <p>Grounded does not mean infallible. It means inspectable.</p>
        </footer>
      </div>

      {route.workspace === "library" && route.importOpen && (
        <ImportView
          batches={batches}
          onClose={closeImport}
          onBatchCreated={(batch) => setBatches((current) => replaceBatch(current, batch))}
          onRetry={async (itemId) => {
            const batch = await api.retryImportBatchItem(itemId);
            setBatches((current) => replaceBatch(current, batch));
          }}
        />
      )}

      {route.workspace === "ask" && route.evidenceId && (
        <EvidenceView
          evidenceId={route.evidenceId}
          assertionId={route.assertionId}
          onClose={closeEvidence}
        />
      )}

      {settingsOpen && (
        <SettingsView
          preferences={preferences}
          onChange={updatePreferences}
          onClose={closeSettings}
        />
      )}
    </div>
  );
}
