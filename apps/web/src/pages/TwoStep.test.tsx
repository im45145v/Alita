import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import TwoStep from "./TwoStep";

function respond(body: unknown, status = 200) {
  return Promise.resolve(
    new Response(JSON.stringify(body), {
      status,
      headers: { "content-type": "application/json" },
    }),
  );
}

function setValue(el: HTMLInputElement, value: string) {
  const setter = Object.getOwnPropertyDescriptor(
    HTMLInputElement.prototype,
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

const status = {
  enabled: true,
  pending: false,
  moving: false,
  required: true,
  password_sign_in: true,
  recovery_codes_left: 9,
};

const enrolment = {
  secret: "JBSWY3DPEHPK3PXP",
  otpauth_uri: "otpauth://totp/Alita:admin@dim.edu?secret=JBSWY3DPEHPK3PXP",
  account: "admin@dim.edu",
  issuer: "Alita",
};

describe("Moving to a new phone", () => {
  let container: HTMLDivElement;
  let root: ReturnType<typeof createRoot>;
  let calls: { url: string; body: unknown }[];
  beforeEach(() => {
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
    calls = [];
    vi.spyOn(globalThis, "fetch").mockImplementation((input, init) => {
      const url = String(input);
      calls.push({
        url,
        body: init?.body ? JSON.parse(String(init.body)) : null,
      });
      if (url.endsWith("/auth/mfa/replace")) return respond(enrolment);
      if (url.endsWith("/auth/mfa/replace/confirm"))
        return respond({ recovery_codes: ["abcd-efgh"], signed_in: false });
      if (url.endsWith("/auth/mfa/replace/cancel"))
        return respond({ ok: true });
      return respond(status);
    });
  });
  afterEach(() => {
    act(() => root.unmount());
    container.remove();
    vi.restoreAllMocks();
  });

  async function startMove() {
    await act(async () =>
      root.render(<TwoStep account="admin@dim.edu" onChanged={() => {}} />),
    );
    const proof = [...container.querySelectorAll("label")]
      .find((l) => l.textContent?.startsWith("Code from your app"))!
      .querySelector("input")!;
    await act(async () => setValue(proof, "123456"));
    await act(async () => button(container, "Set up a new phone").click());
    expect(container.textContent).toContain("Your current app keeps working");
  }

  it("confirms the new phone with the move endpoint", async () => {
    await startMove();
    const code = container.querySelector<HTMLInputElement>(
      'input[pattern="[0-9]{6}"]',
    )!;
    await act(async () => setValue(code, "654321"));
    await act(async () => button(container, "Switch to the new phone").click());
    expect(calls.at(-1)).toEqual({
      url: "/api/v1/auth/mfa/replace/confirm",
      body: { code: "654321" },
    });
    expect(calls.some((c) => c.url.endsWith("/enrol/confirm"))).toBe(false);
    expect(container.textContent).toContain("Save your recovery codes");
  });

  it("can cancel the move", async () => {
    await startMove();
    await act(async () => button(container, "Cancel").click());
    expect(calls.some((c) => c.url === "/api/v1/auth/mfa/replace/cancel")).toBe(
      true,
    );
    expect(container.textContent).not.toContain(
      "Your current app keeps working",
    );
  });
});
