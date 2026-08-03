import { describe, expect, it } from "vitest";
import { activeMaterialMention, removeMaterialMention } from "./materialScope";

describe("material scope mention", () => {
  it("recognizes a title query with spaces", () => {
    expect(activeMaterialMention("Compare @Graph Engineering", 26)).toEqual({
      start: 8,
      end: 26,
      query: "Graph Engineering",
    });
  });

  it("does not treat inline email-like text as a material mention", () => {
    expect(activeMaterialMention("name@example.com", 16)).toBeUndefined();
  });

  it("removes only the selected mention text", () => {
    expect(
      removeMaterialMention("Compare @Graph with prior work", {
        start: 8,
        end: 14,
        query: "Graph",
      }),
    ).toEqual({ value: "Compare with prior work", cursor: 8 });
  });
});
