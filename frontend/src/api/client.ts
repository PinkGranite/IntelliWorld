import type {
  ActiveConfiguration,
  ApiErrorBody,
  DocumentDetail,
  DocumentList,
  EvidenceDetail,
  ImportBatch,
  IngestionJob,
  MaterialSuggestion,
  QaAnswer,
  QaSearchHit,
  QaSessionDetail,
  QaSessionSummary,
  ResearchMemoryOverview,
  ResearchMemoryTrait,
} from "../types";
import {
  normalizeAnswer,
  normalizeBatch,
  normalizeDocumentDetail,
  normalizeDocumentList,
  normalizeEvidence,
  normalizeJob,
  normalizeMemoryTrait,
  normalizeResearchMemory,
  normalizeSearchHit,
  normalizeSessionDetail,
  normalizeSessionSummary,
} from "./normalizers";

const API_BASE = (import.meta.env.VITE_API_BASE_URL ?? "/api").replace(/\/$/, "");

export class ApiError extends Error {
  readonly status: number;
  readonly requestId?: string;

  constructor(message: string, status: number, requestId?: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.requestId = requestId;
  }
}

interface RequestOptions extends RequestInit {
  timeoutMs?: number;
}

async function request(path: string, options: RequestOptions = {}): Promise<unknown> {
  const { timeoutMs = 30_000, ...fetchOptions } = options;
  const controller = new AbortController();
  const timeout = window.setTimeout(() => controller.abort(), timeoutMs);

  try {
    const response = await fetch(`${API_BASE}${path}`, {
      ...fetchOptions,
      headers:
        fetchOptions.body instanceof FormData
          ? fetchOptions.headers
          : {
              Accept: "application/json",
              "Content-Type": "application/json",
              ...fetchOptions.headers,
            },
      signal: controller.signal,
    });

    if (response.status === 204) return undefined;

    const contentType = response.headers.get("content-type") ?? "";
    const payload = contentType.includes("application/json")
      ? await response.json()
      : await response.text();

    if (!response.ok) {
      const body = (typeof payload === "object" ? payload : {}) as ApiErrorBody;
      const nestedDetail =
        typeof body.detail === "object" ? body.detail.message : body.detail;
      throw new ApiError(
        nestedDetail ||
          body.message ||
          (typeof payload === "string" && payload) ||
          `Request failed (${response.status})`,
        response.status,
        body.request_id ?? response.headers.get("x-request-id") ?? undefined,
      );
    }

    return payload;
  } catch (error) {
    if (error instanceof ApiError) throw error;
    if (error instanceof DOMException && error.name === "AbortError") {
      throw new ApiError("The request took too long. Please try again.", 408);
    }
    throw new ApiError(
      "Could not reach IntelliWorld. Check that the API is running and try again.",
      0,
    );
  } finally {
    window.clearTimeout(timeout);
  }
}

export const api = {
  async getActiveConfiguration(): Promise<ActiveConfiguration> {
    return normalizeActiveConfiguration(await request("/config/active"));
  },

  async updateModelConfiguration(
    models: ActiveConfiguration["models"],
  ): Promise<ActiveConfiguration> {
    const payload = Object.fromEntries(
      Object.entries(models).map(([stage, value]) => [
        stage,
        {
          provider: value.provider,
          model: value.model,
          temperature: value.temperature,
          max_tokens: value.maxTokens,
          dimension: value.dimension ?? null,
          timeout_seconds: value.timeoutSeconds,
          max_retries: value.maxRetries,
        },
      ]),
    );
    return normalizeActiveConfiguration(
      await request("/config/models", {
        method: "PUT",
        body: JSON.stringify({ models: payload }),
      }),
    );
  },

  async resetModelConfiguration(): Promise<ActiveConfiguration> {
    return normalizeActiveConfiguration(
      await request("/config/models", { method: "DELETE" }),
    );
  },

  async importFile(file: File): Promise<IngestionJob> {
    const form = new FormData();
    form.append("file", file);
    const job = normalizeJob(
      await request("/imports/file", {
        method: "POST",
        body: form,
        timeoutMs: 60_000,
      }),
    );
    return { ...job, sourceName: file.name };
  },

  async importUrl(url: string): Promise<IngestionJob> {
    const job = normalizeJob(
      await request("/imports/url", {
        method: "POST",
        body: JSON.stringify({ url }),
      }),
    );
    return { ...job, sourceName: url };
  },

  async createImportBatch(files: File[], urls: string[]): Promise<ImportBatch> {
    const form = new FormData();
    files.forEach((file) => form.append("files", file));
    form.append("urls", JSON.stringify(urls));
    return normalizeBatch(
      await request("/import-batches", {
        method: "POST",
        body: form,
        timeoutMs: 120_000,
      }),
    );
  },

  async getImportBatches(): Promise<ImportBatch[]> {
    const raw = (await request("/import-batches")) as {
      items?: unknown[];
    };
    return Array.isArray(raw?.items) ? raw.items.map(normalizeBatch) : [];
  },

  async retryImportBatchItem(itemId: string): Promise<ImportBatch> {
    return normalizeBatch(
      await request(
        `/import-batches/items/${encodeURIComponent(itemId)}/retry`,
        { method: "POST" },
      ),
    );
  },

  async getJob(id: string): Promise<IngestionJob> {
    return normalizeJob(await request(`/jobs/${encodeURIComponent(id)}`));
  },

  async getDocuments(query = "", status = "all"): Promise<DocumentList> {
    const params = new URLSearchParams();
    if (query.trim()) params.set("q", query.trim());
    if (status !== "all") params.set("status", status);
    const suffix = params.size ? `?${params}` : "";
    return normalizeDocumentList(await request(`/documents${suffix}`));
  },

  async getDocument(id: string): Promise<DocumentDetail> {
    return normalizeDocumentDetail(
      await request(`/documents/${encodeURIComponent(id)}`),
    );
  },

  async reprocessDocument(id: string): Promise<IngestionJob> {
    return normalizeJob(
      await request(`/documents/${encodeURIComponent(id)}/reprocess`, {
        method: "POST",
        body: JSON.stringify({ force: false }),
      }),
    );
  },

  async deleteDocument(id: string): Promise<void> {
    await request(`/documents/${encodeURIComponent(id)}`, { method: "DELETE" });
  },

  async ask(
    question: string,
    includeModelPrior: boolean,
    sessionId?: string,
    documentIds: string[] = [],
  ): Promise<QaAnswer> {
    return normalizeAnswer(
      await request("/qa/ask", {
        method: "POST",
        body: JSON.stringify({
          question,
          include_model_prior: includeModelPrior,
          session_id: sessionId || undefined,
          document_ids: documentIds,
        }),
        timeoutMs: 90_000,
      }),
    );
  },

  async getQaMaterials(query = "", limit = 10): Promise<MaterialSuggestion[]> {
    const params = new URLSearchParams({ q: query, limit: String(limit) });
    const raw = (await request(`/qa/materials?${params}`)) as { items?: unknown[] };
    return Array.isArray(raw.items)
      ? raw.items.map((value, index) => {
          const item = value as Record<string, unknown>;
          return {
            documentId: String(item.document_id ?? ""),
            title: String(item.title ?? "Untitled material"),
            documentVersionId: String(item.document_version_id ?? ""),
            versionNumber: Number(item.version_number ?? 1),
            selectedOrder: index,
            sourceLabel: String(item.source_label ?? item.title ?? ""),
          };
        })
      : [];
  },

  async createQaSession(title?: string): Promise<QaSessionSummary> {
    return normalizeSessionSummary(
      await request("/qa/sessions", {
        method: "POST",
        body: JSON.stringify({ title: title || null }),
      }),
    );
  },

  async getQaSessions(): Promise<QaSessionSummary[]> {
    const raw = (await request("/qa/sessions")) as { items?: unknown[] };
    return Array.isArray(raw?.items)
      ? raw.items.map(normalizeSessionSummary)
      : [];
  },

  async getQaSession(id: string): Promise<QaSessionDetail> {
    return normalizeSessionDetail(
      await request(`/qa/sessions/${encodeURIComponent(id)}`),
    );
  },

  async searchQa(query: string): Promise<QaSearchHit[]> {
    const raw = (await request(
      `/qa/search?q=${encodeURIComponent(query)}`,
    )) as { items?: unknown[] };
    return Array.isArray(raw?.items) ? raw.items.map(normalizeSearchHit) : [];
  },

  async getResearchMemory(): Promise<ResearchMemoryOverview> {
    return normalizeResearchMemory(await request("/research-memory"));
  },

  async refreshResearchMemory(): Promise<ResearchMemoryOverview> {
    return normalizeResearchMemory(
      await request("/research-memory/refresh", { method: "POST" }),
    );
  },

  async updateResearchMemoryTrait(
    id: string,
    update: {
      label?: string;
      summary?: string;
      status?: "confirmed" | "edited" | "deleted";
    },
  ): Promise<ResearchMemoryTrait> {
    return normalizeMemoryTrait(
      await request(`/research-memory/traits/${encodeURIComponent(id)}`, {
        method: "PATCH",
        body: JSON.stringify(update),
      }),
    );
  },

  async deleteResearchMemoryTrait(id: string): Promise<void> {
    await request(`/research-memory/traits/${encodeURIComponent(id)}`, {
      method: "DELETE",
    });
  },

  async getEvidence(id: string, assertionId?: string): Promise<EvidenceDetail> {
    const query = assertionId
      ? `?assertion_id=${encodeURIComponent(assertionId)}`
      : "";
    return normalizeEvidence(
      await request(`/evidence/${encodeURIComponent(id)}${query}`),
    );
  },
};

function normalizeActiveConfiguration(value: unknown): ActiveConfiguration {
  const raw = value as {
    models?: Record<string, Record<string, unknown>>;
    limits?: Record<string, unknown>;
    model_overrides_active?: unknown;
  };
  const models = Object.fromEntries(
    Object.entries(raw.models ?? {}).map(([stage, model]) => [
      stage,
      {
        provider: String(model.provider ?? "unknown"),
        model: String(model.model ?? "unknown"),
        temperature: Number(model.temperature ?? 0),
        maxTokens: Number(model.max_tokens ?? 0),
        dimension:
          model.dimension === null || model.dimension === undefined
            ? undefined
            : Number(model.dimension),
        timeoutSeconds: Number(model.timeout_seconds ?? 0),
        maxRetries: Number(model.max_retries ?? 0),
      },
    ]),
  );
  const limits = Object.fromEntries(
    Object.entries(raw.limits ?? {}).map(([name, limit]) => [name, Number(limit)]),
  );
  return {
    models,
    limits,
    modelOverridesActive: raw.model_overrides_active === true,
  };
}

export function getErrorMessage(error: unknown): string {
  if (error instanceof Error) return error.message;
  return "Something went wrong. Please try again.";
}
