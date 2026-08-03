export interface WorkspacePreferences {
  includeModelPrior: boolean;
  compactLayout: boolean;
}

export const DEFAULT_PREFERENCES: WorkspacePreferences = {
  includeModelPrior: true,
  compactLayout: false,
};

const STORAGE_KEY = "intelliworld.workspace-preferences.v1";

export function readPreferences(
  storage: Pick<Storage, "getItem"> | undefined = getBrowserStorage(),
): WorkspacePreferences {
  if (!storage) return DEFAULT_PREFERENCES;

  try {
    const stored = storage.getItem(STORAGE_KEY);
    if (!stored) return DEFAULT_PREFERENCES;
    const value = JSON.parse(stored) as Partial<WorkspacePreferences>;
    return {
      includeModelPrior:
        typeof value.includeModelPrior === "boolean"
          ? value.includeModelPrior
          : DEFAULT_PREFERENCES.includeModelPrior,
      compactLayout:
        typeof value.compactLayout === "boolean"
          ? value.compactLayout
          : DEFAULT_PREFERENCES.compactLayout,
    };
  } catch {
    return DEFAULT_PREFERENCES;
  }
}

export function writePreferences(
  preferences: WorkspacePreferences,
  storage: Pick<Storage, "setItem"> | undefined = getBrowserStorage(),
): void {
  if (!storage) return;
  try {
    storage.setItem(STORAGE_KEY, JSON.stringify(preferences));
  } catch {
    // Preferences are optional when browser storage is unavailable.
  }
}

function getBrowserStorage(): Storage | undefined {
  return typeof window === "undefined" ? undefined : window.localStorage;
}
