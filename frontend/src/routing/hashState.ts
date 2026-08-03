import type { ViewId } from "../types";

export interface WorkspaceRoute {
  workspace: ViewId;
  sessionId?: string;
  turnId?: string;
  evidenceId?: string;
  assertionId?: string;
  documentId?: string;
  importOpen?: boolean;
  topicId?: string;
}

export function parseHash(hash = window.location.hash): WorkspaceRoute {
  const value = hash.replace(/^#\/?/, "");
  const [rawPath = "", rawQuery = ""] = value.split("?", 2);
  const legacyParts = rawPath.split("/").filter(Boolean);
  const rawWorkspace = legacyParts[0];
  const params = new URLSearchParams(rawQuery);
  const workspace: ViewId =
    rawWorkspace === "memory"
      ? "memory"
      : rawWorkspace === "library" || rawWorkspace === "import"
        ? "library"
        : "ask";
  const legacyEvidence =
    rawWorkspace === "evidence" ? legacyParts[1] : undefined;
  return {
    workspace,
    sessionId: params.get("session") ?? undefined,
    turnId: params.get("turn") ?? undefined,
    evidenceId: params.get("evidence") ?? legacyEvidence,
    assertionId: params.get("assertion") ?? params.get("assertion_id") ?? undefined,
    documentId: params.get("document") ?? undefined,
    importOpen: params.get("import") === "1" || rawWorkspace === "import",
    topicId: params.get("topic") ?? undefined,
  };
}

export function serializeHash(route: WorkspaceRoute): string {
  const params = new URLSearchParams();
  if (route.sessionId) params.set("session", route.sessionId);
  if (route.turnId) params.set("turn", route.turnId);
  if (route.evidenceId) params.set("evidence", route.evidenceId);
  if (route.assertionId) params.set("assertion", route.assertionId);
  if (route.documentId) params.set("document", route.documentId);
  if (route.importOpen) params.set("import", "1");
  if (route.topicId) params.set("topic", route.topicId);
  const query = params.toString();
  return `#/${route.workspace}${query ? `?${query}` : ""}`;
}

export function routeWith(
  current: WorkspaceRoute,
  update: Partial<WorkspaceRoute>,
): WorkspaceRoute {
  return { ...current, ...update };
}
