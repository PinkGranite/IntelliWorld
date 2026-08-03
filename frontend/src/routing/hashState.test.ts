import { describe, expect, it } from "vitest";
import { parseHash, routeWith, serializeHash } from "./hashState";

describe("workspace hash state", () => {
  it("round-trips an Ask deep link with contextual evidence", () => {
    const hash = serializeHash({
      workspace: "ask",
      sessionId: "session-1",
      turnId: "turn-2",
      evidenceId: "evidence-3",
      assertionId: "assertion-4",
    });

    expect(parseHash(hash)).toEqual({
      workspace: "ask",
      sessionId: "session-1",
      turnId: "turn-2",
      evidenceId: "evidence-3",
      assertionId: "assertion-4",
      documentId: undefined,
      importOpen: false,
      topicId: undefined,
    });
  });

  it("restores Knowledge Base import and document state", () => {
    expect(parseHash("#/library?document=doc-1&import=1")).toMatchObject({
      workspace: "library",
      documentId: "doc-1",
      importOpen: true,
    });
    expect(parseHash("#/import")).toMatchObject({
      workspace: "library",
      importOpen: true,
    });
  });

  it("restores Research Memory topic selection and preserves other state", () => {
    const current = parseHash("#/ask?session=session-1&turn=turn-1");
    const next = routeWith(current, {
      workspace: "memory",
      topicId: "topic-1",
      evidenceId: undefined,
    });

    expect(parseHash(serializeHash(next))).toMatchObject({
      workspace: "memory",
      sessionId: "session-1",
      turnId: "turn-1",
      topicId: "topic-1",
    });
  });

  it("keeps legacy evidence links restorable", () => {
    expect(parseHash("#/evidence/evidence-legacy")).toMatchObject({
      workspace: "ask",
      evidenceId: "evidence-legacy",
    });
  });
});
