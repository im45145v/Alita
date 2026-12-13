// Messages for the codes the API puts in "#/login?sso=..." after an
// institution sign-in that didn't go through.
const MESSAGES: Record<string, string> = {
  expired:
    "That sign-in took too long or was finished in a different browser. Please try again.",
  cancelled: "Sign-in was cancelled at your institution.",
  not_on_roster:
    "Your institution account isn't on Alita's roster yet. Ask your institution's Alita admin to add you.",
  email_unverified:
    "Your institution didn't confirm your email address, so Alita can't match it to an account. Ask your IT team.",
  already_linked:
    "This Alita account is already linked to a different institution account. Ask your institution's Alita admin.",
};

const UNAVAILABLE =
  "Institution sign-in isn't working right now. Try again later, or sign in with your password.";

export function ssoErrorFromHash(hash: string): string | null {
  const query = hash.split("?")[1];
  if (!query) return null;
  const code = new URLSearchParams(query).get("sso");
  if (!code) return null;
  return MESSAGES[code] ?? UNAVAILABLE;
}

export function ssoStartUrl(provider: string, email: string): string {
  const hint = email.trim()
    ? `?login_hint=${encodeURIComponent(email.trim())}`
    : "";
  return `/api/v1/auth/oidc/${encodeURIComponent(provider)}/start${hint}`;
}

export const NO_SSO =
  "Your institution hasn't set up single sign-on in Alita. Sign in with your password.";

export const SSO_REQUIRED =
  "Your institution requires you to sign in with your institution account. Use Sign in with your institution.";

/** Whether a failed password sign-in was refused because the institution
 * allows only its own sign-in for this email (HTTP 403, code sso_required). */
export function ssoRequired(status: number, data: unknown): boolean {
  if (status !== 403 || !data || typeof data !== "object") return false;
  const detail = (data as { detail?: unknown }).detail;
  return (
    !!detail &&
    typeof detail === "object" &&
    (detail as { code?: unknown }).code === "sso_required"
  );
}
