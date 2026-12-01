import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "./App";
import { match } from "./router";

function jsonResponse(status: number, body: unknown) {
  return Promise.resolve(
    new Response(JSON.stringify(body), {
      status,
      headers: { "content-type": "application/json" },
    }),
  );
}

describe("App", () => {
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
    window.location.hash = "";
  });

  it("shows the sign-in screen with demo accounts when signed out", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(() =>
      jsonResponse(401, { detail: "Not signed in" }),
    );
    await act(async () => root.render(<App />));
    expect(container.textContent).toContain("Sign in");
    expect(container.textContent).toContain("Prof. Ananya Rao");
    expect(container.textContent).toContain(
      "Evidence-based project evaluation",
    );
  });

  it("renders the student workspace for a signed-in student", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
      const url = String(input);
      if (url.endsWith("/auth/me"))
        return jsonResponse(200, {
          user: {
            id: "u1",
            email: "aarav@dim.edu",
            display_name: "Aarav Sharma",
          },
          institution: {
            id: "i1",
            name: "Demo Institute of Management",
            slug: "dim",
          },
          roles: ["student"],
          role_labels: ["Student"],
          permissions: ["submission.create_own", "assignment.view_enrolled"],
        });
      if (url.endsWith("/assignments"))
        return jsonResponse(200, [
          {
            id: "a1",
            title: "Term Project: Market-entry strategy",
            kind: "term_project",
            brief: "",
            status: "published",
            due_at: null,
            viva_required: true,
            viva_question_count: 6,
            course: {
              id: "c1",
              code: "SM-401",
              name: "Strategic Management",
              kind: "course",
              path: [],
            },
            created_by: "Prof. Ananya Rao",
            published_at: null,
            my_submission: null,
          },
        ]);
      return jsonResponse(404, { detail: "Not found" });
    });
    await act(async () => root.render(<App />));
    await act(async () => new Promise((r) => setTimeout(r, 0)));
    expect(container.textContent).toContain("Hi Aarav");
    expect(container.textContent).toContain(
      "Term Project: Market-entry strategy",
    );
    expect(container.textContent).toContain("Submit your project");
    // CSRF header is sent on every API call.
    const calls = vi.mocked(fetch).mock.calls;
    const headers = calls[0][1]?.headers as Record<string, string>;
    expect(headers["x-alita-csrf"]).toBe("1");
  });
});

describe("router", () => {
  it("matches parameterised routes", () => {
    expect(match("/submissions/:id", "/submissions/abc")).toEqual({
      id: "abc",
    });
    expect(match("/submissions/:id", "/assignments/abc")).toBeNull();
  });
});
