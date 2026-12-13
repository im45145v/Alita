import { useState, type FormEvent } from "react";
import { api } from "../api";
import {
  cleanCode,
  downloadText,
  formatKey,
  recoveryCodesText,
  type Enrolment,
} from "../twoStep";
import { ErrorNote } from "./ui";

/** Recovery codes shown once, with copy and download as text. */
export function RecoveryCodes({
  codes,
  account,
}: {
  codes: string[];
  account: string;
}) {
  const [note, setNote] = useState<string | null>(null);
  const text = recoveryCodesText(codes, account);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setNote("Copied.");
    } catch {
      setNote("Copying is not available here. Download the codes instead.");
    }
  };
  return (
    <div className="recovery">
      <p>
        Each code works once if you lose your phone. This is the only time they
        are shown, so keep them somewhere safe and private.
      </p>
      <ol className="recovery-codes mono" aria-label="Recovery codes">
        {codes.map((c) => (
          <li key={c}>{c}</li>
        ))}
      </ol>
      <div className="row-meta">
        <button
          type="button"
          className="btn btn-secondary btn-sm"
          onClick={() => void copy()}
        >
          Copy codes
        </button>
        <button
          type="button"
          className="btn btn-secondary btn-sm"
          onClick={() => downloadText("alita-recovery-codes.txt", text)}
        >
          Download as text
        </button>
        {note && <span className="muted small">{note}</span>}
      </div>
    </div>
  );
}

/** Set up an authenticator app: show the key, confirm one code, then show
 * the recovery codes. Works signed in, and for an admin whose password
 * sign-in asked for setup first (the server then opens the session). */
export default function TwoStepSetup({
  onFinished,
  initial = null,
  confirmPath = "/auth/mfa/enrol/confirm",
  confirmLabel = "Turn on two-step sign-in",
  onCancel,
}: {
  onFinished: (signedIn: boolean) => void;
  /** An enrolment already started (moving to a new phone). */
  initial?: Enrolment | null;
  /** Where the first code goes (moving phones uses its own endpoint). */
  confirmPath?: string;
  confirmLabel?: string;
  /** Offer a way to stop before confirming. */
  onCancel?: () => void;
}) {
  const [enrolment, setEnrolment] = useState<Enrolment | null>(initial);
  const [code, setCode] = useState("");
  const [result, setResult] = useState<{
    codes: string[];
    signedIn: boolean;
  } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const start = async () => {
    setBusy(true);
    setError(null);
    try {
      setEnrolment(
        await api<Enrolment>("/auth/mfa/enrol/start", { method: "POST" }),
      );
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const confirm = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const done = await api<{ recovery_codes: string[]; signed_in: boolean }>(
        confirmPath,
        { body: { code } },
      );
      setResult({ codes: done.recovery_codes, signedIn: done.signed_in });
    } catch (e) {
      setError((e as Error).message);
      setCode("");
    } finally {
      setBusy(false);
    }
  };

  if (result && enrolment) {
    return (
      <div className="two-step">
        <h3>Save your recovery codes</h3>
        <RecoveryCodes codes={result.codes} account={enrolment.account} />
        <button
          type="button"
          className="btn btn-primary btn-block"
          onClick={() => onFinished(result.signedIn)}
        >
          I have saved my codes
        </button>
      </div>
    );
  }

  if (!enrolment) {
    return (
      <div className="two-step">
        <p>
          You need an authenticator app on your phone, for example Google
          Authenticator, Microsoft Authenticator or 1Password.
        </p>
        <ErrorNote message={error} />
        <button
          type="button"
          className="btn btn-primary btn-block"
          disabled={busy}
          onClick={() => void start()}
        >
          {busy ? "Starting…" : "Start setup"}
        </button>
      </div>
    );
  }

  return (
    <form className="two-step" onSubmit={confirm}>
      <p>
        <strong>1.</strong> In your authenticator app, add an account and enter
        this setup key:
      </p>
      <p className="setup-key mono" aria-label="Setup key">
        {formatKey(enrolment.secret)}
      </p>
      <p className="fine">
        Account: {enrolment.account}. Issuer: {enrolment.issuer}. Time based, 6
        digits.
      </p>
      <p className="fine">
        On the phone that has the app, you can{" "}
        <a href={enrolment.otpauth_uri}>open the setup link</a> instead.
      </p>
      <details className="fine">
        <summary>Show the setup link as text</summary>
        <code className="setup-uri">{enrolment.otpauth_uri}</code>
      </details>
      <label>
        <span>
          <strong>2.</strong> Enter the 6-digit code the app shows
        </span>
        <input
          inputMode="numeric"
          autoComplete="one-time-code"
          pattern="[0-9]{6}"
          value={code}
          onChange={(e) => setCode(cleanCode(e.target.value))}
          required
        />
      </label>
      <ErrorNote message={error} />
      <button
        className="btn btn-primary btn-block"
        disabled={busy || code.length !== 6}
      >
        {busy ? "Checking…" : confirmLabel}
      </button>
      {onCancel && (
        <button
          type="button"
          className="btn btn-secondary btn-block"
          disabled={busy}
          onClick={onCancel}
        >
          Cancel
        </button>
      )}
    </form>
  );
}
