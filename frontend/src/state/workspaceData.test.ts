import { describe, expect, it } from "vitest";
import type { ImportBatch } from "../types";
import {
  batchAttentionCount,
  isBatchActive,
  replaceBatch,
  WorkspaceScrollStore,
} from "./workspaceData";

function batch(
  id: string,
  status: ImportBatch["status"],
  updatedAt: string,
): ImportBatch {
  return {
    id,
    status,
    totalItems: 1,
    items: [],
    createdAt: updatedAt,
    updatedAt,
  };
}

describe("shell-owned workspace data", () => {
  it("keeps queued and running batches active outside the Library view", () => {
    expect(isBatchActive(batch("queued", "queued", "2026-01-01"))).toBe(true);
    expect(isBatchActive(batch("running", "running", "2026-01-01"))).toBe(true);
    expect(isBatchActive(batch("done", "succeeded", "2026-01-01"))).toBe(false);
  });

  it("counts active and attention-required batches", () => {
    expect(
      batchAttentionCount([
        batch("a", "running", "2026-01-01"),
        batch("b", "partial", "2026-01-02"),
        batch("c", "failed", "2026-01-03"),
        batch("d", "succeeded", "2026-01-04"),
      ]),
    ).toBe(3);
  });

  it("rehydrates an updated batch without duplicating it", () => {
    const restored = replaceBatch(
      [
        batch("a", "queued", "2026-01-01T00:00:00Z"),
        batch("b", "succeeded", "2026-01-02T00:00:00Z"),
      ],
      batch("a", "running", "2026-01-03T00:00:00Z"),
    );

    expect(restored.map((item) => item.id)).toEqual(["a", "b"]);
    expect(restored[0].status).toBe("running");
  });

  it("restores reading positions independently by session and turn key", () => {
    const store = new WorkspaceScrollStore();
    store.save("session-1:turn-1", 420);
    store.save("session-1:turn-2", 80);

    expect(store.read("session-1:turn-1")).toBe(420);
    expect(store.read("session-1:turn-2")).toBe(80);
    expect(store.read("session-2:turn-1")).toBeUndefined();
  });
});
