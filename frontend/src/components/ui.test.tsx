import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { CitationButtons, ErrorNotice } from "./ui";

describe("shared UI components", () => {
  it("renders citation controls with the document location in their title", () => {
    const markup = renderToStaticMarkup(
      <CitationButtons
        citations={[
          {
            id: "assertion-1",
            evidenceId: "evidence-1",
            label: "1",
            documentTitle: "Graph Engineering",
            location: "Page 7",
          },
        ]}
        onSelect={() => undefined}
      />,
    );

    expect(markup).toContain('aria-label="Open source 1"');
    expect(markup).toContain('title="Graph Engineering · Page 7"');
    expect(markup).toContain(">1</button>");
  });

  it("exposes errors as an alert with a retry action", () => {
    const markup = renderToStaticMarkup(
      <ErrorNotice
        title="Library unavailable"
        message="The API could not be reached."
        onRetry={() => undefined}
      />,
    );

    expect(markup).toContain('role="alert"');
    expect(markup).toContain("Library unavailable");
    expect(markup).toContain("Try again");
  });
});
