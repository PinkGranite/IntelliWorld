import { describe, expect, it } from "vitest";
import {
  normalizeAnswer,
  normalizeBatch,
  normalizeDocumentList,
  normalizeEvidence,
  normalizeJob,
  normalizeResearchMemory,
  normalizeSearchHit,
  normalizeSessionDetail,
} from "./normalizers";

describe("API normalizers", () => {
  it("normalizes the compact ingestion job response and duplicate state", () => {
    const job = normalizeJob({
      job_id: "job-1",
      status: "queued",
      stage: "parse",
      duplicate: true,
      document_id: "doc-1",
    });

    expect(job.id).toBe("job-1");
    expect(job.status).toBe("duplicate");
    expect(job.documentId).toBe("doc-1");
    expect(job.stages.map((stage) => stage.name)).toEqual([
      "parse",
      "extract",
      "resolve",
      "publish",
    ]);
  });

  it("accepts both document arrays and paginated document objects", () => {
    const list = normalizeDocumentList({
      documents: [
        {
          id: "doc-1",
          title: "Graph Engineering",
          source_type: "application/pdf",
          status: "published",
          version_number: 2,
        },
      ],
      count: 1,
    });

    expect(list.total).toBe(1);
    expect(list.items[0]).toMatchObject({
      id: "doc-1",
      sourceType: "pdf",
      status: "ready",
      version: 2,
    });
  });

  it("keeps knowledge-base and model-prior segments structurally separate", () => {
    const answer = normalizeAnswer({
      turn_id: "turn-1",
      question: "How is knowledge updated?",
      knowledge_base_answer: [
        {
          text: "The paper uses incremental resolution.",
          origin: "knowledge_base",
          assertion_ids: ["assertion-1"],
          graph_path_ids: ["path-1"],
        },
      ],
      conflicts: [{ relation: "QUALIFIES", text: "Only for new entities." }],
      model_prior_supplement: [
        {
          text: "Some systems also use temporal decay.",
          origin: "model_prior",
        },
      ],
      retrieved_subgraph: {
        assertions: [
          {
            id: "assertion-1",
            evidence_span_id: "evidence-1",
          },
        ],
      },
    });

    expect(answer.id).toBe("turn-1");
    expect(answer.knowledgeBaseAnswer[0].origin).toBe("knowledge_base");
    expect(answer.knowledgeBaseAnswer[0].citations[0].evidenceId).toBe("evidence-1");
    expect(answer.knowledgeBaseAnswer[0].citations[0].assertionId).toBe(
      "assertion-1",
    );
    expect(answer.modelPriorSupplement[0].origin).toBe("model_prior");
    expect(answer.modelPriorSupplement[0].citations).toHaveLength(0);
    expect(answer.conflicts[0].relation).toBe("QUALIFIES");
  });

  it("renders backend conflict relationships with readable node names", () => {
    const answer = normalizeAnswer({
      conflicts: [
        {
          relationship: "CONTRADICTS",
          source_node_id: "claim-a",
          target_node_id: "claim-b",
          assertion_ids: ["assertion-2"],
        },
      ],
      retrieved_subgraph: {
        nodes: [
          { id: "claim-a", name: "Incremental updates are sufficient" },
          { id: "claim-b", name: "Full rebuilds are always required" },
        ],
        assertions: [
          { id: "assertion-2", evidence_span_id: "evidence-2" },
        ],
      },
    });

    expect(answer.conflicts[0]).toMatchObject({
      relation: "CONTRADICTS",
      statement:
        "Incremental updates are sufficient contradicts Full rebuilds are always required.",
    });
    expect(answer.conflicts[0].citations[0]).toMatchObject({
      assertionId: "assertion-2",
      evidenceId: "evidence-2",
    });
  });

  it("normalizes evidence source location, path, and audit metadata", () => {
    const evidence = normalizeEvidence({
      evidence_id: "evidence-1",
      document_title: "A Graph Report",
      document_id: "doc-1",
      document_version: 3,
      source_type: "pdf",
      page_number: 7,
      excerpt: "A grounded excerpt.",
      graph_path: [
        {
          edge_id: "edge-1",
          source_name: "Report",
          predicate: "ASSERTS",
          target_name: "Claim",
        },
      ],
      metadata: {
        model_id: "extraction-model",
        schema_version: "1.2",
      },
    });

    expect(evidence.locationLabel).toBe("Page 7");
    expect(evidence.path[0]).toMatchObject({
      from: "Report",
      relation: "ASSERTS",
      to: "Claim",
    });
    expect(evidence.audit.model).toBe("extraction-model");
  });

  it("normalizes persisted sessions, turns, and search hits", () => {
    const session = normalizeSessionDetail({
      id: "session-1",
      title: "Graph updates",
      turn_count: 1,
      created_at: "2026-01-01T00:00:00Z",
      updated_at: "2026-01-02T00:00:00Z",
      turns: [
        {
          turn_id: "turn-1",
          session_id: "session-1",
          question: "How are graphs updated?",
          audit: {
            query_planning: {
              referenced_prior_turn_ids: ["turn-0"],
              memory_signal_ids_used: ["trait-1"],
              ranking_hints: ["Graph RAG"],
              reasoning_notes: ["Used only for interpretation."],
              fallback_used: false,
            },
          },
        },
      ],
    });
    const hit = normalizeSearchHit({
      turn_id: "turn-1",
      session_id: "session-1",
      session_title: "Graph updates",
      question: "How are graphs updated?",
      snippet: "Incremental resolution",
      score: 4.5,
      created_at: "2026-01-01T00:00:00Z",
    });

    expect(session.turns[0].sessionId).toBe("session-1");
    expect(session.turns[0].audit?.queryPlanning).toMatchObject({
      referencedPriorTurnIds: ["turn-0"],
      memorySignalIdsUsed: ["trait-1"],
      rankingHints: ["Graph RAG"],
    });
    expect(hit).toMatchObject({
      turnId: "turn-1",
      sessionId: "session-1",
      score: 4.5,
    });
  });

  it("normalizes durable mixed-source import batches", () => {
    const imported = normalizeBatch({
      id: "batch-1",
      status: "partial",
      total_items: 2,
      created_at: "2026-01-01T00:00:00Z",
      updated_at: "2026-01-02T00:00:00Z",
      items: [
        {
          id: "item-1",
          source_type: "local_file",
          source_label: "paper.pdf",
          status: "succeeded",
          job: { id: "job-1", status: "succeeded", stage: "publish" },
        },
        {
          id: "item-2",
          source_type: "url",
          source_label: "https://example.org/report",
          status: "failed",
          error_message: "Fetch failed",
        },
      ],
    });

    expect(imported.status).toBe("partial");
    expect(imported.items).toHaveLength(2);
    expect(imported.items[0]).toMatchObject({
      sourceType: "local_file",
      status: "completed",
    });
    expect(imported.items[1]).toMatchObject({
      sourceType: "url",
      status: "failed",
      errorMessage: "Fetch failed",
    });
  });

  it("normalizes question-derived Research Memory with support links", () => {
    const memory = normalizeResearchMemory({
      question_count: 3,
      refreshed_at: "2026-01-03T00:00:00Z",
      topics: [
        {
          id: "topic-1",
          topic_key: "graphrag",
          display_label: "GraphRAG",
          first_seen_at: "2026-01-01T00:00:00Z",
          last_seen_at: "2026-01-03T00:00:00Z",
          turn_count: 2,
          status: "active",
          supports: [
            {
              turn_id: "turn-1",
              session_id: "session-1",
              question: "How does GraphRAG update?",
              created_at: "2026-01-01T00:00:00Z",
            },
          ],
        },
      ],
      traits: [
        {
          id: "trait-1",
          trait_kind: "research_interest",
          label: "Recurring research interest: GraphRAG",
          summary: "Inferred from two questions.",
          confidence: 0.7,
          source: "heuristic",
          status: "inferred",
          created_at: "2026-01-01T00:00:00Z",
          updated_at: "2026-01-03T00:00:00Z",
          supports: [],
        },
      ],
      snapshot: {
        id: "snapshot-1",
        recent_exploration_summary:
          "A question-derived summary, not a mastery judgment.",
        attention_deltas: [],
        unresolved_patterns: [],
        created_at: "2026-01-03T00:00:00Z",
      },
    });

    expect(memory.questionCount).toBe(3);
    expect(memory.topics[0].supports[0].turnId).toBe("turn-1");
    expect(memory.traits[0]).toMatchObject({
      source: "heuristic",
      status: "inferred",
      confidence: 0.7,
    });
    expect(memory.snapshot?.summary).toContain("not a mastery judgment");
  });
});
