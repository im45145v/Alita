import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import AssignmentNew from "./AssignmentNew";

function respond(body: unknown, status = 200) {
  return Promise.resolve(
    new Response(JSON.stringify(body), {
      status,
      headers: { "content-type": "application/json" },
    }),
  );
}

const criterion = (key: string, name: string, max_marks: number) => ({
  key,
  name,
  description: `${name} description`,
  max_marks,
  evidence_source: "document",
  descriptors: { Exemplary: "Strong" },
});

const catalog = {
  kinds: { term_project: "Term project" },
  templates: [
    {
      code: "mba_term_project",
      name: "MBA term project",
      description: "Default",
      kinds: ["term_project"],
      criteria: [criterion("problem", "Problem definition", 100)],
    },
  ],
  optional_criteria: [
    criterion(
      "creativity_original_thinking",
      "Creativity & original thinking",
      10,
    ),
  ],
};

function button(container: HTMLElement, label: string): HTMLButtonElement {
  const found = [...container.querySelectorAll("button")].find(
    (b) => b.textContent === label,
  );
  if (!found) throw new Error(`No button ${label}`);
  return found;
}

const names = (container: HTMLElement) =>
  [
    ...container.querySelectorAll<HTMLInputElement>(
      'input[aria-label="Criterion name"]',
    ),
  ].map((i) => i.value);

describe("AssignmentNew optional criteria", () => {
  let container: HTMLDivElement;
  let root: ReturnType<typeof createRoot>;
  beforeEach(() => {
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
  });
  afterEach(() => {
    act(() => root.unmount());
    container.remove();
    vi.restoreAllMocks();
  });

  it("adds the creativity criterion in one click, then disables the button", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation((input) =>
      String(input).includes("/catalog")
        ? respond(catalog)
        : respond([{ id: "c1", code: "SM-401", name: "Strategy" }]),
    );
    await act(async () => root.render(<AssignmentNew />));
    expect(names(container)).toEqual(["Problem definition"]);
    const add = button(container, "+ Add Creativity & original thinking");
    expect(add.disabled).toBe(false);

    await act(async () => add.click());
    expect(names(container)).toEqual([
      "Problem definition",
      "Creativity & original thinking",
    ]);
    expect(container.textContent).toContain("Total 110 marks");
    expect(
      button(container, "+ Add Creativity & original thinking").disabled,
    ).toBe(true);

    await act(async () =>
      container
        .querySelector<HTMLButtonElement>(
          'button[aria-label="Remove Creativity & original thinking"]',
        )!
        .click(),
    );
    expect(names(container)).toEqual(["Problem definition"]);
    expect(
      button(container, "+ Add Creativity & original thinking").disabled,
    ).toBe(false);
  });
});
