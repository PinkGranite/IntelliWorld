import {
  type FormEvent,
  useCallback,
  useEffect,
  useRef,
  useState,
} from "react";
import { api, getErrorMessage } from "../api/client";
import {
  CitationButtons,
  ErrorNotice,
  InfoNotice,
  Spinner,
} from "../components/ui";
import type {
  CitationRef,
  MaterialSuggestion,
  QaAnswer,
  QaSearchHit,
  QaSessionSummary,
} from "../types";
import {
  activeMaterialMention,
  removeMaterialMention,
  type MaterialMention,
} from "../state/materialScope";
import { formatDate, relationLabel } from "../utils/format";

interface AskViewProps {
  sessionId?: string;
  focusedTurnId?: string;
  includeModelPrior: boolean;
  onIncludeModelPriorChange: (include: boolean) => void;
  onSessionChange: (sessionId?: string, turnId?: string) => void;
  onOpenEvidence: (citation: CitationRef, turnId?: string) => void;
}

const EXAMPLE_QUESTIONS = [
  "How do Graph RAG systems update their knowledge?",
  "Which methods are reported to improve multi-hop retrieval?",
  "Where do my sources disagree about entity resolution?",
];

export function AskView({
  sessionId,
  focusedTurnId,
  includeModelPrior,
  onIncludeModelPriorChange,
  onSessionChange,
  onOpenEvidence,
}: AskViewProps) {
  const [sessions, setSessions] = useState<QaSessionSummary[]>([]);
  const [turns, setTurns] = useState<QaAnswer[]>([]);
  const [question, setQuestion] = useState("");
  const [selectedMaterials, setSelectedMaterials] = useState<MaterialSuggestion[]>([]);
  const [materialMention, setMaterialMention] = useState<MaterialMention>();
  const [materialSuggestions, setMaterialSuggestions] = useState<MaterialSuggestion[]>([]);
  const [loadingMaterials, setLoadingMaterials] = useState(false);
  const [activeMaterialIndex, setActiveMaterialIndex] = useState(0);
  const [loadingSessions, setLoadingSessions] = useState(true);
  const [loadingTurns, setLoadingTurns] = useState(false);
  const [asking, setAsking] = useState(false);
  const [error, setError] = useState("");
  const [historyQuery, setHistoryQuery] = useState("");
  const [searchHits, setSearchHits] = useState<QaSearchHit[]>([]);
  const [searching, setSearching] = useState(false);
  const focusedOnce = useRef<string | undefined>(undefined);
  const questionRef = useRef<HTMLTextAreaElement>(null);
  const materialQuery = materialMention?.query;

  useEffect(() => {
    if (materialQuery === undefined) {
      setMaterialSuggestions([]);
      return;
    }
    let cancelled = false;
    setLoadingMaterials(true);
    const timer = window.setTimeout(() => {
      api
        .getQaMaterials(materialQuery, 12)
        .then((items) => {
          if (cancelled) return;
          const selectedIds = new Set(selectedMaterials.map((item) => item.documentId));
          setMaterialSuggestions(items.filter((item) => !selectedIds.has(item.documentId)));
          setActiveMaterialIndex(0);
        })
        .catch((loadError: unknown) => {
          if (!cancelled) setError(getErrorMessage(loadError));
        })
        .finally(() => {
          if (!cancelled) setLoadingMaterials(false);
        });
    }, 140);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [materialQuery, selectedMaterials]);

  const loadSessions = useCallback(async () => {
    try {
      const result = await api.getQaSessions();
      setSessions(result);
      if (!sessionId && result.length > 0) {
        onSessionChange(result[0].id);
      }
    } catch (loadError) {
      setError(getErrorMessage(loadError));
    } finally {
      setLoadingSessions(false);
    }
  }, [onSessionChange, sessionId]);

  useEffect(() => {
    void loadSessions();
  }, [loadSessions]);

  useEffect(() => {
    if (!sessionId) {
      setTurns([]);
      return;
    }
    let cancelled = false;
    setLoadingTurns(true);
    setError("");
    api
      .getQaSession(sessionId)
      .then((detail) => {
        if (!cancelled) setTurns(detail.turns);
      })
      .catch((loadError: unknown) => {
        if (!cancelled) setError(getErrorMessage(loadError));
      })
      .finally(() => {
        if (!cancelled) setLoadingTurns(false);
      });
    return () => {
      cancelled = true;
    };
  }, [sessionId]);

  useEffect(() => {
    if (!focusedTurnId || focusedOnce.current === focusedTurnId || loadingTurns) return;
    const element = document.querySelector<HTMLElement>(
      `[data-turn-id="${CSS.escape(focusedTurnId)}"]`,
    );
    if (element) {
      focusedOnce.current = focusedTurnId;
      element.scrollIntoView({ block: "start" });
      element.focus({ preventScroll: true });
    }
  }, [focusedTurnId, loadingTurns, turns]);

  const createSession = async () => {
    setError("");
    try {
      const created = await api.createQaSession();
      setSessions((current) => [created, ...current]);
      setTurns([]);
      onSessionChange(created.id);
    } catch (createError) {
      setError(getErrorMessage(createError));
    }
  };

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    const prompt = question.trim();
    if (!prompt) {
      setError("Enter a research question first.");
      return;
    }
    setAsking(true);
    setError("");
    try {
      const result = await api.ask(
        prompt,
        includeModelPrior,
        sessionId,
        selectedMaterials.map((item) => item.documentId),
      );
      const answer = {
        ...result,
        question: result.question || prompt,
        sessionId: result.sessionId || sessionId || "",
      };
      setTurns((current) => [...current, answer]);
      setQuestion("");
      onSessionChange(answer.sessionId, answer.id);
      await loadSessions();
    } catch (askError) {
      setError(getErrorMessage(askError));
    } finally {
      setAsking(false);
    }
  };

  const chooseMaterial = (material: MaterialSuggestion) => {
    if (!materialMention) return;
    const replacement = removeMaterialMention(question, materialMention);
    setQuestion(replacement.value);
    setSelectedMaterials((current) =>
      current.some((item) => item.documentId === material.documentId)
        ? current
        : [...current, { ...material, selectedOrder: current.length }],
    );
    setMaterialMention(undefined);
    window.requestAnimationFrame(() => {
      questionRef.current?.focus();
      questionRef.current?.setSelectionRange(replacement.cursor, replacement.cursor);
    });
  };

  const searchHistory = async (event: FormEvent) => {
    event.preventDefault();
    if (!historyQuery.trim()) {
      setSearchHits([]);
      return;
    }
    setSearching(true);
    try {
      setSearchHits(await api.searchQa(historyQuery.trim()));
    } catch (searchError) {
      setError(getErrorMessage(searchError));
    } finally {
      setSearching(false);
    }
  };

  return (
    <div className="qa-workspace">
      <aside className="session-rail" aria-label="Research sessions">
        <div className="session-rail-header">
          <div>
            <span className="eyebrow">Your questions</span>
            <h1>Research sessions</h1>
          </div>
          <button
            className="icon-button"
            type="button"
            onClick={() => void createSession()}
            aria-label="New research session"
            title="New research session"
          >
            ＋
          </button>
        </div>

        <form className="history-search" onSubmit={searchHistory}>
          <label>
            <span className="visually-hidden">Search question history</span>
            <input
              type="search"
              value={historyQuery}
              onChange={(event) => {
                setHistoryQuery(event.target.value);
                if (!event.target.value) setSearchHits([]);
              }}
              placeholder="Search past questions"
            />
          </label>
          <button type="submit" aria-label="Search history">
            {searching ? "…" : "⌕"}
          </button>
        </form>

        {searchHits.length > 0 ? (
          <div className="history-results">
            <div className="rail-section-label">
              <span>Search results</span>
              <button type="button" onClick={() => setSearchHits([])}>
                Clear
              </button>
            </div>
            {searchHits.map((hit) => (
              <button
                type="button"
                key={hit.turnId}
                className="history-hit"
                onClick={() => onSessionChange(hit.sessionId, hit.turnId)}
              >
                <strong>{hit.question}</strong>
                <span>{hit.sessionTitle}</span>
                {hit.snippet && <small>{hit.snippet}</small>}
              </button>
            ))}
          </div>
        ) : (
          <div className="session-list">
            {loadingSessions ? (
              <span className="rail-loading">Loading sessions…</span>
            ) : sessions.length === 0 ? (
              <p>No saved questions yet.</p>
            ) : (
              sessions.map((item) => (
                <button
                  type="button"
                  className={sessionId === item.id ? "active" : ""}
                  onClick={() => onSessionChange(item.id)}
                  key={item.id}
                >
                  <strong>{item.title}</strong>
                  <span>
                    {item.turnCount} {item.turnCount === 1 ? "question" : "questions"}
                  </span>
                  <time>{formatDate(item.lastTurnAt ?? item.updatedAt)}</time>
                </button>
              ))
            )}
          </div>
        )}
      </aside>

      <section className="conversation-shell" aria-label="Current research conversation">
        <header className="conversation-header">
          <div>
            <span className="eyebrow">Grounded research</span>
            <h2>
              {sessions.find((item) => item.id === sessionId)?.title ??
                "Ask your knowledge graph"}
            </h2>
          </div>
          <span className="grounding-chip">
            <i aria-hidden="true" />
            Source-linked answers
          </span>
        </header>

        {error && (
          <ErrorNotice title="The workspace needs attention" message={error} />
        )}

        <div className="conversation-stream" aria-live="polite">
          {loadingTurns ? (
            <div className="conversation-loading">
              <Spinner label="Restoring this research session" />
            </div>
          ) : turns.length === 0 ? (
            <EmptyConversation onChoose={setQuestion} />
          ) : (
            turns.map((turn) => (
              <AnswerRecord
                key={turn.id}
                answer={turn}
                onOpenEvidence={(citation) => onOpenEvidence(citation, turn.id)}
              />
            ))
          )}
          {asking && (
            <div className="answer-loading conversation-answer-loading">
              <Spinner label="Following claims, relations, and source assertions" />
              <div className="trace-animation" aria-hidden="true">
                <span />
                <span />
                <span />
                <span />
              </div>
            </div>
          )}
        </div>

        <form className="conversation-composer" onSubmit={submit}>
          <label htmlFor="research-question">Ask a follow-up or start a new line of inquiry</label>
          {selectedMaterials.length > 0 && (
            <div className="material-scope-selection" aria-label="Selected answer materials">
              <span>Answer only from</span>
              <div>
                {selectedMaterials.map((material) => (
                  <button
                    type="button"
                    key={material.documentId}
                    title={`Remove ${material.title}`}
                    onClick={() =>
                      setSelectedMaterials((current) =>
                        current.filter((item) => item.documentId !== material.documentId),
                      )
                    }
                  >
                    <span>{material.title}</span>
                    <i aria-hidden="true">×</i>
                  </button>
                ))}
              </div>
              <button type="button" onClick={() => setSelectedMaterials([])}>
                Clear all
              </button>
            </div>
          )}
          <div className="composer-input-shell">
            <textarea
              ref={questionRef}
              id="research-question"
              value={question}
              onChange={(event) => {
                setQuestion(event.target.value);
                setMaterialMention(
                  activeMaterialMention(event.target.value, event.target.selectionStart),
                );
              }}
              placeholder="What do my sources say about… Type @ to choose materials"
              rows={3}
              aria-autocomplete="list"
              aria-controls={materialMention ? "material-suggestions" : undefined}
              aria-expanded={Boolean(materialMention)}
              onKeyDown={(event) => {
                if (materialMention && materialSuggestions.length > 0) {
                  if (event.key === "ArrowDown" || event.key === "ArrowUp") {
                    event.preventDefault();
                    const direction = event.key === "ArrowDown" ? 1 : -1;
                    setActiveMaterialIndex((current) =>
                      (current + direction + materialSuggestions.length) %
                      materialSuggestions.length,
                    );
                    return;
                  }
                  if (event.key === "Enter" && !event.metaKey && !event.ctrlKey) {
                    event.preventDefault();
                    chooseMaterial(materialSuggestions[activeMaterialIndex]);
                    return;
                  }
                }
                if (event.key === "Escape" && materialMention) {
                  event.preventDefault();
                  setMaterialMention(undefined);
                  return;
                }
                if ((event.metaKey || event.ctrlKey) && event.key === "Enter") {
                  event.preventDefault();
                  event.currentTarget.form?.requestSubmit();
                }
              }}
            />
            {materialMention && (
              <div
                id="material-suggestions"
                className="material-suggestion-menu"
                role="listbox"
                aria-label="Ready materials"
              >
                <header>
                  <strong>Choose material</strong>
                  <span>Title matches only</span>
                </header>
                {loadingMaterials ? (
                  <p>Searching your library…</p>
                ) : materialSuggestions.length === 0 ? (
                  <p>No unselected ready materials match this title.</p>
                ) : (
                  materialSuggestions.map((material, index) => (
                    <button
                      type="button"
                      role="option"
                      aria-selected={index === activeMaterialIndex}
                      className={index === activeMaterialIndex ? "active" : ""}
                      key={material.documentId}
                      onMouseDown={(event) => event.preventDefault()}
                      onClick={() => chooseMaterial(material)}
                    >
                      <strong>{material.title}</strong>
                      <span>v{material.versionNumber} · {material.sourceLabel}</span>
                    </button>
                  ))
                )}
              </div>
            )}
          </div>
          <div className="composer-footer">
            <label className="toggle-control">
              <input
                type="checkbox"
                checked={includeModelPrior}
                onChange={(event) =>
                  onIncludeModelPriorChange(event.target.checked)
                }
              />
              <span className="toggle-track" aria-hidden="true">
                <span />
              </span>
              <span>
                <strong>Include model background</strong>
                <small>Clearly separated from graph evidence</small>
              </span>
            </label>
            <button className="primary-button ask-button" type="submit" disabled={asking}>
              {asking ? <Spinner label="Tracing evidence" /> : "Ask IntelliWorld"}
            </button>
          </div>
        </form>
      </section>
    </div>
  );
}

function EmptyConversation({ onChoose }: { onChoose: (question: string) => void }) {
  return (
    <div className="conversation-empty">
      <span className="eyebrow">Begin with a relationship</span>
      <h2>Turn your library into a research conversation.</h2>
      <p>
        Answers remain tied to graph assertions, source passages, and visible
        disagreement.
      </p>
      <div className="conversation-starters">
        {EXAMPLE_QUESTIONS.map((example) => (
          <button type="button" key={example} onClick={() => onChoose(example)}>
            {example}
            <span aria-hidden="true">↗</span>
          </button>
        ))}
      </div>
    </div>
  );
}

function AnswerRecord({
  answer,
  onOpenEvidence,
}: {
  answer: QaAnswer;
  onOpenEvidence: (citation: CitationRef) => void;
}) {
  const planning = answer.audit?.queryPlanning;
  return (
    <article
      className="conversation-turn"
      data-turn-id={answer.id}
      tabIndex={-1}
    >
      <header className="turn-question">
        <span>Question</span>
        <h2>{answer.question}</h2>
        <time>{formatDate(answer.createdAt)}</time>
        {answer.materialScope.length > 0 && (
          <div className="turn-material-scope">
            <span>Scoped to</span>
            {answer.materialScope.map((material) => (
              <span key={material.documentId}>{material.title}</span>
            ))}
          </div>
        )}
      </header>

      <div className="turn-answer">
        {answer.crossMaterialSynthesis && (
          <InfoNotice title="Cross-material synthesis" tone="neutral">
            This answer follows a graph path whose supporting relations come from
            different selected materials. Each claim remains linked to its source.
          </InfoNotice>
        )}
        <div className="answer-prose">
          {answer.knowledgeBaseAnswer.length === 0 ? (
            <p className="quiet-copy">
              The graph does not contain enough active, traceable evidence for a
              grounded answer.
            </p>
          ) : (
            answer.knowledgeBaseAnswer.map((segment) => (
              <p key={segment.id}>
                {segment.text}{" "}
                <CitationButtons
                  citations={segment.citations}
                  onSelect={onOpenEvidence}
                />
              </p>
            ))
          )}
        </div>

        {answer.coverageNote && (
          <InfoNotice title="Knowledge coverage" tone="neutral">
            {answer.coverageNote}
          </InfoNotice>
        )}

        {answer.conflicts.length > 0 && (
          <section className="turn-conflicts">
            <span className="eyebrow">Conflicting or qualifying evidence</span>
            {answer.conflicts.map((conflict) => (
              <div key={conflict.id}>
                <strong>{relationLabel(conflict.relation)}</strong>
                <p>
                  {conflict.statement}{" "}
                  <CitationButtons
                    citations={conflict.citations}
                    onSelect={onOpenEvidence}
                  />
                </p>
              </div>
            ))}
          </section>
        )}

        {answer.modelPriorSupplement.length > 0 && (
          <details className="turn-prior">
            <summary>Model background — not verified by this knowledge base</summary>
            {answer.modelPriorSupplement.map((segment) => (
              <p key={segment.id}>{segment.text}</p>
            ))}
          </details>
        )}

        {planning &&
          (planning.memorySignalIdsUsed.length > 0 ||
            planning.referencedPriorTurnIds.length > 0) && (
            <details className="memory-disclosure">
              <summary>How conversation and memory influenced this query</summary>
              {planning.referencedPriorTurnIds.length > 0 && (
                <p>
                  Used {planning.referencedPriorTurnIds.length} earlier question
                  {planning.referencedPriorTurnIds.length === 1 ? "" : "s"} to
                  resolve conversational references.
                </p>
              )}
              {planning.rankingHints.length > 0 && (
                <p>
                  Non-exclusive ranking hints: {planning.rankingHints.join(", ")}.
                  Contrary evidence was not filtered.
                </p>
              )}
            </details>
          )}
      </div>
    </article>
  );
}
