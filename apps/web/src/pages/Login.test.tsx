import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import Login from "./Login";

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

describe("Login two-step", () => {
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

  it("asks for a code after the password and signs in with it", async () => {
    const calls: { url: string; body: unknown }[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation((input, init) => {
      const url = String(input);
      calls.push({
        url,
        body: init?.body ? JSON.parse(String(init.body)) : null,
      });
      if (url.endsWith("/auth/login"))
        return respond({ ok: false, next: "mfa_code" });
      if (url.endsWith("/auth/mfa/verify")) return respond({ ok: true });
      return respond({});
    });
    const onSignedIn = vi.fn();
    await act(async () => root.render(<Login onSignedIn={onSignedIn} />));
    await act(async () => button(container, "Dr. Kavita Nair").click());
    expect(onSignedIn).not.toHaveBeenCalled();
    expect(container.textContent).toContain("Two-step sign-in");
    expect(container.textContent).not.toContain("Demo institute");
    const input = container.querySelector<HTMLInputElement>(
      'input[autocomplete="one-time-code"]',
    )!;
    await act(async () => setValue(input, "123 456"));
    await act(async () => button(container, "Verify").click());
    expect(calls.at(-1)).toEqual({
      url: "/api/v1/auth/mfa/verify",
      body: { code: "123456" },
    });
    expect(onSignedIn).toHaveBeenCalledOnce();
  });

  it("offers recovery codes and shows a wrong code generically", async () => {
    const bodies: unknown[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation((input, init) => {
      const url = String(input);
      if (url.endsWith("/auth/login"))
        return respond({ ok: false, next: "mfa_code" });
      bodies.push(JSON.parse(String(init?.body)));
      return respond({ detail: "That code did not work." }, 401);
    });
    await act(async () => root.render(<Login onSignedIn={vi.fn()} />));
    await act(async () => button(container, "Dr. Kavita Nair").click());
    await act(async () =>
      button(container, "Use a recovery code instead").click(),
    );
    const input = container.querySelector<HTMLInputElement>(
      'input[autocomplete="one-time-code"]',
    )!;
    await act(async () => setValue(input, "abcd-efgh-jkmn-pqrs"));
    await act(async () => button(container, "Verify").click());
    expect(bodies).toEqual([{ recovery_code: "abcd-efgh-jkmn-pqrs" }]);
    expect(container.textContent).toContain("That code did not work.");
  });

  it("walks an admin through setup before the first session", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
      const url = String(input);
      if (url.endsWith("/auth/login"))
        return respond({ ok: false, next: "mfa_enrol" });
      if (url.endsWith("/enrol/start"))
        return respond({
          secret: "AAAABBBBCCCCDDDDEEEEFFFFGGGGHHHH",
          otpauth_uri: "otpauth://totp/Alita:admin@dim.edu?secret=AAAA",
          account: "admin@dim.edu",
          issuer: "Alita",
        });
      if (url.endsWith("/enrol/confirm"))
        return respond({
          recovery_codes: ["abcd-efgh-jkmn-pqrs", "tuvw-xyz2-3456-789a"],
          signed_in: true,
        });
      return respond({});
    });
    const onSignedIn = vi.fn();
    await act(async () => root.render(<Login onSignedIn={onSignedIn} />));
    await act(async () => button(container, "Dr. Kavita Nair").click());
    expect(container.textContent).toContain("Set up two-step sign-in");
    await act(async () => button(container, "Start setup").click());
    expect(container.textContent).toContain("AAAA BBBB CCCC DDDD");
    const input = container.querySelector<HTMLInputElement>(
      'input[autocomplete="one-time-code"]',
    )!;
    await act(async () => setValue(input, "654321"));
    await act(async () =>
      button(container, "Turn on two-step sign-in").click(),
    );
    expect(container.textContent).toContain("abcd-efgh-jkmn-pqrs");
    expect(onSignedIn).not.toHaveBeenCalled();
    await act(async () => button(container, "I have saved my codes").click());
    expect(onSignedIn).toHaveBeenCalledOnce();
  });
});
