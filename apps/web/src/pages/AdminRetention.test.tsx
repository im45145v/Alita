import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { RetentionView } from "../retention";
import { RecordingRetention } from "./AdminRetention";

function respond(body: unknown, status = 200) {
  return Promise.resolve(
    new Response(JSON.stringify(body), {
      status,
      headers: { "content-type": "application/json" },
    }),
  );
}

const view: RetentionView = {
  recording_days: null,
  minimum_days: 30,
  maximum_days: 3650,
  deleted_total: 0,
  next_purge: null,
  last_purge: null,
};

function setValue(el: HTMLInputElement, value: string) {
  Object.getOwnPropertyDescriptor(
    HTMLInputElement.prototype,
    "value",
  )?.set?.call(el, value);
  el.dispatchEvent(new Event("input", { bubbles: true }));
}

function saveButton(container: HTMLElement): HTMLButtonElement {
  const found = [...container.querySelectorAll("button")].find(
    (b) => b.textContent === "Save policy",
  );
  if (!found) throw new Error("No save button");
  return found;
}

describe("Recording retention card", () => {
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

  it("keeps by default and is read-only without the manage permission", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(() => respond(view));
    await act(async () =>
      root.render(<RecordingRetention canManage={false} />),
    );
    const text = container.textContent ?? "";
    expect(text).toContain("Recordings are kept.");
    expect(text).toContain("No purge has run yet.");
    expect(text).not.toContain("Save policy");
  });

  it("refuses fewer than the minimum days, then saves a valid policy", async () => {
    const saved: RetentionView = {
      ...view,
      recording_days: 365,
      next_purge: {
        policy_days: 365,
        dry_run: true,
        cutoff: null,
        deleted: 2,
        already_missing: 0,
        not_yet_due: 1,
        kept_unreleased: 3,
        skipped_invalid_key: 0,
      },
    };
    const bodies: unknown[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation((_url, init) => {
      if (init?.method === "PUT") {
        bodies.push(JSON.parse(String(init.body)));
        return respond(saved);
      }
      return respond(view);
    });
    await act(async () => root.render(<RecordingRetention canManage />));
    const field = container.querySelector("input") as HTMLInputElement;
    await act(async () => setValue(field, "10"));
    await act(async () => saveButton(container).click());
    expect(container.textContent).toContain("Enter between 30 and 3650 days.");
    expect(bodies).toEqual([]);

    await act(async () => setValue(field, "365"));
    await act(async () => saveButton(container).click());
    expect(bodies).toEqual([{ recording_days: 365 }]);
    const text = container.textContent ?? "";
    expect(text).toContain("deleted 365 days after the result is released");
    expect(text).toContain("would delete 2 recordings");
    expect(text).toContain("Retention policy saved.");
    expect(text).not.toMatch(/[\u2014!]/);
  });
});
