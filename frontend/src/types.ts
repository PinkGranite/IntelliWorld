export type ViewId = "ask" | "memory" | "library";

export interface StageConfiguration {
  provider: string;
  model: string;
  temperature: number;
  maxTokens: number;
  dimension?: number;
  timeoutSeconds: number;
  maxRetries: number;
}

export interface ActiveConfiguration {
  models: Record<string, StageConfiguration>;
  limits: Record<string, number>;
  modelOverridesActive: boolean;
}

export type JobState =
  | "queued"
  | "running"
  | "completed"
  | "failed"
  | "duplicate"
  | "cancelled";

export type StageState = "waiting" | "running" | "completed" | "failed" | "skipped";

export type DocumentState =
  | "queued"
  | "processing"
  | "ready"
  | "failed"
  | "partial"
  | "removed";

export type SourceType = "pdf" | "html" | "markdown" | "text" | "unknown";

export interface IngestionStage {
  name: "parse" | "extract" | "resolve" | "publish" | string;
  label: string;
  status: StageState;
  message?: string;
  startedAt?: string;
  completedAt?: string;
}

export interface IngestionJob {
  id: string;
  status: JobState;
  sourceName: string;
  documentId?: string;
  duplicateOfDocumentId?: string;
  stages: IngestionStage[];
  message?: string;
  createdAt: string;
  updatedAt?: string;
}

export interface ResearchObjectCount {
  label: string;
  count: number;
}

export interface ResearchObject {
  id: string;
  type: string;
  name: string;
  description?: string;
}

export interface DocumentSummary {
  id: string;
  title: string;
  sourceType: SourceType;
  sourceLabel: string;
  status: DocumentState;
  importedAt: string;
  version: number;
  warning?: string;
  authors?: string[];
  objectCount?: number;
}

export interface DocumentDetail extends DocumentSummary {
  sourceUrl?: string;
  contentHash?: string;
  activeVersionId?: string;
  pageCount?: number;
  abstract?: string;
  objectCounts: ResearchObjectCount[];
  researchObjects: ResearchObject[];
  lastRun?: AuditMetadata;
}

export interface DocumentList {
  items: DocumentSummary[];
  total: number;
}

export interface CitationRef {
  id: string;
  label: string;
  evidenceId: string;
  assertionId?: string;
  documentTitle?: string;
  location?: string;
}

export interface AnswerSegment {
  id: string;
  text: string;
  origin: "knowledge_base" | "model_prior";
  citations: CitationRef[];
  graphPathIds?: string[];
}

export interface ConflictItem {
  id: string;
  relation: "CONTRADICTS" | "QUALIFIES" | "SUPPORTS" | string;
  statement: string;
  citations: CitationRef[];
}

export interface QaAnswer {
  id: string;
  sessionId: string;
  question: string;
  knowledgeBaseAnswer: AnswerSegment[];
  conflicts: ConflictItem[];
  coverageNote?: string;
  modelPriorSupplement: AnswerSegment[];
  createdAt: string;
  materialScope: MaterialScopeItem[];
  crossMaterialSynthesis: boolean;
  audit?: {
    passed?: boolean;
    queryPlanning?: {
      referencedPriorTurnIds: string[];
      memorySignalIdsUsed: string[];
      rankingHints: string[];
      reasoningNotes: string[];
      fallbackUsed: boolean;
    };
  };
}

export interface MaterialScopeItem {
  documentId: string;
  title: string;
  documentVersionId: string;
  versionNumber: number;
  selectedOrder: number;
}

export interface MaterialSuggestion extends MaterialScopeItem {
  sourceLabel: string;
}

export interface QaSessionSummary {
  id: string;
  title: string;
  turnCount: number;
  createdAt: string;
  updatedAt: string;
  lastTurnAt?: string;
}

export interface QaSessionDetail extends QaSessionSummary {
  turns: QaAnswer[];
}

export interface QaSearchHit {
  turnId: string;
  sessionId: string;
  sessionTitle: string;
  question: string;
  snippet: string;
  score: number;
  createdAt: string;
}

export interface ImportBatchItem {
  id: string;
  sourceType: "local_file" | "url";
  sourceLabel: string;
  status: JobState;
  errorMessage?: string;
  job?: IngestionJob;
}

export interface ImportBatch {
  id: string;
  status: "queued" | "running" | "succeeded" | "partial" | "failed";
  totalItems: number;
  items: ImportBatchItem[];
  createdAt: string;
  updatedAt: string;
}

export interface MemorySupport {
  turnId: string;
  sessionId: string;
  question: string;
  createdAt: string;
}

export interface ResearchMemoryTopic {
  id: string;
  topicKey: string;
  label: string;
  firstSeenAt: string;
  lastSeenAt: string;
  turnCount: number;
  status: "active" | "archived";
  supports: MemorySupport[];
}

export interface ResearchMemoryTrait {
  id: string;
  kind: string;
  label: string;
  summary: string;
  confidence: number;
  source: "heuristic" | "model" | "user";
  status: "inferred" | "confirmed" | "edited" | "deleted";
  createdAt: string;
  updatedAt: string;
  supports: MemorySupport[];
}

export interface ResearchMemorySnapshot {
  id: string;
  summary: string;
  attentionDeltas: Array<{
    topicKey: string;
    label: string;
    recentCount: number;
    previousCount: number;
    delta: number;
  }>;
  unresolvedPatterns: Array<{
    topicKey: string;
    label: string;
    questionCount: number;
    turnIds: string[];
  }>;
  createdAt: string;
}

export interface ResearchMemoryOverview {
  topics: ResearchMemoryTopic[];
  traits: ResearchMemoryTrait[];
  snapshot?: ResearchMemorySnapshot;
  questionCount: number;
  refreshedAt?: string;
}

export interface GraphPathStep {
  id: string;
  from: string;
  relation: string;
  to: string;
}

export interface AuditMetadata {
  extractionRunId?: string;
  provider?: string;
  model?: string;
  promptVersion?: string;
  schemaVersion?: string;
  generatedAt?: string;
}

export interface EvidenceDetail {
  id: string;
  citationLabel: string;
  documentId: string;
  documentTitle: string;
  documentVersion: number;
  sourceType: SourceType;
  sourceUrl?: string;
  page?: number;
  section?: string;
  locationLabel: string;
  excerpt: string;
  contextBefore?: string;
  contextAfter?: string;
  path: GraphPathStep[];
  audit: AuditMetadata;
}

export interface ApiErrorBody {
  detail?: string | { message?: string };
  message?: string;
  request_id?: string;
}
