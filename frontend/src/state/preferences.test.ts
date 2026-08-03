import { describe, expect, it, vi } from "vitest";
import {
  DEFAULT_PREFERENCES,
  readPreferences,
  writePreferences,
} from "./preferences";

describe("workspace preferences", () => {
  it("merges valid stored values with safe defaults", () => {
    const storage = {
      getItem: vi.fn(() => JSON.stringify({ includeModelPrior: false })),
    };

    expect(readPreferences(storage)).toEqual({
      includeModelPrior: false,
      compactLayout: DEFAULT_PREFERENCES.compactLayout,
    });
  });

  it("falls back when stored data is invalid", () => {
    expect(readPreferences({ getItem: () => "not-json" })).toEqual(
      DEFAULT_PREFERENCES,
    );
  });

  it("persists the complete preference set", () => {
    const setItem = vi.fn();
    writePreferences(
      { includeModelPrior: false, compactLayout: true },
      { setItem },
    );

    expect(setItem).toHaveBeenCalledWith(
      "intelliworld.workspace-preferences.v1",
      JSON.stringify({ includeModelPrior: false, compactLayout: true }),
    );
  });
});
