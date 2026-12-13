import { describe, expect, it } from "vitest";
import {
  NO_SSO,
  SSO_REQUIRED,
  ssoErrorFromHash,
  ssoRequired,
  ssoStartUrl,
} from "./sso";

describe("institution sign-in helpers", () => {
  it("turns callback codes into plain messages", () => {
    expect(ssoErrorFromHash("#/login?sso=not_on_roster")).toContain(
      "isn't on Alita's roster",
    );
    expect(ssoErrorFromHash("#/login?sso=provider_rejected")).toContain(
      "isn't working right now",
    );
    expect(ssoErrorFromHash("#/login")).toBeNull();
    expect(ssoErrorFromHash("#/")).toBeNull();
  });

  it("builds the start address with the email as a hint", () => {
    expect(ssoStartUrl("dim-sso", " isha@dim.edu ")).toBe(
      "/api/v1/auth/oidc/dim-sso/start?login_hint=isha%40dim.edu",
    );
    expect(ssoStartUrl("dim-sso", "")).toBe("/api/v1/auth/oidc/dim-sso/start");
  });

  it("uses no dashes or exclamation marks in copy", () => {
    for (const code of [
      "expired",
      "cancelled",
      "not_on_roster",
      "email_unverified",
      "already_linked",
      "x",
    ]) {
      const text = ssoErrorFromHash(`#/login?sso=${code}`) ?? "";
      expect(text).not.toMatch(/[—–!]/);
    }
    expect(NO_SSO).not.toMatch(/[—–!]/);
    expect(SSO_REQUIRED).not.toMatch(/[—–!]/);
  });

  it("recognises a password refused by an institution-only policy", () => {
    const body = { detail: { code: "sso_required", message: "m" } };
    expect(ssoRequired(403, body)).toBe(true);
    expect(ssoRequired(401, body)).toBe(false);
    expect(ssoRequired(403, { detail: "Forbidden" })).toBe(false);
    expect(ssoRequired(403, null)).toBe(false);
  });
});
