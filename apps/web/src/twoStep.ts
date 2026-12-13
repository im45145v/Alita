/** Helpers for two-step sign-in (authenticator app codes). */

export type LoginResult =
  { ok: true } | { ok: false; next: "mfa_code" | "mfa_enrol" };

export interface Enrolment {
  secret: string;
  otpauth_uri: string;
  account: string;
  issuer: string;
}

export interface TwoStepStatus {
  enabled: boolean;
  pending: boolean;
  /** A new phone is being set up; the current app still works until then. */
  moving: boolean;
  required: boolean;
  password_sign_in: boolean;
  recovery_codes_left: number;
}

/** The setup key in groups of four, easier to type into an app. */
export function formatKey(secret: string): string {
  return (secret.match(/.{1,4}/g) ?? []).join(" ");
}

/** Keep only digits, so pasted codes like "123 456" work. */
export function cleanCode(value: string): string {
  return value.replace(/\D/g, "").slice(0, 6);
}

/** The text file a person keeps their recovery codes in. */
export function recoveryCodesText(
  codes: string[],
  account: string,
  created: Date = new Date(),
): string {
  return [
    "Alita recovery codes",
    `Account: ${account}`,
    `Created: ${created.toISOString().slice(0, 10)}`,
    "",
    "Each code works once, in place of a code from your authenticator app.",
    "Keep them somewhere safe and private.",
    "",
    ...codes,
    "",
  ].join("\n");
}

export function downloadText(filename: string, text: string): void {
  const url = URL.createObjectURL(new Blob([text], { type: "text/plain" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
}
