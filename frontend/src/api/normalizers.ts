import type {
  AnswerSegment,
  AuditMetadata,
  CitationRef,
  ConflictItem,
  DocumentDetail,
  DocumentList,
  DocumentState,
  DocumentSummary,
  EvidenceDetail,
  GraphPathStep,
  ImportBatch,
  ImportBatchItem,
  IngestionJob,
  IngestionStage,
  JobState,
  QaAnswer,
  QaSearchHit,
  QaSessionDetail,
  QaSessionSummary,
  ResearchMemoryOverview,
  ResearchMemorySnapshot,
  ResearchMemoryTopic,
  ResearchMemoryTrait,
  ResearchObject,
  ResearchObjectCount,
  SourceType,
  StageState,
} from "../types";

type AnyRecord = Record<string, unknown>;

function record(value: unknown): AnyRecord {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as AnyRecord)
    : {};
}

function array(value: unknown): unknown[] {
  return Array.isArray(value) ? value : [];
}

function stringValue(value: unknown, fallback = ""): string {
  return typeof value === "string" ? value : fallback;
}

function numberValue(value: unknown, fallback = 0): number {
  return typeof value === "number" && Number.isFinite(value) ? value : fallback;
}

function optionalString(value: unknown): string | undefined {
  return typeof value === "string" && value.length > 0 ? value : undefined;
}

function read(raw: AnyRecord, ...keys: string[]): unknown {
  for (const key of keys) {
    if (raw[key] !== undefined && raw[key] !== null) return raw[key];
  }
  return undefined;
}

function normalizeSourceType(value: unknown): SourceType {
  const source = stringValue(value).toLowerCase();
  if (source.includes("pdf")) return "pdf";
  if (source.includes("html") || source === "url") return "html";
  if (source.includes("markdown") || source === "md") return "markdown";
  if (source.includes("text") || source === "txt") return "text";
  return "unknown";
}

function canonicalStageName(value: unknown): string {
  const name = stringValue(value).toLowerCase();
  if (["parsing", "fetch", "fetching", "chunk", "chunking"].includes(name)) {
    return "parse";
  }
  if (["extraction", "extracting"].includes(name)) return "extract";
  if (["resolution", "resolving"].includes(name)) return "resolve";
  if (["publishing", "validate", "validating"].includes(name)) return "publish";
  return name;
}

function normalizeDocumentState(value: unknown): DocumentState {
  const state = stringValue(value, "queued").toLowerCase();
  if (["processing", "running", "ingesting"].includes(state)) return "processing";
  if (["ready", "complete", "completed", "published"].includes(state)) return "ready";
  if (["failed", "error"].includes(state)) return "failed";
  if (["partial", "warning"].includes(state)) return "partial";
  if (["removed", "deleted"].includes(state)) return "removed";
  return "queued";
}

function normalizeStageState(value: unknown): StageState {
  const state = stringValue(value, "waiting").toLowerCase();
  if (["running", "processing", "in_progress"].includes(state)) return "running";
  if (["complete", "completed", "success", "succeeded"].includes(state)) {
    return "completed";
  }
  if (["failed", "error"].includes(state)) return "failed";
  if (["skipped", "duplicate"].includes(state)) return "skipped";
  return "waiting";
}

function normalizeJobState(value: unknown): JobState {
  const state = stringValue(value, "queued").toLowerCase();
  if (["running", "processing", "in_progress"].includes(state)) return "running";
  if (["complete", "completed", "success", "succeeded"].includes(state)) {
    return "completed";
  }
  if (["failed", "error"].includes(state)) return "failed";
  if (["duplicate", "noop", "no_op"].includes(state)) return "duplicate";
  if (["cancelled", "canceled"].includes(state)) return "cancelled";
  return "queued";
}

function normalizeStage(value: unknown, fallbackName: string): IngestionStage {
  const raw = record(value);
  const name = canonicalStageName(
    stringValue(read(raw, "name", "stage"), fallbackName),
  );
  return {
    name,
    label: stringValue(read(raw, "label", "display_name"), titleCase(name)),
    status: normalizeStageState(read(raw, "status", "state")),
    message: optionalString(read(raw, "message", "detail")),
    startedAt: optionalString(read(raw, "started_at", "startedAt")),
    completedAt: optionalString(read(raw, "completed_at", "completedAt")),
  };
}

const DEFAULT_STAGES = ["parse", "extract", "resolve", "publish"];

export function normalizeJob(value: unknown): IngestionJob {
  const raw = record(value);
  const rawStages = array(read(raw, "stages", "stage_statuses"));
  const currentStage = canonicalStageName(
    read(raw, "current_stage", "currentStage", "stage"),
  );
  const status =
    read(raw, "duplicate") === true
      ? "duplicate"
      : normalizeJobState(read(raw, "status", "state"));
  const stages =
    rawStages.length > 0
      ? rawStages.map((stage, index) => normalizeStage(stage, DEFAULT_STAGES[index] ?? "stage"))
      : DEFAULT_STAGES.map((name) => {
          const stageIndex = DEFAULT_STAGES.indexOf(name);
          const currentIndex = DEFAULT_STAGES.indexOf(currentStage);
          let stageState: StageState = "waiting";
          if (status === "completed" || status === "duplicate") stageState = "completed";
          else if (status === "failed" && name === currentStage) stageState = "failed";
          else if (currentIndex >= 0 && stageIndex < currentIndex) stageState = "completed";
          else if (name === currentStage) stageState = "running";
          return { name, label: titleCase(name), status: stageState };
        });

  return {
    id: stringValue(
      read(raw, "id", "job_id"),
      stringValue(read(raw, "document_id", "documentId"), crypto.randomUUID()),
    ),
    status,
    sourceName: stringValue(
      read(raw, "source_name", "sourceName", "filename", "url"),
      "Imported source",
    ),
    documentId: optionalString(read(raw, "document_id", "documentId")),
    duplicateOfDocumentId: optionalString(
      read(raw, "duplicate_of_document_id", "duplicateOfDocumentId"),
    ),
    stages,
    message: optionalString(
      read(raw, "message", "error_message", "error", "detail"),
    ),
    createdAt: stringValue(
      read(raw, "created_at", "createdAt"),
      new Date().toISOString(),
    ),
    updatedAt: optionalString(read(raw, "updated_at", "updatedAt")),
  };
}

export function normalizeDocumentSummary(value: unknown): DocumentSummary {
  const raw = record(value);
  const source = record(read(raw, "source"));
  const authors = array(read(raw, "authors"))
    .map((author) => {
      if (typeof author === "string") return author;
      return optionalString(read(record(author), "name", "display_name"));
    })
    .filter((author): author is string => Boolean(author));

  return {
    id: stringValue(read(raw, "id", "document_id")),
    title: stringValue(read(raw, "title", "name"), "Untitled document"),
    sourceType: normalizeSourceType(
      [
        read(raw, "media_type"),
        read(raw, "source_type", "sourceType"),
        read(raw, "original_filename", "filename"),
        read(raw, "source_uri", "source_url", "url"),
        read(source, "type"),
      ]
        .filter(Boolean)
        .join(" "),
    ),
    sourceLabel: stringValue(
      read(
        raw,
        "source_label",
        "sourceLabel",
        "original_filename",
        "filename",
        "source_uri",
        "source_url",
        "url",
      ) ??
        read(source, "label", "url"),
      "Local source",
    ),
    status: normalizeDocumentState(read(raw, "status", "state")),
    importedAt: stringValue(
      read(raw, "imported_at", "importedAt", "created_at"),
      new Date().toISOString(),
    ),
    version: numberValue(read(raw, "version", "version_number"), 1),
    warning: optionalString(read(raw, "warning", "warning_message", "error_message")),
    authors,
    objectCount: numberValue(
      read(raw, "object_count", "objectCount", "knowledge_object_count"),
      0,
    ),
  };
}

function normalizeCount(value: unknown): ResearchObjectCount {
  const raw = record(value);
  return {
    label: stringValue(read(raw, "label", "type", "name"), "Objects"),
    count: numberValue(read(raw, "count", "value")),
  };
}

function normalizeObject(value: unknown): ResearchObject {
  const raw = record(value);
  return {
    id: stringValue(read(raw, "id", "node_id")),
    type: stringValue(read(raw, "type", "node_type"), "Concept"),
    name: stringValue(read(raw, "name", "label"), "Untitled object"),
    description: optionalString(read(raw, "description", "summary")),
  };
}

export function normalizeDocumentDetail(value: unknown): DocumentDetail {
  const raw = record(value);
  const versions = array(read(raw, "versions")).map(record);
  const activeVersionId = optionalString(
    read(raw, "active_version_id", "activeVersionId", "version_id"),
  );
  const activeVersion =
    versions.find(
      (version) =>
        optionalString(read(version, "id")) === activeVersionId ||
        read(version, "is_active", "isActive") === true,
    ) ?? versions[0];
  const base = normalizeDocumentSummary(raw);
  return {
    ...base,
    version: numberValue(
      read(activeVersion ?? {}, "version_number", "version"),
      base.version,
    ),
    sourceUrl: optionalString(
      read(raw, "source_uri", "source_url", "sourceUrl", "url"),
    ),
    contentHash: optionalString(
      read(raw, "content_hash", "contentHash") ??
        read(activeVersion ?? {}, "content_hash", "contentHash"),
    ),
    activeVersionId,
    pageCount: numberValue(read(raw, "page_count", "pageCount")) || undefined,
    abstract: optionalString(read(raw, "abstract", "summary", "description")),
    objectCounts: array(read(raw, "object_counts", "objectCounts", "knowledge_counts")).map(
      normalizeCount,
    ),
    researchObjects: array(
      read(raw, "research_objects", "researchObjects", "knowledge_nodes", "nodes"),
    ).map(normalizeObject),
    lastRun: normalizeAudit(read(raw, "last_run", "lastRun", "audit")),
  };
}

export function normalizeDocumentList(value: unknown): DocumentList {
  if (Array.isArray(value)) {
    return { items: value.map(normalizeDocumentSummary), total: value.length };
  }
  const raw = record(value);
  const items = array(read(raw, "items", "documents", "results")).map(
    normalizeDocumentSummary,
  );
  return {
    items,
    total: numberValue(read(raw, "total", "count"), items.length),
  };
}

function normalizeCitation(value: unknown, index: number): CitationRef {
  if (typeof value === "string") {
    return { id: value, evidenceId: value, label: String(index + 1) };
  }
  const raw = record(value);
  const id = stringValue(read(raw, "id", "citation_id", "assertion_id"), `citation-${index}`);
  return {
    id,
    evidenceId: stringValue(read(raw, "evidence_id", "evidenceId"), id),
    assertionId: optionalString(read(raw, "assertion_id", "assertionId")),
    label: stringValue(read(raw, "label", "marker"), String(index + 1)),
    documentTitle: optionalString(read(raw, "document_title", "documentTitle", "title")),
    location: optionalString(read(raw, "location", "location_label")),
  };
}

function normalizeSegment(
  value: unknown,
  index: number,
  origin: "knowledge_base" | "model_prior",
  evidenceByAssertion: Map<string, string> = new Map(),
): AnswerSegment {
  if (typeof value === "string") {
    return {
      id: `${origin}-${index}`,
      text: value,
      origin,
      citations: [],
    };
  }
  const raw = record(value);
  const citations = array(read(raw, "citations", "evidence", "citation_refs")).map(
    normalizeCitation,
  );
  const assertionIds = array(read(raw, "assertion_ids"))
    .map((item) => optionalString(item))
    .filter((item): item is string => Boolean(item));
  const mergedCitations =
    citations.length > 0
      ? citations
      : assertionIds.map((id, citationIndex) => ({
          id,
          evidenceId: evidenceByAssertion.get(id) ?? id,
          assertionId: id,
          label: String(citationIndex + 1),
        }));
  return {
    id: stringValue(read(raw, "id", "segment_id"), `${origin}-${index}`),
    text: stringValue(read(raw, "text", "statement", "content")),
    origin,
    citations: mergedCitations,
    graphPathIds: array(read(raw, "graph_path_ids", "graphPathIds"))
      .map((item) => optionalString(item))
      .filter((item): item is string => Boolean(item)),
  };
}

function normalizeConflict(
  value: unknown,
  index: number,
  evidenceByAssertion: Map<string, string> = new Map(),
  nodeNameById: Map<string, string> = new Map(),
): ConflictItem {
  if (typeof value === "string") {
    return {
      id: `conflict-${index}`,
      relation: "CONTRADICTS",
      statement: value,
      citations: [],
    };
  }
  const raw = record(value);
  const citations = array(read(raw, "citations", "evidence")).map(
    normalizeCitation,
  );
  const assertionIds = array(read(raw, "assertion_ids"))
    .map((item) => optionalString(item))
    .filter((item): item is string => Boolean(item));
  const relation = stringValue(
    read(raw, "relation", "relationship", "type"),
    "CONTRADICTS",
  );
  const sourceId = optionalString(read(raw, "source_node_id", "sourceNodeId"));
  const targetId = optionalString(read(raw, "target_node_id", "targetNodeId"));
  const sourceName = sourceId ? nodeNameById.get(sourceId) : undefined;
  const targetName = targetId ? nodeNameById.get(targetId) : undefined;
  const relationshipStatement =
    sourceName && targetName
      ? `${sourceName} ${relation.toLowerCase().replaceAll("_", " ")} ${targetName}.`
      : "";
  return {
    id: stringValue(read(raw, "id", "conflict_id"), `conflict-${index}`),
    relation,
    statement: stringValue(
      read(raw, "statement", "text", "content"),
      relationshipStatement,
    ),
    citations:
      citations.length > 0
        ? citations
        : assertionIds.map((id, citationIndex) => ({
            id,
            evidenceId: evidenceByAssertion.get(id) ?? id,
            assertionId: id,
            label: String(citationIndex + 1),
          })),
  };
}

export function normalizeAnswer(value: unknown): QaAnswer {
  const raw = record(value);
  const subgraph = record(read(raw, "retrieved_subgraph", "retrievedSubgraph"));
  const evidenceByAssertion = new Map<string, string>();
  const nodeNameById = new Map<string, string>();
  array(read(subgraph, "nodes")).forEach((node) => {
    const nodeRecord = record(node);
    const nodeId = optionalString(read(nodeRecord, "id", "node_id"));
    const nodeName = optionalString(
      read(nodeRecord, "name", "canonical_name", "label"),
    );
    if (nodeId && nodeName) nodeNameById.set(nodeId, nodeName);
  });
  array(read(subgraph, "assertions")).forEach((assertion) => {
    const assertionRecord = record(assertion);
    const assertionId = optionalString(
      read(assertionRecord, "id", "assertion_id"),
    );
    const evidenceId = optionalString(
      read(assertionRecord, "evidence_span_id", "evidence_id"),
    );
    if (assertionId && evidenceId) evidenceByAssertion.set(assertionId, evidenceId);
  });
  const answerValue = read(
    raw,
    "knowledge_base_answer",
    "knowledgeBaseAnswer",
    "answer_segments",
  );
  const answerSegments = Array.isArray(answerValue)
    ? answerValue
    : answerValue
      ? [answerValue]
      : [];
  const priorValue = read(
    raw,
    "model_prior_supplement",
    "modelPriorSupplement",
    "model_background",
  );
  const priorSegments = Array.isArray(priorValue)
    ? priorValue
    : priorValue
      ? [priorValue]
      : [];
  const materialScope = array(read(raw, "material_scope", "materialScope")).map(
    (value, index) => {
      const item = record(value);
      return {
        documentId: stringValue(read(item, "document_id", "documentId")),
        title: stringValue(read(item, "title"), "Untitled material"),
        documentVersionId: stringValue(
          read(item, "document_version_id", "documentVersionId"),
        ),
        versionNumber: numberValue(
          read(item, "version_number", "versionNumber"),
          1,
        ),
        selectedOrder: numberValue(
          read(item, "selected_order", "selectedOrder"),
          index,
        ),
      };
    },
  );

  return {
    id: stringValue(read(raw, "id", "qa_turn_id", "turn_id"), crypto.randomUUID()),
    sessionId: stringValue(read(raw, "session_id", "sessionId")),
    question: stringValue(read(raw, "question", "query")),
    knowledgeBaseAnswer: answerSegments.map((segment, index) =>
      normalizeSegment(segment, index, "knowledge_base", evidenceByAssertion),
    ),
    conflicts: array(read(raw, "conflicts", "conflicting_evidence")).map(
      (conflict, index) =>
        normalizeConflict(
          conflict,
          index,
          evidenceByAssertion,
          nodeNameById,
        ),
    ),
    coverageNote: optionalString(read(raw, "coverage_note", "coverageNote", "limitation")),
    modelPriorSupplement: priorSegments.map((segment, index) =>
      normalizeSegment(segment, index, "model_prior"),
    ),
    createdAt: stringValue(read(raw, "created_at", "createdAt"), new Date().toISOString()),
    materialScope,
    crossMaterialSynthesis: Boolean(
      read(raw, "cross_material_synthesis", "crossMaterialSynthesis"),
    ),
    audit: normalizeQaAudit(read(raw, "audit", "audit_payload")),
  };
}

function normalizeQaAudit(value: unknown): QaAnswer["audit"] {
  const raw = record(value);
  const plan = record(read(raw, "query_planning", "queryPlanning"));
  return {
    passed: typeof read(raw, "passed") === "boolean" ? Boolean(read(raw, "passed")) : undefined,
    queryPlanning:
      Object.keys(plan).length > 0
        ? {
            referencedPriorTurnIds: array(
              read(plan, "referenced_prior_turn_ids", "referencedPriorTurnIds"),
            )
              .map((item) => optionalString(item))
              .filter((item): item is string => Boolean(item)),
            memorySignalIdsUsed: array(
              read(plan, "memory_signal_ids_used", "memorySignalIdsUsed"),
            )
              .map((item) => optionalString(item))
              .filter((item): item is string => Boolean(item)),
            rankingHints: array(read(plan, "ranking_hints", "rankingHints"))
              .map((item) => optionalString(item))
              .filter((item): item is string => Boolean(item)),
            reasoningNotes: array(read(plan, "reasoning_notes", "reasoningNotes"))
              .map((item) => optionalString(item))
              .filter((item): item is string => Boolean(item)),
            fallbackUsed: Boolean(read(plan, "fallback_used", "fallbackUsed")),
          }
        : undefined,
  };
}

export function normalizeSessionSummary(value: unknown): QaSessionSummary {
  const raw = record(value);
  return {
    id: stringValue(read(raw, "id", "session_id")),
    title: stringValue(read(raw, "title"), "Untitled research session"),
    turnCount: numberValue(read(raw, "turn_count", "turnCount")),
    createdAt: stringValue(read(raw, "created_at", "createdAt"), new Date().toISOString()),
    updatedAt: stringValue(read(raw, "updated_at", "updatedAt"), new Date().toISOString()),
    lastTurnAt: optionalString(read(raw, "last_turn_at", "lastTurnAt")),
  };
}

export function normalizeSessionDetail(value: unknown): QaSessionDetail {
  const raw = record(value);
  return {
    ...normalizeSessionSummary(raw),
    turns: array(read(raw, "turns")).map(normalizeAnswer),
  };
}

export function normalizeSearchHit(value: unknown): QaSearchHit {
  const raw = record(value);
  return {
    turnId: stringValue(read(raw, "turn_id", "turnId")),
    sessionId: stringValue(read(raw, "session_id", "sessionId")),
    sessionTitle: stringValue(
      read(raw, "session_title", "sessionTitle"),
      "Research session",
    ),
    question: stringValue(read(raw, "question")),
    snippet: stringValue(read(raw, "snippet")),
    score: numberValue(read(raw, "score")),
    createdAt: stringValue(read(raw, "created_at", "createdAt"), new Date().toISOString()),
  };
}

function normalizeBatchItem(value: unknown): ImportBatchItem {
  const raw = record(value);
  const jobValue = read(raw, "job");
  return {
    id: stringValue(read(raw, "id")),
    sourceType:
      stringValue(read(raw, "source_type", "sourceType")) === "url"
        ? "url"
        : "local_file",
    sourceLabel: stringValue(read(raw, "source_label", "sourceLabel"), "Source"),
    status: normalizeJobState(read(raw, "status")),
    errorMessage: optionalString(read(raw, "error_message", "errorMessage")),
    job: jobValue ? normalizeJob(jobValue) : undefined,
  };
}

export function normalizeBatch(value: unknown): ImportBatch {
  const raw = record(value);
  const statusValue = stringValue(read(raw, "status"), "queued");
  return {
    id: stringValue(read(raw, "id")),
    status: ["running", "succeeded", "partial", "failed"].includes(statusValue)
      ? (statusValue as ImportBatch["status"])
      : "queued",
    totalItems: numberValue(read(raw, "total_items", "totalItems")),
    items: array(read(raw, "items")).map(normalizeBatchItem),
    createdAt: stringValue(read(raw, "created_at", "createdAt"), new Date().toISOString()),
    updatedAt: stringValue(read(raw, "updated_at", "updatedAt"), new Date().toISOString()),
  };
}

function normalizeMemorySupport(value: unknown) {
  const raw = record(value);
  return {
    turnId: stringValue(read(raw, "turn_id", "turnId")),
    sessionId: stringValue(read(raw, "session_id", "sessionId")),
    question: stringValue(read(raw, "question")),
    createdAt: stringValue(read(raw, "created_at", "createdAt"), new Date().toISOString()),
  };
}

function normalizeMemoryTopic(value: unknown): ResearchMemoryTopic {
  const raw = record(value);
  return {
    id: stringValue(read(raw, "id")),
    topicKey: stringValue(read(raw, "topic_key", "topicKey")),
    label: stringValue(read(raw, "display_label", "label"), "Topic"),
    firstSeenAt: stringValue(
      read(raw, "first_seen_at", "firstSeenAt"),
      new Date().toISOString(),
    ),
    lastSeenAt: stringValue(
      read(raw, "last_seen_at", "lastSeenAt"),
      new Date().toISOString(),
    ),
    turnCount: numberValue(read(raw, "turn_count", "turnCount")),
    status:
      stringValue(read(raw, "status")) === "archived" ? "archived" : "active",
    supports: array(read(raw, "supports")).map(normalizeMemorySupport),
  };
}

export function normalizeMemoryTrait(value: unknown): ResearchMemoryTrait {
  const raw = record(value);
  const source = stringValue(read(raw, "source"), "heuristic");
  const status = stringValue(read(raw, "status"), "inferred");
  return {
    id: stringValue(read(raw, "id")),
    kind: stringValue(read(raw, "trait_kind", "kind")),
    label: stringValue(read(raw, "label")),
    summary: stringValue(read(raw, "summary")),
    confidence: numberValue(read(raw, "confidence")),
    source: ["model", "user"].includes(source)
      ? (source as ResearchMemoryTrait["source"])
      : "heuristic",
    status: ["confirmed", "edited", "deleted"].includes(status)
      ? (status as ResearchMemoryTrait["status"])
      : "inferred",
    createdAt: stringValue(read(raw, "created_at", "createdAt"), new Date().toISOString()),
    updatedAt: stringValue(read(raw, "updated_at", "updatedAt"), new Date().toISOString()),
    supports: array(read(raw, "supports")).map(normalizeMemorySupport),
  };
}

function normalizeMemorySnapshot(value: unknown): ResearchMemorySnapshot | undefined {
  if (!value) return undefined;
  const raw = record(value);
  return {
    id: stringValue(read(raw, "id")),
    summary: stringValue(
      read(raw, "recent_exploration_summary", "summary"),
      "No research questions have been recorded yet.",
    ),
    attentionDeltas: array(read(raw, "attention_deltas", "attentionDeltas")).map(
      (item) => {
        const delta = record(item);
        return {
          topicKey: stringValue(read(delta, "topic_key", "topicKey")),
          label: stringValue(read(delta, "label"), "Topic"),
          recentCount: numberValue(read(delta, "recent_count", "recentCount")),
          previousCount: numberValue(
            read(delta, "previous_count", "previousCount"),
          ),
          delta: numberValue(read(delta, "delta")),
        };
      },
    ),
    unresolvedPatterns: array(
      read(raw, "unresolved_patterns", "unresolvedPatterns"),
    ).map((item) => {
      const pattern = record(item);
      return {
        topicKey: stringValue(read(pattern, "topic_key", "topicKey")),
        label: stringValue(read(pattern, "label"), "Topic"),
        questionCount: numberValue(read(pattern, "question_count", "questionCount")),
        turnIds: array(read(pattern, "turn_ids", "turnIds"))
          .map((turnId) => optionalString(turnId))
          .filter((turnId): turnId is string => Boolean(turnId)),
      };
    }),
    createdAt: stringValue(read(raw, "created_at", "createdAt"), new Date().toISOString()),
  };
}

export function normalizeResearchMemory(value: unknown): ResearchMemoryOverview {
  const raw = record(value);
  return {
    topics: array(read(raw, "topics")).map(normalizeMemoryTopic),
    traits: array(read(raw, "traits")).map(normalizeMemoryTrait),
    snapshot: normalizeMemorySnapshot(read(raw, "snapshot")),
    questionCount: numberValue(read(raw, "question_count", "questionCount")),
    refreshedAt: optionalString(read(raw, "refreshed_at", "refreshedAt")),
  };
}

function normalizePathStep(value: unknown, index: number): GraphPathStep {
  const raw = record(value);
  const source = record(read(raw, "source", "from_node"));
  const target = record(read(raw, "target", "to_node"));
  return {
    id: stringValue(read(raw, "id", "edge_id"), `path-${index}`),
    from: stringValue(
      read(raw, "from", "source_name", "source_label", "source_node_id") ??
        read(source, "name", "label"),
      "Unknown node",
    ),
    relation: stringValue(read(raw, "relation", "predicate", "edge_type"), "RELATED_TO"),
    to: stringValue(
      read(raw, "to", "target_name", "target_label", "target_node_id") ??
        read(target, "name", "label"),
      "Unknown node",
    ),
  };
}

export function normalizeAudit(value: unknown): AuditMetadata {
  const raw = record(value);
  return {
    extractionRunId: optionalString(
      read(raw, "extraction_run_id", "extractionRunId", "run_id", "id"),
    ),
    provider: optionalString(read(raw, "provider")),
    model: optionalString(read(raw, "model", "model_id")),
    promptVersion: optionalString(read(raw, "prompt_version", "promptVersion")),
    schemaVersion: optionalString(read(raw, "schema_version", "schemaVersion")),
    generatedAt: optionalString(read(raw, "generated_at", "generatedAt", "created_at")),
  };
}

export function normalizeEvidence(value: unknown): EvidenceDetail {
  const raw = record(value);
  const source = record(read(raw, "source"));
  const location = record(read(raw, "location"));
  const page = numberValue(read(raw, "page", "page_number") ?? read(location, "page"));
  const rawSection =
    read(raw, "section", "heading_path") ?? read(location, "section", "heading");
  const section = Array.isArray(rawSection)
    ? rawSection.map((part) => stringValue(part)).filter(Boolean).join(" › ")
    : optionalString(rawSection);

  return {
    id: stringValue(read(raw, "id", "evidence_id")),
    citationLabel: stringValue(read(raw, "citation_label", "citationLabel", "label"), "1"),
    documentId: stringValue(read(raw, "document_id", "documentId") ?? read(source, "id")),
    documentTitle: stringValue(
      read(raw, "document_title", "documentTitle", "title") ?? read(source, "title"),
      "Untitled document",
    ),
    documentVersion: numberValue(
      read(raw, "document_version", "documentVersion", "version"),
      1,
    ),
    sourceType: normalizeSourceType(
      [
        read(raw, "media_type"),
        read(raw, "original_filename"),
        read(raw, "source_type", "sourceType"),
        read(source, "type"),
      ]
        .filter(Boolean)
        .join(" "),
    ),
    sourceUrl: optionalString(
      read(raw, "content_url", "contentUrl") ??
        read(raw, "source_uri", "source_url", "sourceUrl", "url") ??
        read(source, "url"),
    ),
    page: page || undefined,
    section,
    locationLabel: stringValue(
      read(raw, "location_label", "locationLabel"),
      page ? `Page ${page}` : section ?? "Source excerpt",
    ),
    excerpt: stringValue(read(raw, "excerpt", "text", "quote")),
    contextBefore: optionalString(read(raw, "context_before", "contextBefore")),
    contextAfter: optionalString(read(raw, "context_after", "contextAfter")),
    path: array(read(raw, "path", "graph_path", "graphPath")).map(normalizePathStep),
    audit: normalizeAudit(read(raw, "audit", "metadata", "extraction_run")),
  };
}

function titleCase(value: string): string {
  return value
    .replace(/[_-]/g, " ")
    .replace(/\b\w/g, (letter) => letter.toUpperCase());
}
