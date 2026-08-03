import { useEffect, useMemo, useState } from "react";
import { api, getErrorMessage } from "../api/client";
import {
  EmptyState,
  ErrorNotice,
  LoadingBlock,
  PageHeader,
  Spinner,
} from "../components/ui";
import type {
  ResearchMemoryOverview,
  ResearchMemoryTrait,
} from "../types";
import { formatDate } from "../utils/format";

interface ResearchMemoryViewProps {
  selectedTopicId?: string;
  onOpenTopic: (topicId?: string) => void;
  onOpenTurn: (sessionId: string, turnId: string) => void;
}

export function ResearchMemoryView({
  selectedTopicId,
  onOpenTopic,
  onOpenTurn,
}: ResearchMemoryViewProps) {
  const [memory, setMemory] = useState<ResearchMemoryOverview>();
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState("");
  const [editingId, setEditingId] = useState<string>();
  const [editLabel, setEditLabel] = useState("");
  const [editSummary, setEditSummary] = useState("");
  const [actingId, setActingId] = useState<string>();

  const load = async (refresh = false) => {
    if (refresh) setRefreshing(true);
    else setLoading(true);
    setError("");
    try {
      setMemory(
        refresh
          ? await api.refreshResearchMemory()
          : await api.getResearchMemory(),
      );
    } catch (loadError) {
      setError(getErrorMessage(loadError));
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  };

  useEffect(() => {
    void load();
  }, []);

  const selectedTopic = useMemo(
    () =>
      memory?.topics.find((topic) => topic.id === selectedTopicId) ??
      memory?.topics[0],
    [memory, selectedTopicId],
  );

  const updateTrait = async (
    trait: ResearchMemoryTrait,
    update: {
      label?: string;
      summary?: string;
      status?: "confirmed" | "edited" | "deleted";
    },
  ) => {
    setActingId(trait.id);
    setError("");
    try {
      const updated = await api.updateResearchMemoryTrait(trait.id, update);
      setMemory((current) =>
        current
          ? {
              ...current,
              traits: current.traits.map((item) =>
                item.id === updated.id ? updated : item,
              ),
            }
          : current,
      );
      setEditingId(undefined);
    } catch (updateError) {
      setError(getErrorMessage(updateError));
    } finally {
      setActingId(undefined);
    }
  };

  const deleteTrait = async (trait: ResearchMemoryTrait) => {
    setActingId(trait.id);
    setError("");
    try {
      await api.deleteResearchMemoryTrait(trait.id);
      setMemory((current) =>
        current
          ? {
              ...current,
              traits: current.traits.filter((item) => item.id !== trait.id),
            }
          : current,
      );
    } catch (deleteError) {
      setError(getErrorMessage(deleteError));
    } finally {
      setActingId(undefined);
    }
  };

  return (
    <div className="page-stack memory-page">
      <PageHeader
        eyebrow="Question-derived memory"
        title="See how your inquiry is evolving."
        description="IntelliWorld observes recurring themes in your questions. Every inference stays labeled, traceable, and under your control."
        actions={
          <button
            className="secondary-button"
            type="button"
            onClick={() => void load(true)}
            disabled={refreshing}
          >
            {refreshing ? <Spinner label="Refreshing" /> : "Refresh analysis"}
          </button>
        }
      />

      {error && <ErrorNotice title="Research memory needs attention" message={error} />}

      {loading ? (
        <div className="memory-loading">
          <LoadingBlock lines={7} />
          <LoadingBlock lines={7} />
        </div>
      ) : !memory || memory.questionCount === 0 ? (
        <EmptyState
          eyebrow="No question history"
          title="Research memory begins with a question."
          description="Ask the graph about your sources. Themes and patterns will appear here without turning your conversation into evidence."
        />
      ) : (
        <>
          <section className="memory-overview-card">
            <div>
              <span className="eyebrow">Recent exploration</span>
              <h2>{memory.questionCount} recorded questions</h2>
              <p>{memory.snapshot?.summary}</p>
            </div>
            <div className="memory-boundary">
              <strong>Interpretation aid, never evidence</strong>
              <p>
                These signals can clarify intent or rerank candidates. They cannot
                remove contrary sources or create citations.
              </p>
            </div>
          </section>

          <section className="memory-grid">
            <div className="memory-topics">
              <div className="section-heading">
                <div>
                  <span className="eyebrow">Attention map</span>
                  <h2>Recurring topics</h2>
                </div>
              </div>
              <div className="topic-list">
                {memory.topics.map((topic) => (
                  <button
                    type="button"
                    className={selectedTopic?.id === topic.id ? "active" : ""}
                    onClick={() => onOpenTopic(topic.id)}
                    key={topic.id}
                  >
                    <span>
                      <strong>{topic.label}</strong>
                      <small>
                        {topic.turnCount} supporting question
                        {topic.turnCount === 1 ? "" : "s"}
                      </small>
                    </span>
                    <span
                      className="topic-meter"
                      aria-label={`${topic.turnCount} ${
                        topic.turnCount === 1 ? "question" : "questions"
                      }`}
                    >
                      <i
                        style={{
                          width: `${Math.max(
                            12,
                            (topic.turnCount /
                              Math.max(memory.topics[0]?.turnCount ?? 1, 1)) *
                              100,
                          )}%`,
                        }}
                      />
                    </span>
                  </button>
                ))}
              </div>
            </div>

            <aside className="topic-detail">
              {selectedTopic && (
                <>
                  <span className="eyebrow">Supporting questions</span>
                  <h2>{selectedTopic.label}</h2>
                  <p>
                    Observed between {formatDate(selectedTopic.firstSeenAt)} and{" "}
                    {formatDate(selectedTopic.lastSeenAt)}.
                  </p>
                  <div className="memory-support-list">
                    {selectedTopic.supports.map((support) => (
                      <button
                        type="button"
                        key={support.turnId}
                        onClick={() =>
                          onOpenTurn(support.sessionId, support.turnId)
                        }
                      >
                        <strong>{support.question}</strong>
                        <time>{formatDate(support.createdAt)}</time>
                        <span aria-hidden="true">↗</span>
                      </button>
                    ))}
                  </div>
                </>
              )}
            </aside>
          </section>

          <section className="traits-section">
            <div className="section-heading">
              <div>
                <span className="eyebrow">System inferences</span>
                <h2>What your questions may suggest</h2>
                <p>
                  These are hypotheses, not facts. Confirm, revise, or remove them.
                </p>
              </div>
            </div>
            {memory.traits.length === 0 ? (
              <div className="quiet-placeholder">
                <p>
                  A trait appears only after a topic recurs across multiple
                  questions.
                </p>
              </div>
            ) : (
              <div className="trait-grid">
                {memory.traits.map((trait) => (
                  <article className="trait-card" key={trait.id}>
                    <header>
                      <span className={`trait-status trait-status-${trait.status}`}>
                        {trait.status === "inferred"
                          ? "System inference"
                          : trait.status}
                      </span>
                      <strong>{Math.round(trait.confidence * 100)}% confidence</strong>
                    </header>
                    {editingId === trait.id ? (
                      <div className="trait-edit">
                        <label>
                          Label
                          <input
                            value={editLabel}
                            onChange={(event) => setEditLabel(event.target.value)}
                          />
                        </label>
                        <label>
                          Description
                          <textarea
                            value={editSummary}
                            onChange={(event) => setEditSummary(event.target.value)}
                            rows={3}
                          />
                        </label>
                        <div>
                          <button
                            className="primary-button"
                            type="button"
                            disabled={actingId === trait.id}
                            onClick={() =>
                              void updateTrait(trait, {
                                label: editLabel,
                                summary: editSummary,
                                status: "edited",
                              })
                            }
                          >
                            Save correction
                          </button>
                          <button
                            className="text-button"
                            type="button"
                            onClick={() => setEditingId(undefined)}
                          >
                            Cancel
                          </button>
                        </div>
                      </div>
                    ) : (
                      <>
                        <h3>{trait.label}</h3>
                        <p>{trait.summary}</p>
                        <details>
                          <summary>
                            {trait.supports.length} supporting question
                            {trait.supports.length === 1 ? "" : "s"}
                          </summary>
                          {trait.supports.map((support) => (
                            <button
                              type="button"
                              key={support.turnId}
                              onClick={() =>
                                onOpenTurn(support.sessionId, support.turnId)
                              }
                            >
                              {support.question}
                            </button>
                          ))}
                        </details>
                        <footer>
                          {trait.status === "inferred" && (
                            <button
                              className="secondary-button"
                              type="button"
                              disabled={actingId === trait.id}
                              onClick={() =>
                                void updateTrait(trait, { status: "confirmed" })
                              }
                            >
                              Confirm
                            </button>
                          )}
                          <button
                            className="text-button"
                            type="button"
                            onClick={() => {
                              setEditingId(trait.id);
                              setEditLabel(trait.label);
                              setEditSummary(trait.summary);
                            }}
                          >
                            Edit
                          </button>
                          <button
                            className="text-button danger-text"
                            type="button"
                            disabled={actingId === trait.id}
                            onClick={() => void deleteTrait(trait)}
                          >
                            Delete
                          </button>
                        </footer>
                      </>
                    )}
                  </article>
                ))}
              </div>
            )}
          </section>
        </>
      )}
    </div>
  );
}
