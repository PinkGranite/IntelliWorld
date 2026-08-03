import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, getErrorMessage } from "../api/client";
import { ErrorNotice, Spinner } from "../components/ui";
import type { ActiveConfiguration, StageConfiguration } from "../types";
import {
  DEFAULT_PREFERENCES,
  type WorkspacePreferences,
} from "../state/preferences";

interface SettingsViewProps {
  preferences: WorkspacePreferences;
  onChange: (preferences: WorkspacePreferences) => void;
  onClose: () => void;
}

const STAGE_ORDER = [
  "extraction",
  "resolution",
  "summarization",
  "embedding",
  "query_planning",
  "answer",
  "citation_audit",
  "research_memory",
];

const GENERATION_PROVIDERS = ["openrouter", "anthropic", "mock"];
const EMBEDDING_PROVIDERS = ["openrouter", "voyage", "mock"];

export function SettingsView({
  preferences,
  onChange,
  onClose,
}: SettingsViewProps) {
  const [configuration, setConfiguration] = useState<ActiveConfiguration>();
  const [draftModels, setDraftModels] = useState<
    ActiveConfiguration["models"]
  >({});
  const [expandedStage, setExpandedStage] = useState("extraction");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [restoring, setRestoring] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const closeButton = useRef<HTMLButtonElement>(null);

  const applyConfiguration = useCallback((next: ActiveConfiguration) => {
    setConfiguration(next);
    setDraftModels(structuredClone(next.models));
  }, []);

  const loadConfiguration = useCallback(() => {
    setLoading(true);
    setError("");
    api
      .getActiveConfiguration()
      .then(applyConfiguration)
      .catch((loadError: unknown) => setError(getErrorMessage(loadError)))
      .finally(() => setLoading(false));
  }, [applyConfiguration]);

  useEffect(() => {
    closeButton.current?.focus();
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [onClose]);

  useEffect(() => {
    loadConfiguration();
  }, [loadConfiguration]);

  const update = (change: Partial<WorkspacePreferences>) => {
    onChange({ ...preferences, ...change });
  };

  const stages = useMemo(
    () =>
      Object.entries(draftModels).sort(
        ([left], [right]) =>
          stageIndex(left) - stageIndex(right) || left.localeCompare(right),
      ),
    [draftModels],
  );
  const modelsChanged = Boolean(
    configuration &&
      JSON.stringify(configuration.models) !== JSON.stringify(draftModels),
  );
  const modelsValid = stages.every(
    ([, model]) =>
      model.provider.trim() &&
      model.model.trim() &&
      model.maxTokens >= 64 &&
      model.timeoutSeconds >= 1 &&
      model.maxRetries >= 0,
  );

  const updateStage = (stage: string, change: Partial<StageConfiguration>) => {
    setDraftModels((current) => ({
      ...current,
      [stage]: { ...current[stage], ...change },
    }));
    setNotice("");
  };

  const saveModels = async () => {
    setSaving(true);
    setError("");
    setNotice("");
    try {
      applyConfiguration(await api.updateModelConfiguration(draftModels));
      setNotice(
        "Saved. New questions and newly claimed imports will use this pipeline.",
      );
    } catch (saveError) {
      setError(getErrorMessage(saveError));
    } finally {
      setSaving(false);
    }
  };

  const restoreModels = async () => {
    setRestoring(true);
    setError("");
    setNotice("");
    try {
      applyConfiguration(await api.resetModelConfiguration());
      setNotice("Server model defaults restored.");
    } catch (restoreError) {
      setError(getErrorMessage(restoreError));
    } finally {
      setRestoring(false);
    }
  };

  return (
    <>
      <button
        className="settings-scrim"
        type="button"
        aria-label="Close settings"
        onClick={onClose}
      />
      <aside
        className="settings-panel"
        role="dialog"
        aria-modal="true"
        aria-labelledby="settings-title"
      >
        <header className="settings-header">
          <div>
            <span className="eyebrow">Workspace</span>
            <h2 id="settings-title">Settings</h2>
          </div>
          <button
            ref={closeButton}
            className="icon-button"
            type="button"
            aria-label="Close settings"
            onClick={onClose}
          >
            ×
          </button>
        </header>

        <div className="settings-content">
          <section className="settings-section">
            <div className="settings-section-heading">
              <span className="settings-section-icon" aria-hidden="true">A</span>
              <div>
                <h3>Answer preferences</h3>
                <p>Defaults remain editable for every question.</p>
              </div>
            </div>
            <label className="settings-toggle-row">
              <span>
                <strong>Include model background</strong>
                <small>Keep supplements clearly separated from graph evidence.</small>
              </span>
              <input
                type="checkbox"
                checked={preferences.includeModelPrior}
                onChange={(event) =>
                  update({ includeModelPrior: event.target.checked })
                }
              />
            </label>
          </section>

          <section className="settings-section">
            <div className="settings-section-heading">
              <span className="settings-section-icon" aria-hidden="true">↕</span>
              <div>
                <h3>Display</h3>
                <p>Choose how much information fits on screen.</p>
              </div>
            </div>
            <label className="settings-toggle-row">
              <span>
                <strong>Compact layout</strong>
                <small>Reduce spacing while preserving all evidence and controls.</small>
              </span>
              <input
                type="checkbox"
                checked={preferences.compactLayout}
                onChange={(event) => update({ compactLayout: event.target.checked })}
              />
            </label>
          </section>

          <section className="settings-section model-settings">
            <div className="settings-section-heading">
              <span className="settings-section-icon" aria-hidden="true">◇</span>
              <div>
                <div className="settings-title-row">
                  <h3>Model pipeline</h3>
                  {configuration?.modelOverridesActive && (
                    <span className="override-badge">Customized</span>
                  )}
                </div>
                <p>Choose a provider and model independently for every stage.</p>
              </div>
            </div>
            {loading && <Spinner label="Loading active configuration" />}
            {error && (
              <ErrorNotice
                title="Model configuration needs attention"
                message={error}
                onRetry={loading ? undefined : loadConfiguration}
              />
            )}
            {!loading && (
              <div className="model-stage-list">
                {stages.map(([stage, model]) => {
                  const expanded = expandedStage === stage;
                  return (
                    <div className={`model-stage-editor ${expanded ? "is-open" : ""}`} key={stage}>
                      <button
                        className="model-stage-summary"
                        type="button"
                        aria-expanded={expanded}
                        onClick={() => setExpandedStage(expanded ? "" : stage)}
                      >
                        <span>
                          <strong>{formatStage(stage)}</strong>
                          <small title={model.model}>{model.model}</small>
                        </span>
                        <span className="provider-badge">{model.provider}</span>
                        <span className="stage-chevron" aria-hidden="true">⌄</span>
                      </button>
                      {expanded && (
                        <div className="model-stage-fields">
                          <label>
                            <span>Provider</span>
                            <select
                              aria-label={`${formatStage(stage)} provider`}
                              value={model.provider}
                              onChange={(event) =>
                                updateStage(stage, { provider: event.target.value })
                              }
                            >
                              {(stage === "embedding"
                                ? EMBEDDING_PROVIDERS
                                : GENERATION_PROVIDERS
                              ).map((provider) => (
                                <option value={provider} key={provider}>
                                  {provider}
                                </option>
                              ))}
                            </select>
                          </label>
                          <label className="model-name-field">
                            <span>Model</span>
                            <input
                              aria-label={`${formatStage(stage)} model`}
                              value={model.model}
                              onChange={(event) =>
                                updateStage(stage, { model: event.target.value })
                              }
                            />
                          </label>
                          {stage === "embedding" ? (
                            <label>
                              <span>Dimension</span>
                              <input
                                type="number"
                                min="1"
                                max="65536"
                                aria-label="Embedding dimension"
                                value={model.dimension ?? ""}
                                onChange={(event) =>
                                  updateStage(stage, {
                                    dimension: Number(event.target.value) || undefined,
                                  })
                                }
                              />
                            </label>
                          ) : (
                            <>
                              <label>
                                <span>Temperature</span>
                                <input
                                  type="number"
                                  min="0"
                                  max="2"
                                  step="0.1"
                                  aria-label={`${formatStage(stage)} temperature`}
                                  value={model.temperature}
                                  onChange={(event) =>
                                    updateStage(stage, {
                                      temperature: Number(event.target.value),
                                    })
                                  }
                                />
                              </label>
                              <label>
                                <span>Max tokens</span>
                                <input
                                  type="number"
                                  min="64"
                                  max="131072"
                                  step="64"
                                  aria-label={`${formatStage(stage)} max tokens`}
                                  value={model.maxTokens}
                                  onChange={(event) =>
                                    updateStage(stage, {
                                      maxTokens: Number(event.target.value),
                                    })
                                  }
                                />
                              </label>
                            </>
                          )}
                          <label>
                            <span>Timeout (seconds)</span>
                            <input
                              type="number"
                              min="1"
                              max="900"
                              aria-label={`${formatStage(stage)} timeout`}
                              value={model.timeoutSeconds}
                              onChange={(event) =>
                                updateStage(stage, {
                                  timeoutSeconds: Number(event.target.value),
                                })
                              }
                            />
                          </label>
                          <label>
                            <span>Retries</span>
                            <input
                              type="number"
                              min="0"
                              max="10"
                              aria-label={`${formatStage(stage)} retries`}
                              value={model.maxRetries}
                              onChange={(event) =>
                                updateStage(stage, {
                                  maxRetries: Number(event.target.value),
                                })
                              }
                            />
                          </label>
                          {stage === "embedding" && (
                            <p className="model-field-warning">
                              Changing the embedding model or dimension requires reprocessing
                              existing materials for consistent retrieval.
                            </p>
                          )}
                          {stage === "research_memory" && (
                            <p className="model-field-warning">
                              This route is reserved for future synthesis. Current research
                              memory remains deterministic and does not call this model.
                            </p>
                          )}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
            {notice && <p className="settings-success" role="status">{notice}</p>}
            <div className="model-settings-actions">
              <button
                className="text-button"
                type="button"
                disabled={restoring || !configuration?.modelOverridesActive}
                onClick={() => void restoreModels()}
              >
                {restoring ? "Restoring…" : "Restore server defaults"}
              </button>
              <button
                className="primary-button"
                type="button"
                disabled={saving || !modelsChanged || !modelsValid}
                onClick={() => void saveModels()}
              >
                {saving ? "Saving…" : "Save model changes"}
              </button>
            </div>
            <p className="settings-note">
              API keys remain server-side. Saved changes apply to the next question
              and the next import claimed by the worker.
            </p>
          </section>
        </div>

        <footer className="settings-footer">
          <button
            className="text-button"
            type="button"
            onClick={() => onChange(DEFAULT_PREFERENCES)}
          >
            Reset interface preferences
          </button>
          <button className="primary-button" type="button" onClick={onClose}>
            Done
          </button>
        </footer>
      </aside>
    </>
  );
}

function stageIndex(stage: string): number {
  const index = STAGE_ORDER.indexOf(stage);
  return index === -1 ? STAGE_ORDER.length : index;
}

function formatStage(stage: string): string {
  return stage
    .split("_")
    .map((word) => word[0]?.toUpperCase() + word.slice(1))
    .join(" ");
}
