import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import AdminRoster from "./AdminRoster";

function respond(body: unknown, status = 200) {
  return Promise.resolve(
    new Response(JSON.stringify(body), {
      status,
      headers: { "content-type": "application/json" },
    }),
  );
}

const plan = (errors: string[]) => ({
  summary: {
    rows: 2,
    create: 1,
    update: 0,
    unchanged: 0,
    error: errors.length ? 1 : 0,
  },
  rows: [
    {
      line: 2,
      email: "isha@dim.edu",
      name: "Isha Kapoor",
      role: "student",
      courses: ["SM-401"],
      roll_number: "PGP25A101",
      action: "create",
      errors: [],
      notes: [],
    },
    {
      line: 3,
      email: "ghost@dim.edu",
      name: "Ghost",
      role: "student",
      courses: ["XX-9"],
      roll_number: "",
      action: errors.length ? "error" : "unchanged",
      errors,
      notes: [],
    },
  ],
});

function setText(el: HTMLTextAreaElement, value: string) {
  const setter = Object.getOwnPropertyDescriptor(
    HTMLTextAreaElement.prototype,
    "value",
  )?.set;
  setter?.call(el, value);
  el.dispatchEvent(new Event("input", { bubbles: true }));
}

function button(container: HTMLElement, label: string): HTMLButtonElement {
  const found = [...container.querySelectorAll("button")].find((b) =>
    b.textContent?.startsWith(label),
  );
  if (!found) throw new Error(`No button ${label}`);
  return found;
}

describe("AdminRoster", () => {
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

  it("blocks the import while any row has an error", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation((input) =>
      String(input).includes("/roster/preview")
        ? respond(plan(["Unknown course or section code: XX-9."]))
        : respond([]),
    );
    await act(async () => root.render(<AdminRoster />));
    await act(async () =>
      setText(container.querySelector("textarea")!, "email,role\na,b\n"),
    );
    await act(async () => button(container, "Check file").click());
    expect(container.textContent).toContain("XX-9");
    expect(container.textContent).toContain("Nothing will be imported");
    expect(button(container, "Import").disabled).toBe(true);
  });

  it("shows each new person's setup link once the import is done", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
      const url = String(input);
      if (url.includes("/roster/preview")) return respond(plan([]));
      if (url.includes("/roster/import"))
        return respond({
          ...plan([]),
          setup_links: [
            {
              user_id: "u1",
              email: "isha@dim.edu",
              name: "Isha Kapoor",
              link: "http://localhost:5173/#/setup-password/tok",
              expires_at: "2026-12-20T10:00:00+00:00",
            },
          ],
        });
      return respond([]);
    });
    await act(async () => root.render(<AdminRoster />));
    await act(async () =>
      setText(container.querySelector("textarea")!, "email,role\na,b\n"),
    );
    await act(async () => button(container, "Check file").click());
    const importButton = button(container, "Import 1 person");
    expect(importButton.disabled).toBe(false);
    await act(async () => importButton.click());
    const link = container.querySelector<HTMLInputElement>(
      'input[aria-label="Setup link for Isha Kapoor"]',
    );
    expect(link?.value).toBe("http://localhost:5173/#/setup-password/tok");
    expect(container.textContent).toContain("shown once");
    expect(container.textContent).toContain("Import finished: 1 new account");
  });

  it("hides setup links for people who must use institution sign-in", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
      const url = String(input);
      if (url.includes("/admin/sign-in-policy"))
        return respond({
          sso_only: true,
          in_effect: true,
          covered_domains: ["dim.edu"],
          providers: [{ name: "DIM single sign-on", domains: ["dim.edu"] }],
        });
      if (url.includes("/admin/members"))
        return respond([
          {
            id: "u1",
            name: "Isha Kapoor",
            email: "isha@dim.edu",
            role: "Student",
            account: "setup_pending",
            sign_in: "institution",
          },
          {
            id: "u2",
            name: "Guest Student",
            email: "guest@gmail.com",
            role: "Student",
            account: "setup_pending",
            sign_in: "any",
          },
        ]);
      return respond([]);
    });
    await act(async () => root.render(<AdminRoster />));
    const text = container.textContent ?? "";
    expect(text).toContain("Sign-in: institution account only for email");
    expect(text).toContain("dim.edu");
    expect(text).toContain("Only the platform operator can change");
    const rows = [...container.querySelectorAll("tbody tr")];
    const isha = rows.find((r) => r.textContent?.includes("Isha Kapoor"));
    const guest = rows.find((r) => r.textContent?.includes("Guest Student"));
    expect(isha?.textContent).toContain("Sign-in: institution account only");
    expect(isha?.querySelector("button")).toBeNull();
    expect(guest?.querySelector("button")?.textContent).toBe("New setup link");
    expect(text).not.toMatch(/[—!]/);
  });
});
