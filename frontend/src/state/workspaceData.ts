import type { ImportBatch } from "../types";

const ACTIVE_BATCH_STATES = new Set<ImportBatch["status"]>(["queued", "running"]);

export function isBatchActive(batch: ImportBatch): boolean {
  return ACTIVE_BATCH_STATES.has(batch.status);
}

export function batchAttentionCount(batches: ImportBatch[]): number {
  return batches.filter(
    (batch) =>
      isBatchActive(batch) ||
      batch.status === "failed" ||
      batch.status === "partial",
  ).length;
}

export function replaceBatch(
  batches: ImportBatch[],
  updated: ImportBatch,
): ImportBatch[] {
  return [
    updated,
    ...batches.filter((batch) => batch.id !== updated.id),
  ].sort((left, right) => right.updatedAt.localeCompare(left.updatedAt));
}

export class WorkspaceScrollStore {
  private readonly positions = new Map<string, number>();

  save(key: string, position: number): void {
    this.positions.set(key, position);
  }

  read(key: string): number | undefined {
    return this.positions.get(key);
  }
}
