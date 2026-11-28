import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, describe, expect, it } from "vitest";
import App from "./App";

describe("App", () => {
  let container: HTMLDivElement;
  let root: ReturnType<typeof createRoot>;

  afterEach(() => {
    if (root) {
      act(() => root.unmount());
    }
    container?.remove();
  });

  it("shows the ALITA Phase 0 landing page", () => {
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);

    act(() => root.render(<App />));

    expect(container.textContent).toContain(
      "Assessment with evidence. Learning with purpose.",
    );
    expect(container.textContent).toContain("Phase 0 foundation.");
    expect(container.querySelector("a")?.getAttribute("href")).toBe(
      "http://localhost:8000/health/ready",
    );
  });
});
